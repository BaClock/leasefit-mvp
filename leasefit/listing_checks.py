"""Refresh every publication, preserving successes when another source fails."""
from django.utils import timezone
from .metrapi import SOURCES, find_rental, ListingUnavailable, MetrapiError
from .listing_catalog import refresh_publication, import_listings
from .metrapi_listings import premises_listing_reference
from .models import ListingCheck

LABELS = {"running": "Проверка не завершена", "unchanged": "Данные актуальны",
          "changed": "Обнаружены изменения", "unavailable": "Объявление недоступно",
          "error": "Проверка временно недоступна"}


def check_premises(p, user):
    check = ListingCheck.objects.create(premises=p, actor=user)
    publications = list(p.publications.order_by("pk"))
    refs = [(pub.source, pub.source_id, pub) for pub in publications]
    if not refs and (reference := premises_listing_reference(p)):
        refs = [(*reference, None)]
    results = []
    for source, source_id, pub in refs:
        entry = {"source": source, "source_label": SOURCES.get(source, source), "source_id": source_id,
                 "publication_id": pub.pk if pub else None, "version": pub.version if pub else None}
        try:
            try:
                item = find_rental((source, source_id))
            except ListingUnavailable:
                item = None
            if item is not None and (item.get("source"), item.get("source_id")) != (source, source_id):
                raise MetrapiError("Источник вернул другое объявление. Повторите проверку.")
            if pub:
                changed = refresh_publication(pub.pk, pub.checked_at, item, user)
                pub.refresh_from_db()
            elif item is not None:
                imported = import_listings(p.agency_id, user, [item], target_id=p.pk)
                if not imported:
                    raise MetrapiError("Не удалось связать публикацию с карточкой.")
                pub, changed = imported[0]["publication"], imported[0]["changed"]
                entry["publication_id"] = pub.pk
            else:
                changed = False
            entry["status"] = "unavailable" if item is None or not item.get("active", True) else "changed" if changed else "unchanged"
            if pub:
                entry["version"] = pub.version
                version = pub.versions.filter(number=pub.version).first() if changed else None
                entry["changes"] = version.changes if version else []
        except MetrapiError:
            # Do not expose request headers, credentials or provider response bodies.
            entry.update(status="error", error="Не удалось получить актуальные сведения: соединение, API или квота. Повторите позже.")
        entry["label"] = LABELS[entry["status"]]
        if entry["status"]=="changed":
            fields=set(entry["changes"])
            messages=["Данные обновлены"]
            if fields.intersection({"Цена в объявлении","Ставка за м² в месяц","Аренда в месяц"}):
                messages.append("стоимость изменилась")
            if "Характеристики" in fields:
                messages.append("характеристики изменились")
            entry["label"]=", ".join(messages)
        results.append(entry)
    statuses = {row["status"] for row in results}
    check.status = next((state for state in ("error", "changed", "unavailable", "unchanged") if state in statuses), "error")
    check.results, check.finished_at = results, timezone.now()
    check.save(update_fields=["status", "results", "finished_at"])
    return check
