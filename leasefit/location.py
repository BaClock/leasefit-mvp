"""One offline location decision for cards, selection, comparison and reports."""
import hashlib
import json
import math
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from .geography import district_key, districts_for_city, place_key, requested_districts
from .location_address import address_key, city_key, key_string
from .location_geometry import boundaries, locate, CITY_DATA
from .models import Agency, Premises, ListingPublication, LocationAddressCache, LocationDecision

VERSION = "geo-v1"
GEO_KEYS = ("city", "district", "label", "address", "state")
DETAIL_KEYS = ("lat", "lon", "street", "house_number", "coordinate_accuracy_m", "geo_accuracy", "location_accuracy", "coordinates_exact", "location_is_exact", "geo_precision")


def digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,default=str).encode()).hexdigest()


def policy():
    try:
        version = boundaries()[0]["version"]
    except (OSError, ValueError, KeyError):
        version = 'unavailable'
    return {"version": VERSION, "boundaries": version, "guard_m": settings.LOCATION_BOUNDARY_GUARD_M,
        "default_accuracy_m": settings.LOCATION_DEFAULT_ACCURACY_M, "repeated_point_limit": settings.LOCATION_REPEATED_POINT_LIMIT}


def publications(p):
    return list(p.publications.all()) if p.pk else []


def declared(p):
    data = dict(p.location_declared or {"city":p.city,"district":p.district})
    old = p.location_result or {}
    for field in ("city", "district"):
        if old and getattr(p,field) != old.get(field,{}).get("value",getattr(p,field)):
            data[field] = getattr(p,field)
    data["address"] = p.label
    return data


def evidence(p, pubs=None):
    pubs = publications(p) if pubs is None else pubs
    old = p.location_result or {}
    typed = [str(p.latitude) if p.latitude is not None else None, str(p.longitude) if p.longitude is not None else None]
    auto = old.get("stored_coordinates") == typed and old.get("coordinate_source") in ("listing", "osm")
    return {"declared":declared(p), "manual":p.location_confirmed,
        "coordinates":None if auto or all(v is None for v in typed) else typed, "accuracy":p.coordinate_accuracy_m, "quality":p.coordinate_quality,
        "publications":[{"id":q.pk,"version":q.version,"active":q.active,
            **{k:q.snapshot.get(k) for k in GEO_KEYS},
            "details":{k:q.snapshot.get("details",{}).get(k) for k in DETAIL_KEYS}} for q in pubs]}


def signature(p, pubs=None):
    return digest({"inputs":evidence(p,pubs),"policy":policy()})


def point_key(lat,lon):
    try:
        a,b=float(lat),float(lon)
        return f"{a:.7f},{b:.7f}" if math.isfinite(a+b) else ""
    except (TypeError,ValueError,OverflowError):
        return ""


@lru_cache(maxsize=1)
def reference_addresses():
    path=Path(__file__).parent/'data/geography/novosibirsk/verified_addresses.json'
    return json.loads(path.read_text(encoding='utf-8')) if path.exists() else []


