"""Offline re-analysis of normalized snapshots, never an API-response replay."""
import hashlib
import json
from copy import deepcopy
from datetime import date

from django.db import transaction
from django.utils import timezone

from .description_analysis import VERSION, extract, merge
from .listing_catalog import CARD_FIELDS, rebuild_card, write_observations
from .models import Agency, DescriptionReparseItem, ListingPublication, Premises


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()


def source_hash(publication):
    return digest({"snapshot": publication.snapshot, "version": publication.version, "checked_at": publication.checked_at})


def analyze(snapshot):
    result = deepcopy(snapshot)
    # Old normalized snapshots are NOT raw Metrapi responses. Keep their accepted
    # structured readings and replace only known description-derived readings.
    structured = snapshot.get("structured_facts")
    if structured is None:
        structured = {code: {k: v for k, v in fact.items() if k not in {"extraction", "conflicting"}}
            for code, fact in snapshot.get("facts", {}).items()
            if not fact.get("locator") and any(k in fact for k in ("value", "boolean", "text", "structured_value"))}
    analysis = extract(snapshot.get("description") or "")
    commercial = snapshot.get("structured_commercial")
    if commercial is None:
        commercial = {field: snapshot.get(field) for field in ("rent", "rate", "deposit", "deposit_months", "commission", "utilities", "operating")
            if field not in (snapshot.get("description_analysis") or {}).get("card", {})}
    result["structured_commercial"] = commercial
    result["structured_facts"] = structured
    result["description_analysis"] = analysis
    result["facts"] = merge(structured, analysis)
    for code, field, key, default in (("area_sqm", "value", "area", None), ("floor", "text", "floor", "")):
        old = snapshot.get("facts", {}).get(code, {})
        fact = result["facts"].get(code, {})
        if fact:
            result[key] = default if fact.get("conflicting") else fact.get(field, default)
        elif old.get("extraction") and old.get("locator"):
            result[key] = default
    prior_card = (snapshot.get("description_analysis") or {}).get("card", {})
    for field in set(prior_card) | set(analysis["card"]):
        if commercial.get(field) is not None:
            result[field] = commercial[field]
        else:
            result[field] = analysis["card"].get(field, {}).get("value")
    from .offer_price import apply
    return apply(result)


def changes(before, after):
    rows = []
    for code in sorted(set(before.get("facts", {})) | set(after.get("facts", {}))):
        old, new = before.get("facts", {}).get(code), after.get("facts", {}).get(code)
        if old != new:
            rows.append({"field": code, "old": old, "new": new,
                "quote": (new or old or {}).get("extraction", {}).get("fragments", []),
                "action": "replace_automatic_evidence" if old else "add_evidence"})
    for field in (*CARD_FIELDS,"pricing"):
        if before.get(field) != after.get(field):
            quote = after.get("description_analysis", {}).get("card", {}).get(field, {}).get("quote", "")
            rows.append({"field": field, "old": before.get(field), "new": after.get(field),
                "quote": [quote] if quote else [],
                "action": "project_if_not_manually_changed"})
    return rows


def card_inputs(snapshot):
    """Projection inputs without parser metadata; quotations still affect conflicts."""
    result={k:v for k,v in snapshot.items() if k not in {'description_analysis','facts','structured_facts','structured_commercial'}}
    result['facts']={code:{k:v for k,v in fact.items() if k!='extraction'} for code,fact in snapshot.get('facts',{}).items()}
    result['commercial_readings']={key:{k:reading.get(k) for k in ('value','conflicting','quote')}
        for key,reading in (snapshot.get('description_analysis') or {}).get('card',{}).items()}
    return result


def plan(job, publication):
    after = analyze(publication.snapshot)
    after["description_analysis"]["source"] = {"publication_id": publication.pk,
        "version": publication.version, "retrieved_at": publication.checked_at.isoformat() if publication.checked_at else None}
    return DescriptionReparseItem(job=job, publication=publication, source_publication_id=publication.pk,
        source_hash=source_hash(publication), premises_version=publication.premises.version,
        before=publication.snapshot, after=after, changes=changes(publication.snapshot, after))


