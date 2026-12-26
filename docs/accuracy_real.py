"""Blind negative and missing-evidence controls. No imports of decision code."""
import re,random,json
from collections import Counter
from django.db.models import Count
from leasefit.models import ListingPublication,Premises
rng=random.Random(210012)
segments={39:(80,35,55),44:(80,15,65),34:(80,40,100),41:(70,35,100),38:(60,40,90),40:(50,15,65),42:(50,100,450),35:(30,20,60)}
skip={672,1455,256,6130,11509,5576,661,1255,577,579,5271,1481,1848,11412,109,2663,2763}
single=Premises.objects.filter(agency_id=1,is_demo=False,merged_into=None).annotate(n=Count('publications')).filter(n=1)
src=[]
for pk,s in ListingPublication.objects.filter(premises__in=single,active=True).order_by('pk').values_list('premises_id','snapshot').iterator():
    raw=s.get("structured_facts") or {}
    a=float((raw.get("area_sqm") or {}).get("value") or 0)
    d=(s.get("description") or "").lower()
    if a<=0 or pk in skip or not d or re.search(r'дел[еи]|част[ья]|нарез|блок|нескольк|помещени[яй] от|вариант[ыа]|от \d+ ?м|субар|кабинеты|площади от',d):continue
    src.append((pk,a,d,raw,s.get('categories') or []))
for r,(count,lo,hi) in segments.items():
    for label,n in [('outside',count//2),('missing',count//2)]:
        eligible=[]
        for pk,a,d,raw,c in src:
            if pk in skip:continue
            if label=='outside':
                if lo-2<a<hi+2:continue
            else:
                if not lo+1<=a<=hi-1:continue
                if r==40:
                    if 'office' not in c or 'heating' in raw or re.search('отоп|тепл|тёпл|батаре|радиат',d):continue
                elif 'power_kw' in raw or re.search('мощ|квт|килов|электр|kw|[0-9] ?[кk][вb]',d):continue
            eligible.append((pk,a))
        rng.shuffle(eligible)
        assert len(eligible)>=n,(r,label,len(eligible))
        for i,(pk,a) in enumerate(eligible[:n]):
            print(json.dumps(dict(request=r,pk=pk,area=a,expected=label,holdout=i%5==0)))
            skip.add(pk)