class LocationContext:
    """Frozen catalog-wide duplicate risks; private address cache is agency scoped."""
    def __init__(self, objects=(), *, complete=False):
        self.duplicates=defaultdict(dict)
        self.cache=defaultdict(list)
        objects=list(objects)
        manual_ids=[p.pk for p in objects if p.location_confirmed]
        manual_sources=list(Premises.objects.filter(location_confirmed=True).exclude(pk__in=manual_ids).prefetch_related('publications'))
        for ref in reference_addresses():
            self.cache[(None,key_string(ref['address']))].append({**ref,'method':'reference_cache'})
        for p in [*objects,*manual_sources]:
            pubs=publications(p)
            ev=evidence(p,pubs)
            addr=self.address(p,pubs)
            address=key_string(addr) or place_key(p.city+'|'+p.label)
            pairs=[]
            if ev['coordinates'] and any(v is not None for v in ev['coordinates']):
                pairs.append(ev['coordinates'])
            pairs.extend((q.snapshot.get('details',{}).get('lat'),q.snapshot.get('details',{}).get('lon')) for q in pubs if q.active)
            for lat,lon in pairs if complete or not p.pk else ():
                if key:=point_key(lat,lon):
                    self.duplicates[(p.agency_id,key)][p.pk]=address
            if p.location_confirmed and addr and district_key(p.district) in {district_key(x) for x in districts_for_city(p.city)}:
                self.cache[(p.agency_id,key_string(addr))].append({'district':p.district,'method':'manual_cache','source_premises_id':p.pk,'source_signature':signature(p,pubs),'address':addr})
        if not complete:
            # Use only saved coordinates and addresses; never perform a web lookup.
            for q in ListingPublication.objects.filter(active=True).order_by('pk').values('agency_id','premises_id','snapshot__details__lat','snapshot__details__lon','snapshot__details__street','snapshot__details__house_number','snapshot__address','snapshot__city','premises__city','premises__label'):
                key=point_key(q['snapshot__details__lat'],q['snapshot__details__lon'])
                addr=address_key(q['premises__city'],q['premises__label']) or address_key(q['snapshot__city'] or q['premises__city'],q['snapshot__address'] or q['premises__label'],street=q['snapshot__details__street'] or '',house=q['snapshot__details__house_number'] or '')
                if key:
                    self.duplicates[(q['agency_id'],key)].setdefault(q['premises_id'],key_string(addr) or place_key(q['premises__city']+'|'+q['premises__label']))
            for q in Premises.objects.exclude(latitude=None).exclude(longitude=None).values('pk','agency_id','latitude','longitude','city','label'):
                addr=address_key(q['city'],q['label'])
                self.duplicates[(q['agency_id'],point_key(q['latitude'],q['longitude']))].setdefault(q['pk'],key_string(addr) or place_key(q['city']+'|'+q['label']))
        for entry in LocationAddressCache.objects.filter(active=True).select_related('source_premises').prefetch_related('source_premises__publications'):
            source=entry.source_premises
            if source and source.location_confirmed and signature(source)==entry.source_signature:
                self.cache[(entry.agency_id,key_string(entry.address))].append({'district':entry.district,'method':'manual_cache','source_premises_id':source.pk,'source_signature':entry.source_signature,'address':entry.address})

    @staticmethod
    def address(p,pubs):
        d=declared(p)
        return address_key(d.get('city',''),p.label) or next((a for q in pubs if q.active and (a:=address_key(q.snapshot.get('city') or p.city,q.snapshot.get('address') or q.snapshot.get('label') or '',street=q.snapshot.get('details',{}).get('street',''),house=q.snapshot.get('details',{}).get('house_number','')))),None)


