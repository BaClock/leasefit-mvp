"""Run with the source application's manage.py shell. Only SELECTs are allowed."""
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone as utc
from pathlib import Path

from django.db import connection, transaction
from django.db.models import Prefetch
from leasefit.metrapi import SOURCES
from leasefit.models import ListingPublication, Premises

LIMIT = 1200
DESTINATION = Path("/tmp/leasefit-semantic-corpus.json")
ALLOWED = {"url", "area", "city", "rate", "rent", "facts", "floor", "deposit", "vat_mode",
           "categories", "commission", "description", "premises_type", "price_unit", "price_period", "price",
           "structured_facts", "structured_commercial", "description_analysis", "utilities", "operating", "deposit_months", "district"}
CONTACT = re.compile(r"(?<!\w)(?:(?:\+7|8)[ \t().-]*(?:\d[ \t().-]*){9}\d(?!\d)|[\w.+-]+@[\w.-]+\.[a-zа-я]{2,})(?!\w)", re.I)
URL = re.compile(r"https?://\S+|(?:t\.me|wa\.me)/\S+", re.I)


def clean(value, addresses):
    if isinstance(value, str):
        value = CONTACT.sub("[контакт удалён]", value)
        value = URL.sub("[ссылка удалена]", value)
        for address in addresses:
            if len(address.strip()) > 5:
                value = re.sub(re.escape(address.strip()), "[адрес]", value, flags=re.I)
        return value
    if isinstance(value, dict):
        return {key: clean(item, addresses) for key, item in value.items()}
    if isinstance(value, list):
        return [clean(item, addresses) for item in value]
    return value


with transaction.atomic():
    connection.cursor().execute("SET TRANSACTION READ ONLY")
    candidates = Premises.objects.filter(publications__active=True, listing__isnull=False).exclude(
        listing__description="").exclude(listing__url__contains="example.invalid").exclude(
        label__iregex=r"демо|учебн|синтетическ").distinct()
    buckets = defaultdict(list)
    for pk, categories in candidates.values_list("pk", "listing__categories"):
        category = next((c for c in categories if c != "free_purpose"), "free_purpose")
        buckets[category].append(pk)
    rng = random.Random(20261130)
    for ids in buckets.values():
        rng.shuffle(ids)
    selected = []
    while len(selected) < LIMIT and any(buckets.values()):
        for category in sorted(buckets):
            if buckets[category] and len(selected) < LIMIT:
                selected.append(buckets[category].pop())
    objects = candidates.filter(pk__in=selected).select_related("listing").prefetch_related(
        Prefetch("publications", queryset=ListingPublication.objects.filter(active=True).order_by("pk"), to_attr="active_sources"))
    records = []
    for number, p in enumerate(objects.order_by("pk"), 1):
        addresses = [p.label, p.listing.address]
        items = []
        for pub in p.active_sources:
            if pub.source not in SOURCES or not pub.snapshot.get("description"):
                continue
            addresses.append(pub.snapshot.get("address") or "")
            item = clean({key: value for key, value in pub.snapshot.items() if key in ALLOWED}, addresses)
            item.update(source=pub.source, source_id=pub.source_id, source_label=SOURCES[pub.source],
                source_version=pub.version, publication_id=pub.pk, url=pub.snapshot.get("url") or "", title=f"Объект R-{number:04d}",
                label=f"Объект R-{number:04d}", address=f"R-{number:04d}",
                date=(pub.checked_at.date().isoformat() if pub.checked_at else datetime.now(utc.utc).date().isoformat()))
            items.append(item)
        if not items:
            continue
        address_key = re.sub(r"\W+", "", (p.city + p.listing.address).casefold())
        record = {"reference": hashlib.sha256(f"leasefit-real/{p.agency_id}/{p.pk}".encode()).hexdigest(),
            "label": f"Объект R-{number:04d}", "items": items,
            "property_group": hashlib.sha256(f"{address_key}/{p.area}".encode()).hexdigest() if address_key else "",
            "provider_groups": sorted({pub.group_id for pub in p.active_sources if pub.group_id}),
            "overrides": {field: getattr(p, field) for field in (
                "area", "rent", "rate", "operating", "utilities", "other_monthly", "vat_mode", "vat_rate",
                "deposit", "deposit_months", "commission", "premises_type", "area_scope", "city", "district",
                "location_confirmed", "commercial_status", "commercial_source_type", "permitted_uses")}}
        records.append(record)
    payload = {"schema": "leasefit-real-corpus-v1", "exported_at": datetime.now(utc.utc).isoformat(),
        "selection": {"maximum": LIMIT, "seed": 20261130, "strategy": "round-robin category, canonical property IDs"},
        "records": records}
    DESTINATION.write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")
    sample = []
    for r in records:
        text = " ".join(item.get("description", "") for item in r["items"])
        if len(sample) < 12 and re.search(r"цокол|увелич.*мощн|возможн.*вытяж|делени|отдельн.*вход", text, re.I):
            sample.append({"reference": r["reference"][:12], "label": r["label"],
                "area": str(r["overrides"]["area"]), "url": r["items"][0]["url"], "text": text[:1400]})
    print(json.dumps({"records": len(records), "publications": sum(len(r["items"]) for r in records),
        "categories": dict(Counter(c for r in records for c in r["items"][0].get("categories", []))),
        "path": str(DESTINATION), "review_samples": sample}, ensure_ascii=False))
