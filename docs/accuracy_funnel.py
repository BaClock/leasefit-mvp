"""Read-only audit. Run via manage.py shell with PROFILE_IDS comma-separated."""
import json,os
from collections import Counter,defaultdict
from django.db.models import Q
from leasefit.models import Premises,ClientRequest
from leasefit.services import active_requirements,rank_premises,RULES_VERSION
from leasefit.recommendations import recommend_catalog_premises,with_availability,staff_availability,top_order
from django.conf import settings
assert settings.UX_PREVIEW
stages=['business_geography','business_purpose','area_sqm','budget','floor','visitor_entry','engineering','process','gate']
def stage(k):
    if k in stages:return k
    if k in ('business_area','area_sqm'):return 'area_sqm'
    if k in ('accessible_entrance','separate_entrance','visitor_access'):return 'visitor_entry'
    if k in ('water_supply','sewerage','power_kw','heating','ventilation','wet_points','separate_exhaust','supply_ventilation','gas_supply'):return 'engineering'
    return 'process'
for req in ClientRequest.objects.filter(pk__in=os.environ['PROFILE_IDS'].split(',')):
    qs=Premises.objects.filter(agency_id=req.agency_id)
    if not req.is_demo:qs=qs.filter(is_demo=False)
    active=with_availability(qs).filter(Q(has_publications=False)|Q(has_active_publication=True)|staff_availability())
    initial=[qs.count(),active.count(),active.filter(merged_into=None).count()]
    rules=list(active_requirements(req))
    cards=rank_premises(req,requirements=rules)[0]
    rows,counts=recommend_catalog_premises(req,qs,rules,{}, {r['p'].pk:r for r in cards})
    data={};ind=defaultdict(Counter);seq=Counter();one=Counter();two=Counter()
    group=Counter()
    for r in rows:
        p=r["p"];g=r["catalog_group"];c=r["economics"];t=r["rating"]
        checks={}
        for x in r["rows"]:
            if x['priority']!='required' or x['code'] in ('area_sqm','business_quality'):continue
            k=x['code'].removeprefix('business_') if x['code'] not in ('business_geography','business_purpose','business_area') else x['code']
            v=x['status']
            if v=='clarify' and any(w in x['reason'].lower() for w in ['конфликт','противореч','расходятся']):v='conflict'
            checks[k]=max([checks.get(k,"pass"),v],key=('pass','clarify','conflict','blocker').index)
        checks['budget']='blocker' if t['budget_excluded'] else 'conflict' if any(x["state"]=='conflict' for x in c['expenses']) else 'clarify' if req.budget is None or c["base"] is None or not r['outcome']['monthly']['confirmed'] else 'pass'
        for k,s in checks.items():ind[k][s]+=1
        gaps=[k for k,v in checks.items() if v!='pass']
        if g=='clarify' and all(checks[k]=='clarify' for k in gaps):
            if len(gaps)==1:one.update(gaps)
            if len(gaps)==2:two.update(gaps)
        failed={stage(k) for k in gaps}
        if g not in ['recommended','provisional']:failed.add('gate')
        for step in stages:
            if step in failed:break
            seq[step]+=1
        prospect=t.get('prospect')
        group['prospect' if prospect else g]+=1
        data[p.pk]=[g,r['score'],gaps,str(c['known_monthly']),bool(prospect),t["known_count"],t["parameter_count"]]
    top=sorted((r for r in rows if r["catalog_group"] in ('recommended','provisional')),key=top_order)[:5]
    print(json.dumps(dict(version=RULES_VERSION,pk=req.pk,format=req.business_format,agency=req.agency_id,demo=req.is_demo,initial=initial,evaluated=len(rows),seq=[seq[k] for k in stages],ind=ind,one=one,two=two,groups=group,top=[r["p"].pk for r in top],data=data)),flush=True)
