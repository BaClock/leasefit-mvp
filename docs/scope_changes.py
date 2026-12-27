from leasefit.models import *
from collections import defaultdict
from django.conf import settings
import json
assert settings.UX_PREVIEW
jobs=DescriptionReparseJob.objects.filter(apply=True,status="complete",pk__in=[
    "82bbc9c8-e8f0-4fb1-8547-9f3f5b71264e"])
assert jobs.count()==1
reasons=defaultdict(set)
for i in DescriptionReparseItem.objects.filter(job__in=jobs).select_related("publication"):
    pid=i.publication.premises_id
    x=i.before["pricing"];y=i.after["pricing"]
    for k,n in [('subject','предмет аренды'),('durations','срок и объект услуги'),('short_term','краткий срок'),('schedule','график'),('charges','состав платежей'),('areas','блок'),('monthly','расчёт аренды'),('rate','ставка'),('state','определённость цены'),('schedule_question','неясный график')]:
        if x.get(k)!=y.get(k):reasons[pid].add(n)
    if i.before['facts']!=i.after['facts']:reasons[pid].add("характеристики")
    if not reasons[pid]:reasons[pid].add('доказательства ставки')
print(json.dumps({k:sorted(v) for k,v in reasons.items()},ensure_ascii=False))