def decide(p, context=None, pubs=None):
    pubs=publications(p) if pubs is None else pubs
    context=context or LocationContext([p])
    ev=evidence(p,pubs)
    d=ev['declared']
    city=d.get('city') or next((q.snapshot.get('city') for q in pubs if q.active and q.snapshot.get('city')), '') or p.city
    names={district_key(n):n for n in districts_for_city(city)}
    result={'status':'unknown','method':'unknown','reason':'Район не определён','policy':policy(),
        'city':{'value':city,'trusted':False,'source':'unknown'},
        'address':{'value':p.label,'trusted':False,'source':'unknown'},
        'district':{'value':p.district,'trusted':False,'source':'unknown'},
        'inputs':ev,'coordinate_candidates':[]}
    coords=[]
    if ev['coordinates'] and any(v is not None for v in ev['coordinates']):
        coords.append({'latitude':ev['coordinates'][0],'longitude':ev['coordinates'][1],'source':'card','accuracy':p.coordinate_accuracy_m,'quality':p.coordinate_quality})
    for q in pubs:
        if not q.active:
            continue
        data=q.snapshot.get('details',{})
        if data.get('lat') is not None or data.get('lon') is not None:
            approximate=any(str(data.get(k,'')).casefold() in ('false','нет','0') for k in ('location_is_exact','coordinates_exact')) or str(data.get('geo_precision','')).casefold() in ('city','street','approximate','район','улица')
            coords.append({'latitude':data.get('lat'),'longitude':data.get('lon'),'source':'listing','publication_id':q.pk,'publication_version':q.version,
                'source_url':q.snapshot.get('url',''),'retrieved_at':q.checked_at.isoformat() if q.checked_at else None,
                'accuracy':data.get('coordinate_accuracy_m') or data.get('geo_accuracy') or data.get('location_accuracy'),
                'quality':'approximate' if approximate else 'unknown'})
    addresses={key_string(a) for q in pubs if q.active and (a:=address_key(q.snapshot.get('city') or city,q.snapshot.get('address') or q.snapshot.get('label') or ''))}
    own_addr=address_key(city,p.label)
    if own_addr: addresses.add(key_string(own_addr))
    addr=context.address(p,pubs)
    result['address'].update(parts=addr,source='listing' if pubs else 'card')
    advertised={names.get(district_key(q.snapshot.get('district') or ''),q.snapshot.get('district') or '') for q in pubs if q.active and q.snapshot.get('district')}
    if not pubs and d.get('district'):
        advertised.add(names.get(district_key(d['district']),d['district']))
    cities={city_key(q.snapshot.get('city') or '') for q in pubs if q.active and q.snapshot.get('city')}
    if city: cities.add(city_key(city))
    city_known=bool(city and (p.location_confirmed or pubs or p.commercial_source_type=='listing'))
    result['city'].update(trusted=city_known,source='listing' if pubs or p.commercial_source_type=='listing' else 'manual' if p.location_confirmed else 'unknown')
    cache=context.cache.get((p.agency_id,key_string(addr)),[])+context.cache.get((None,key_string(addr)),[]) if addr else []
    cached={c['district'] for c in cache}
    geo=[]
    for coord in coords:
        try: accuracy=max(0,float(coord['accuracy'])) if coord['accuracy'] is not None else settings.LOCATION_DEFAULT_ACCURACY_M
        except (ValueError,TypeError): accuracy=settings.LOCATION_DEFAULT_ACCURACY_M
        loc=locate(city or 'Новосибирск',coord['latitude'],coord['longitude'],accuracy=accuracy,guard=settings.LOCATION_BOUNDARY_GUARD_M)
        count=len(set(context.duplicates.get((p.agency_id,point_key(coord['latitude'],coord['longitude'])),{}).values()))
        if coord['quality']=='approximate' or p.coordinate_quality=='approximate':
            loc.update(status='ambiguous',reason='Координаты приблизительные')
        elif count>=settings.LOCATION_REPEATED_POINT_LIMIT:
            loc.update(status='ambiguous',reason='Одинаковые координаты у множества разных адресов')
        elif coord['latitude'] is not None and coord['longitude'] is not None:
            try:
                lat,lon=float(coord['latitude']),float(coord['longitude'])
                if abs(lat-round(lat,3))<1e-10 and abs(lon-round(lon,3))<1e-10 and coord['quality']!='verified':
                    loc.update(status='ambiguous',reason='Координаты приблизительные: точка округлена')
                if math.hypot((lat-55.03045)*111320,(lon-82.92017)*63850)<30 and coord['quality']!='verified':
                    loc.update(status='ambiguous',reason='Координаты центра города требуют уточнения')
            except (TypeError,ValueError): pass
        result['coordinate_candidates'].append({**coord,'assessment':loc})
        geo.append(loc)
    reliable=[(c,g) for c,g in zip(coords,geo) if g['status']=='defined']
    if reliable:
        first=reliable[0][0]
        for c,g in reliable[1:]:
            distance=math.hypot((float(c['latitude'])-float(first['latitude']))*111320,(float(c['longitude'])-float(first['longitude']))*63850)
            if distance>max(150,g['accuracy_m']+reliable[0][1]['accuracy_m']):
                g.update(status='conflict',reason='Координаты публикаций указывают на разные объекты')
        for ref in cache:
            if ref.get('latitude') is not None and ref.get('longitude') is not None:
                distance=math.hypot((float(ref['latitude'])-float(first['latitude']))*111320,(float(ref['longitude'])-float(first['longitude']))*63850)
                if distance>max(150,reliable[0][1]['accuracy_m']):
                    reliable[0][1].update(status='conflict',reason='Координаты не соответствуют проверенному полному адресу')
    manual = p.location_confirmed and bool(city)
    if manual:
        result.update(status='defined' if p.district else 'unknown',method='manual',reason='Местоположение проверено сотрудником' if p.district else 'Район не определён')
        result['city'].update(trusted=True,source='manual')
        result['district'].update(value=p.district,trusted=bool(p.district and (not names or district_key(p.district) in names)),source='manual')
        result['address'].update(trusted=bool(addr),source='manual')
        result['warnings']=[g['reason'] for g in geo if g['status']!='defined']
        return result
    if len(cities)>1 or len(addresses)>1:
        result.update(status='conflict',reason='Источники содержат разные города или полные адреса')
        result['city']['trusted']=len(cities)==1 and city_known
        return result
    if len(advertised)>1:
        return {**result,'status':'conflict','reason':'Публикации содержат разные районы','advertised_districts':sorted(advertised)}
    if geo:
        failures=[g for g in geo if g['status']!='defined']
        found={g['district'] for g in geo if g['status']=='defined'}
        if failures or len(found)!=1:
            if any(g.get('city_trusted') for g in geo): result['city']['trusted']=True
            if any(g['status']=='conflict' for g in geo): result['city']['trusted']=False
            return {**result,'status':'conflict' if len(found)>1 or any(g['status']=='conflict' for g in geo) else 'ambiguous',
                'reason':'Координаты разных источников противоречат друг другу' if len(found)>1 else failures[0]['reason'] if failures else 'Район не определён'}
        district=next(iter(found))
        # A checked full address is an independent guard against misplaced pins.
        if cached and cached!={district} or advertised and advertised!={district}:
            return {**result,'status':'conflict','reason':'Адрес, район объявления и координаты противоречат друг другу',
                'computed_district':district,'advertised_districts':sorted(advertised),'cached_districts':sorted(cached)}
        chosen=result['coordinate_candidates'][0]
        result.update(status='defined',method='coordinates',reason='Район определён автоматически по координатам',coordinate_source=chosen['source'],
            latitude=chosen['latitude'],longitude=chosen['longitude'])
        result['city'].update(value=city or 'Новосибирск',trusted=True,source='coordinates')
        result['district'].update(value=district,trusted=True,source='coordinates')
        if cache: result['address'].update(trusted=True,source='verified_cache')
    elif cache:
        if len(cached)!=1 or advertised and advertised!=cached:
            return {**result,'status':'conflict','reason':'Адресный кэш и район объявления противоречат друг другу'}
        district=next(iter(cached))
        result.update(status='defined',method='address_cache',reason='Район определён по проверенному полному адресу',cache_sources=cache)
        result['city'].update(trusted=True,source='verified_cache')
        result['address'].update(trusted=True,source='verified_cache')
        result['district'].update(value=district,trusted=True,source='verified_cache')
    elif advertised and (not names or district_key(next(iter(advertised))) in names):
        district=next(iter(advertised))
        result.update(status='defined',method='listing',reason='Район указан в объявлении')
        result['district'].update(value=district,trusted=city_known,source='listing')
    return result