@transaction.atomic
def apply_item(item_id):
    item = DescriptionReparseItem.objects.select_related("publication").get(pk=item_id)
    if item.publication_id is None:
        item.status, item.error = "missing", "Публикация удалена после планирования; исходный план сохранён."
        item.save(update_fields=["status", "error"])
        return item
    # Same lock order as the importer. Serializes duplicate workers safely.
    Agency.objects.select_for_update().get(pk=item.publication.agency_id)
    item = DescriptionReparseItem.objects.select_for_update().get(pk=item_id)
    if item.publication_id is None:
        item.status, item.error = "missing", "Публикация удалена после планирования; исходный план сохранён."
        item.save(update_fields=["status", "error"])
        return item
    if item.status == "applied":
        return item
    pub = ListingPublication.objects.select_for_update().get(pk=item.publication_id)
    premises = Premises.objects.select_for_update().get(pk=pub.premises_id)
    if source_hash(pub) != item.source_hash or premises.version != item.premises_version:
        item.status, item.error = "conflict", "Источник или карточка изменены после анализа. Нужен новый предварительный просмотр."
        item.save(update_fields=["status", "error"])
        return item
    before = pub.snapshot
    if before == item.after:
        item.status = "applied"
        item.applied_at = timezone.now()
        item.save(update_fields=["status", "applied_at"])
        return item
    # Only provenance-known automated observations may be retired. Unknown
    # historical origins and staff confirmations stay available as evidence.
    from django.db.models import Q
    prior = premises.observations.filter(source_type="listing", superseded=False,
        confirmation="", document__isnull=True).filter(~Q(status="confirmed") |
        Q(provenance__publication_id=pub.pk)).select_related("characteristic")
    replace_ids = []
    for obs in prior:
        old = before.get("facts", {}).get(obs.characteristic.code, {})
        known = obs.provenance.get("publication_id") == pub.pk
        legacy = (old.get("extraction") and old.get("locator") == "Описание объявления"
            and obs.locator == "Описание объявления" and obs.source_url == before.get("url"))
        # Legacy rows additionally must agree with the captured old value.
        fields = {"value": obs.value, "boolean": obs.boolean, "text": obs.text,
            "structured_value": obs.structured_value}
        from decimal import Decimal
        same = all((Decimal(str(old[k])) == fields[k] if k == "value" and old[k] is not None
            else old[k] == fields[k]) for k in fields if k in old)
        if known or legacy and same:
            replace_ids.append(obs.pk)
    pub.snapshot = item.after
    pub.save(update_fields=["snapshot"])
    user = premises.observations.order_by("pk").values_list("author_id", flat=True).first()
    if user is None:
        user = premises.agency.membership_set.order_by("pk").values_list("user_id", flat=True).first()
    from django.contrib.auth import get_user_model
    actor = get_user_model().objects.filter(pk=user).first()
    technical = write_observations(premises, pub,
        {**item.after, "active": pub.active, "url": item.after.get("url", ""), "date": pub.checked_at.date() if pub.checked_at else date.today()},
        actor, replace_ids=replace_ids)
    if technical or card_inputs(before)!=card_inputs(item.after):
        from .location import GEO_KEYS, DETAIL_KEYS
        geo_changed=any(before.get(k)!=item.after.get(k) for k in GEO_KEYS) or any(
            before.get('details',{}).get(k)!=item.after.get('details',{}).get(k) for k in DETAIL_KEYS)
        rebuild_card(premises, observations_changed=technical, refresh_geography=geo_changed, reanalysis=True)
    item.status, item.applied_at = "applied", timezone.now()
    item.save(update_fields=["status", "applied_at"])
    # Other publications on this same card were planned before this job's own
    # change. Advance only that expected card version, never the source hash.
    DescriptionReparseItem.objects.filter(job=item.job, publication__premises=premises,
        status="pending", premises_version=item.premises_version).update(premises_version=premises.version)
    return item
