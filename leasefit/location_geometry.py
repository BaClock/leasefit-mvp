"""Offline district geometry. All coordinates in public files are lon, lat."""
import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path
from shapely.geometry import Point, shape
from shapely.affinity import affine_transform
from shapely.ops import unary_union
from .geography import districts_for_city, place_key

DATA = Path(__file__).parent / "data/geography"
CITY_DATA = {"новосибирск": "novosibirsk"}


@lru_cache(maxsize=8)
def boundaries(city="Новосибирск"):
    folder = DATA / CITY_DATA[place_key(city)]
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    for name, digest in manifest["sha256"].items():
        if hashlib.sha256((folder/name).read_bytes()).hexdigest() != digest:
            raise ValueError("Локальные границы повреждены: " + name)
    polygons = {f["properties"]["name"]: shape(f["geometry"]) for f in json.loads((folder/"districts.geojson").read_text(encoding="utf-8"))["features"]}
    city_polygon = shape(json.loads((folder/"city.geojson").read_text(encoding="utf-8"))["geometry"])
    if set(polygons) != set(districts_for_city(city)) or not all(g.is_valid and not g.is_empty for g in [city_polygon, *polygons.values()]):
        raise ValueError("Набор районов не прошёл проверку")
    lon, lat = manifest["reference"]
    sx, sy = 111319.490793 * math.cos(math.radians(lat)), 111319.490793
    transform = [sx, 0, 0, sy, -lon*sx, -lat*sy]
    metric = {name: affine_transform(poly, transform) for name, poly in polygons.items()}
    union = unary_union(list(metric.values()))
    outer = affine_transform(city_polygon, transform)
    overlap = sum(g.area for g in metric.values()) - union.area
    gap = outer.difference(union).area
    outside = union.difference(outer).area
    if max(overlap, gap, outside) > 1:
        raise ValueError(f"Необъяснимое расхождение границ: overlap={overlap}, gap={gap}, outside={outside}")
    return manifest, metric, outer, transform


def locate(city, latitude, longitude, *, accuracy=100, guard=50):
    result = {"status": "unknown", "district": "", "reason": "Район не определён", "candidates": []}
    try:
        lat, lon = float(latitude), float(longitude)
        if not math.isfinite(lat+lon) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
            raise ValueError()
    except (TypeError, ValueError, OverflowError):
        return {**result, "reason": "Некорректные широта или долгота"}
    if place_key(city) not in CITY_DATA:
        return {**result, "reason": "Локальные границы этого города пока не подключены"}
    try:
        manifest, polygons, outer, transform = boundaries(city)
    except (ValueError, OSError, KeyError) as exc:
        return {**result, "reason": "Локальные границы недоступны или не прошли проверку", "error": str(exc)}
    point = affine_transform(Point(lon, lat), transform)
    if not outer.covers(point):
        swapped = affine_transform(Point(lat, lon), transform)
        return {**result, "status": "conflict", "reason": "Широта и долгота, возможно, перепутаны" if outer.covers(swapped) else "Координаты не соответствуют указанному городу", "boundary_version": manifest["version"]}
    hits = [name for name, polygon in polygons.items() if polygon.covers(point)]
    near = [name for name, polygon in polygons.items() if polygon.distance(point) <= guard+accuracy]
    result.update(boundary_version=manifest["version"], candidates=near, city_trusted=True,
        latitude=lat, longitude=lon, accuracy_m=accuracy, guard_m=guard)
    if len(hits) != 1:
        return {**result, "status": "ambiguous", "reason": "Точка находится на границе районов"}
    distance = polygons[hits[0]].boundary.distance(point)
    if distance <= guard+accuracy:
        return {**result, "status": "ambiguous", "reason": "Погрешность координат может изменить район", "distance_to_boundary_m": round(distance, 1)}
    return {**result, "status": "defined", "district": hits[0], "reason": "Район определён автоматически по координатам", "distance_to_boundary_m": round(distance, 1)}
