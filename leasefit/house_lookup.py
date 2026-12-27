"""Queue exact house lookups. A street centroid is never a fallback."""
from copy import deepcopy
from math import hypot, cos, radians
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


def house_choices(p):
    """Offer neighbouring corps only for explicit manual selection."""
    import json
    from django.db.models import Q
    addr=p.location_result.get("address",{}).get("parts")
    # Unspecified street type can suggest houses, never establish a district.
    from .location_address import address_key
    untyped = not addr
    if untyped:
        addr = address_key(p.city, "ул. " + p.label)
    if not addr or addr["city"]!="новосибирск":
        return []
    query=Q()
    for field in ("city","street","street_type","house"):
        if untyped and field=="street_type":
            continue
        query &= Q(key__contains=json.dumps({field:addr[field]},ensure_ascii=False,separators=(",",":"))[1:-1])
    rows=[]
    for point in HousePoint.objects.filter(query).order_by("key","osm")[:30]:
        parts=json.loads(point.key)
        label=f'{parts["street_type"]} {parts["street"].title()}, {parts["house"].upper()}'
        for field,title in (("corpus","корпус"),("building","строение"),("letter","литера")):
            if parts[field]:
                label+=f' {title} {parts[field].upper()}'
        geo=locate("Новосибирск",point.latitude,point.longitude,accuracy=30,
                   guard=settings.LOCATION_BOUNDARY_GUARD_M)
        rows.append(dict(label=label,lat=str(point.latitude),lon=str(point.longitude),osm=point.osm,
                         same=not untyped and parts==addr,district=geo.get("district","") if geo["status"]=="defined" else ""))
    return rows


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
        points = evidence["matches"]
        districts = set()
        for candidate in points:
            assessment = locate("Новосибирск",candidate["lat"],candidate["lon"],accuracy=30,
                                guard=settings.LOCATION_BOUNDARY_GUARD_M)
            candidate["district"] = assessment.get("district") if assessment["status"]=="defined" else ""
            districts.add(candidate["district"])
        latitudes=[float(c["lat"]) for c in points]
        longitudes=[float(c["lon"]) for c in points]
        span=hypot(max(latitudes)-min(latitudes),
                   (max(longitudes)-min(longitudes))*cos(radians(latitudes[0])))*111320
        evidence["span_m"]=round(span)
        evidence["precision"]="building_cluster" if span<=30 else "district_only"
        if len(districts)==1 and "" not in districts:
            district=districts.pop()
            if base["district"]["trusted"] and base["district"]["value"]!=district:
                result.update(status="conflict",reason="Указанный район отличается от района всех найденных домов.")
                result["district"]["trusted"]=False
                return result
            result.update(status="defined",method="osm_district",
                          reason="Все точки полного адреса в одном районе. Точная точка требует выбора.")
            result["district"].update(value=district,source="osm",trusted=True)
            result["city"].update(source="osm",trusted=True)
            return result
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
        if (not info["count"] and p.location_result.get("method") in ("osm_house","osm_district")
                and p.location_result.get("status")=="defined"
                and p.location_result.get("inputs")==job.result["base"].get("inputs")):
            info=p.location_result["house_lookup"]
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
