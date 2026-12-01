"""Convert explicitly downloaded OSM full relations; no runtime network access."""
import json,sys,hashlib
from pathlib import Path
from shapely.geometry import LineString, mapping
from shapely.ops import polygonize, unary_union
from shapely.validation import explain_validity

raw, dest = map(Path, sys.argv[1:])
dest.mkdir(parents=True, exist_ok=True)
features=[]
for path in sorted(raw.glob('relation-*.json')):
    data=json.loads(path.read_text(encoding='utf-8-sig'))
    identifier=int(path.stem.split('-')[1])
    nodes={e['id']:(e['lon'],e['lat']) for e in data['elements'] if e['type']=='node'}
    ways={e['id']:e for e in data['elements'] if e['type']=='way'}
    relation=next(e for e in data['elements'] if e['type']=='relation' and e['id']==identifier)
    rings={}
    for role in ('outer','inner'):
        lines=[LineString([nodes[n] for n in ways[m['ref']]['nodes']]) for m in relation['members'] if m['type']=='way' and m['role']==role]
        rings[role]=unary_union(list(polygonize(unary_union(lines)))) if lines else None
    geom=rings['outer']
    if rings['inner'] is not None:
        geom=geom.difference(rings['inner'])
    assert geom.is_valid, explain_validity(geom)
    assert geom.geom_type in ('Polygon','MultiPolygon') and not geom.is_empty
    feature={'type':'Feature','properties':{'name':relation['tags']['name'].removesuffix(' район'),
        'osm_relation':identifier,'osm_version':relation['version'],'osm_timestamp':relation['timestamp'],
        'admin_level':relation['tags']['admin_level'],'source_url':f'https://www.openstreetmap.org/relation/{identifier}'},'geometry':mapping(geom)}
    if identifier==1751445:
        city=feature
    else:
        features.append(feature)
result={'type':'FeatureCollection','features':features}
assert len(features)==10
for name,value in [('districts.geojson',result),('city.geojson',city)]:
    (dest/name).write_text(json.dumps(value,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
manifest={'city':'Новосибирск','version':'nsk-osm-2026-12-02-v1','retrieved_on':'2026-12-02',
    'source':'OpenStreetMap API 0.6 full relations','license':'ODbL-1.0','license_url':'https://opendatacommons.org/licenses/odbl/1-0/',
    'attribution':'© OpenStreetMap contributors','copyright_url':'https://www.openstreetmap.org/copyright',
    'crs':'EPSG:4326','coordinate_order':'longitude,latitude','reference':[83.0,55.0],
    'relations':[f['properties'] for f in features],'city_relation':city['properties'],
    'sha256':{name:hashlib.sha256((dest/name).read_bytes()).hexdigest() for name in ('districts.geojson','city.geojson')}}
(dest/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
print('Created',len(features),'validated geometries')