def material(result):
    return {k:result.get(k) for k in ('status','method','reason','city','address','district','computed_district','advertised_districts','cached_districts','policy','latitude','longitude')}


@transaction.atomic
def apply_decision(p,result,*,bump=True):
    before=material(p.location_result or {})
    p.location_declared=declared(p)
    result=deepcopy(result)
    for field in ('city','district'):
        if result[field]['trusted']:
            setattr(p,field,result[field]['value'])
        result[field]['value']=getattr(p,field)
    update_fields=['city','district','location_declared','location_result']
    if result.get('latitude') is not None and result.get('longitude') is not None:
        p.latitude=Decimal(str(result['latitude']));p.longitude=Decimal(str(result['longitude']))
        result['stored_coordinates']=[format(p.latitude,'.7f'),format(p.longitude,'.7f')]
        update_fields+=['latitude','longitude']
    elif (p.location_result.get("coordinate_source") == "osm" and not p.location_confirmed
          and not result.get("inputs", {}).get("coordinates")):
        p.latitude = p.longitude = None
        update_fields += ['latitude','longitude']
    changed = before!=material(result)
    old=p.location_result or {}
    if not changed and old.get('inputs')==result.get('inputs') and old.get('coordinate_candidates')==result.get('coordinate_candidates') and old.get('house_lookup')==result.get('house_lookup'):
        return False
    result['determined_at']=timezone.now().isoformat()
    p.location_result=result
    if bump and changed:
        p.version+=1
        update_fields+=['version','updated_at']
    p.save(update_fields=update_fields)
    LocationDecision.objects.create(premises=p,source_premises_id=p.pk,premises_version=p.version,before=old,result=result)
    # Cache only explicit manual decisions for complete house-level addresses.
    addr=result['address'].get('parts')
    LocationAddressCache.objects.filter(source_premises=p).update(active=False)
    if p.location_confirmed and addr and result['district']['trusted']:
        LocationAddressCache.objects.update_or_create(agency_id=p.agency_id,address_hash=digest(addr),defaults={
            'address':addr,'district':p.district,'source_premises':p,'source_signature':signature(p),
            'provenance':{'source':'manual','premises_id':p.pk,'premises_version':p.version,'boundary_version':result['policy']['boundaries']},'active':True,'updated_at':timezone.now()})
    else:
        LocationAddressCache.objects.filter(source_premises=p).update(active=False)
    return changed


