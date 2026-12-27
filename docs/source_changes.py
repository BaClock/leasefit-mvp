from leasefit.models import *
from collections import defaultdict
from django.conf import settings
import json
assert settings.UX_PREVIEW
jobs=DescriptionReparseJob.objects.filter(apply=True,status="complete",pk__in=[
    "ebd50972-e663-4573-9cb6-09bdc35cb799"])
assert jobs.count()==1
reasons=defaultdict(set)
for i in DescriptionReparseItem.objects.filter(job__in=jobs).select_related("publication"):
    pid=i.publication.premises_id
    x=i.before["pricing"];y=i.after["pricing"]
    for k,n in [('subject','предмет аренды'),('restrictions','запрет собственника'),('tax','условия НДС'),('partial_period','период цены'),('durations','срок и объект услуги'),('short_term','краткий срок'),('schedule','график'),('charges','состав платежей'),('evidence','источники ставки'),('reason','обоснование цены'),('areas','блок'),('monthly','расчёт аренды'),('rate','ставка'),('state','определённость цены'),('schedule_question','неясный график')]:
        if x.get(k)!=y.get(k):reasons[pid].add(n)
    if i.before['facts']!=i.after['facts']:reasons[pid].add("характеристики")
    if not reasons[pid]:reasons[pid].add('доказательства ставки')
print(json.dumps({k:sorted(v) for k,v in reasons.items()},ensure_ascii=False))
