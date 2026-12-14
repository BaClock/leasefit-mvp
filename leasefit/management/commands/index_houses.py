"""Load a complete OSM extract atomically. No client addresses leave the database."""
import json
from pathlib import Path
from collections import Counter
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Max
from shapely.geometry import Point
from shapely.affinity import affine_transform
from leasefit.location_geometry import boundaries
from leasefit.location import LocationContext
from leasefit.location_address import address_key, key_string
from leasefit.models import HousePoint, Premises


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("--file")
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **opts):
        counts = Counter()
        if opts["file"]:
            data = json.loads(Path(opts["file"]).read_text(encoding="utf-8"))
            if data.get("remark") or not data.get("osm3s",{}).get("timestamp_osm_base"):
                raise CommandError("Incomplete OSM dataset")
            dt = data["osm3s"]["timestamp_osm_base"]
            _, _, city, transform = boundaries()
            points = []
            for item in data["elements"]:
                tags=item.get("tags",{})
                xy=item.get("center",item)
                if "lat" not in xy or "lon" not in xy:
                    continue
                addr=address_key("Новосибирск", f'{tags.get("addr:street","")}, {tags.get("addr:housenumber","")}')
                if not addr or not city.covers(affine_transform(Point(xy["lon"],xy["lat"]),transform)):
                    continue
                key=key_string(addr)
                counts[key]+=1
                points.append(HousePoint(key=key, osm=f'{item["type"]}/{item["id"]}',
                                         latitude=xy["lat"], longitude=xy["lon"], dataset=dt))
            if len(points)<1000:
                raise CommandError("Unexpectedly small OSM extract")
            if opts["apply"]:
                with transaction.atomic():
                    version=HousePoint.objects.aggregate(value=Max("dataset"))["value"]
                    if version and dt < version:
                        raise CommandError("Срез OSM старше действующего индекса")
                    if len(points)<HousePoint.objects.count()*0.9:
                        raise CommandError("Число точек уменьшилось более чем на 10%. Проверьте полноту выгрузки.")
                    # Keep IDs on repeat imports and reject inconsistent duplicate OSM IDs.
                    unique={point.osm:point for point in points}
                    if len(unique)!=len(points):
                        raise CommandError("Повтор идентификатора OSM в выгрузке")
                    existing=HousePoint.objects.in_bulk(field_name="osm")
                    create,update=[],[]
                    fields=["key","latitude","longitude","dataset"]
                    for key,point in unique.items():
                        old=existing.pop(key,None)
                        if old is None:
                            create.append(point)
                        elif any(str(getattr(old,f))!=str(getattr(point,f)) if f in ("key","dataset")
                                 else float(getattr(old,f))!=round(getattr(point,f),7) for f in fields):
                            point.pk=old.pk
                            update.append(point)
                    if existing and version==dt:
                        raise CommandError("Не все ранее загруженные дома присутствуют в том же срезе")
                    HousePoint.objects.bulk_create(create,batch_size=500)
                    HousePoint.objects.bulk_update(update,fields,batch_size=500)
                    if existing:
                        HousePoint.objects.filter(pk__in=[p.pk for p in existing.values()]).delete()
                    self.stdout.write(f"added={len(create)} changed={len(update)} retired={len(existing)}")
            self.stdout.write(f"OSM {dt} objects={len(points)} applied={opts['apply']}")
        else:
            counts.update(HousePoint.objects.values_list("key",flat=True))
        stats=Counter()
        for p in Premises.objects.prefetch_related("publications").iterator(chunk_size=300):
            key = key_string(LocationContext.address(p,list(p.publications.all())))
            stats["all"] += 1
            if key:
                stats["full"] += 1
                stats["unique" if counts[key]==1 else "multiple" if counts[key] else "missing"] += 1
            if not p.location_confirmed and p.location_result.get("method")!="coordinates":
                stats["no_reliable_point"] += 1
                stats["resolvable"] += int(counts[key]==1)
        self.stdout.write(json.dumps({"keys":len(counts), "coverage":stats}))