def refresh_location(p,*,bump=True,context=None):
    from .house_lookup import schedule
    pubs = publications(p)
    # A missing point cannot have duplicate-coordinate risk. Avoid scanning every listing.
    ev = evidence(p, pubs)
    if context is None and not ev['coordinates'] and not any(
            x['details']['lat'] is not None or x['details']['lon'] is not None for x in ev['publications']):
        context = LocationContext([p], complete=True)
    result = decide(p, context, pubs)
    return schedule(p, result, bump=bump)


def location_state(p):
    # Only the display fields below are mutated. The source history can be large.
    data=dict(p.location_result or {})
    for field in ("city","district","address"):
        if field in data:
            data[field]=dict(data[field])
    if not data:
        known=p.location_confirmed or p.commercial_source_type=='listing' or bool(getattr(p,'has_active_publication',False))
        conflict=any(r['key'] in ('city','district','label') for r in p.listing_conflicts) and not p.location_confirmed
        data={'status':'defined' if known and not conflict and p.district else 'unknown','method':'manual' if p.location_confirmed else 'listing' if known else 'unknown',
            'reason':'Местоположение требует уточнения' if conflict or not known else 'Район не определён' if not p.district else 'Местоположение проверено сотрудником' if p.location_confirmed else 'Район указан в объявлении',
            'city':{'value':p.city,'trusted':bool(p.city and known and not conflict)},'address':{'value':p.label,'trusted':bool(p.location_confirmed and address_key(p.city,p.label))},
            'district':{'value':p.district,'trusted':bool(p.district and known and not conflict)}}
    if data.get('method')!='manual' and data.get('policy') and data['policy']!=policy():
        data['district']['trusted']=False
        data['reason']='Границы или параметры проверки изменились; обновите определение района'
    data['city']['value']=p.city
    data['district']['value']=p.district
    labels={'osm':'Дом OpenStreetMap','manual':'Проверено сотрудником','listing':'Объявление','coordinates':'По координатам','verified_cache':'Проверенный полный адрес','unknown':'Не указан'}
    for field in ('city','address','district'):
        if field in data:
            data[field]['source_label']=labels.get(data[field].get('source','unknown'),'Не указан')
    if data.get('determined_at'):
        parsed = parse_datetime(data['determined_at'])
        data['checked_display'] = timezone.localtime(parsed).strftime('%d.%m.%Y %H:%M · Новосибирск, UTC+7') if parsed and timezone.is_aware(parsed) else data['determined_at']
    return data


def geography_result(req,p):
    state=location_state(p)
    districts,unresolved=requested_districts(req,())
    if unresolved or not req.city or not state['city']['trusted']:
        return 'clarify',state['reason'] if state['status']=='conflict' else 'Город требует уточнения',state
    if city_key(p.city)!=city_key(req.city):
        return 'blocker','Город не соответствует профилю бизнеса',state
    if districts and not state['district']['trusted']:
        return 'clarify',state['reason'],state
    if districts and district_key(p.district) not in {district_key(n) for n in districts}:
        return 'blocker','Район не соответствует профилю бизнеса',state
    return 'pass','Город и выбранные районы соответствуют профилю' if districts else 'Город соответствует профилю; допустим любой район',state

