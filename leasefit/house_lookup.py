"""Queue exact house lookups. A street centroid is never a fallback."""
from copy import deepcopy
from django.conf import settings
from django.db import transaction
from .location import apply_decision, signature
from .location_geometry import locate
from .location_address import key_string
from .models import AddressLookup, HousePoint, Premises


def house_key(p, result):
    addr = result.get("address", {}).get("parts")
    if p.location_confirmed or not addr or addr["city"] != "новосибирск":
        return ""
    if result["method"] in ("coordinates", "address_cache") or result["status"] == "conflict":
        return ""
    if any(c["assessment"]["status"] == "defined" for c in result["coordinate_candidates"]):
        return ""
    return key_string(addr)


def lookup(key):
    points = list(HousePoint.objects.filter(key=key).order_by("osm"))
    return {"matches": [{"osm":r.osm, "lat":str(r.latitude), "lon":str(r.longitude)} for r in points],
            "count":len(points), "dataset":points[0].dataset if points else "Совпадений нет"}


def combine(base, evidence):
    result = deepcopy(base)
    result["house_lookup"] = evidence
    if evidence["count"] == 0:
        if result["status"] != "defined":
            result["reason"] = "Дом не найден в адресном индексе. Уточните адрес или координаты."
        return result
    if evidence["count"] > 1:
        result.update(status="ambiguous", reason="Несколько домов по адресу. Уточните корпус, строение или точку.")
        result["district"]["trusted"] = False
        return result
    point = evidence["matches"][0]
    assessment = locate("Новосибирск", point["lat"], point["lon"], accuracy=30,
                        guard=settings.LOCATION_BOUNDARY_GUARD_M)
    result["coordinate_candidates"].append(dict(latitude=point["lat"], longitude=point["lon"],
                                               source="osm", quality="house", assessment=assessment))
    result.update(method="osm_house", status=assessment["status"], reason=assessment["reason"])
    if assessment["status"] == "defined":
        if base["district"]["trusted"] and base["district"]["value"] != assessment["district"]:
            result.update(status="conflict", reason="Район объявления отличается от района найденного дома.")
        else:
            result["city"].update(trusted=True, source="osm")
            result["address"].update(trusted=True, source="osm")
            result["district"].update(trusted=True, source="osm", value=assessment["district"])
            result.update(reason="Район определён по адресу дома в OpenStreetMap.", coordinate_source="osm",
                          latitude=point["lat"], longitude=point["lon"])
            return result
    result["district"]["trusted"] = False
    return result


@transaction.atomic
def schedule(p, base, *, bump=True, force=False):
    key = house_key(p, base)
    if not key:
        AddressLookup.objects.filter(premises=p, status="queued").update(status="stale")
        return apply_decision(p, base, bump=bump)
    previous = AddressLookup.objects.filter(premises=p).first()
    if not force and previous and previous.key == key and previous.status == "done":
        return apply_decision(p, combine(base, previous.result["evidence"]), bump=bump)
    pending = deepcopy(base)
    if pending["status"] != "defined":
        pending["reason"] = "Поиск дома в очереди. Район требует уточнения."
    # Reindexing the same inputs must not temporarily clear a proven district or
    # produce two artificial revisions between queueing and completing the job.
    same_input = previous and previous.key == key and previous.fingerprint == signature(p)
    changed = False if force and same_input else apply_decision(p, pending, bump=bump)
    AddressLookup.objects.update_or_create(premises=p, defaults={
        "key":key, "fingerprint":signature(p), "status":"queued", "result":{"base":base}})
    return changed


@transaction.atomic
def process(pk):
    # Same lock order as the form and the importer. Never apply an old result to a new address.
    p = Premises.objects.select_for_update().filter(pk=pk).first()
    job = AddressLookup.objects.select_for_update().filter(premises_id=pk, status="queued").first()
    if not p or not job:
        return "skipped"
    if p.location_confirmed or signature(p) != job.fingerprint:
        job.status = "stale"
    else:
        info = lookup(job.key)
        apply_decision(p, combine(job.result["base"], info))
        from .quality import refresh
        refresh(p)
        job.result = {"evidence":info}
        job.status = "done"
    job.save(update_fields=["result","status","updated_at"])
    return job.status


def process_batch(limit=100):
    ids = list(AddressLookup.objects.filter(status="queued").order_by("updated_at").values_list("premises_id",flat=True)[:limit])
    return [process(pk) for pk in ids]
