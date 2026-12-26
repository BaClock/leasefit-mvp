"""Run with manage.py test leasefit.accuracy_benchmark on disposable PostgreSQL."""
import json
import os
from decimal import Decimal
from django.db import transaction
from django.test import TestCase
from .accuracy_cases import cases, BRIEFS
from . import test_business_fit as fixtures
from .models import Requirement, Characteristic
from .recommendations import top_order

class Benchmark(TestCase):
    setUp=fixtures.BusinessFitTests.setUp
    profile=fixtures.BusinessFitTests.profile
    candidate=fixtures.BusinessFitTests.candidate
    item=fixtures.BusinessFitTests.item
    assessment=fixtures.BusinessFitTests.assessment

    def test_measure(self):
        for case in cases():
            if case["holdout"] and os.getenv("DEV_ONLY"):continue
            s,i=case["segment"],case["index"]
            fmt,use,_,low,kw,budget,feature,_=BRIEFS[s]
            with transaction.atomic():
                req=self.profile(fmt,low,low+30)
                req.budget=Decimal(budget)
                req.business_answers["selection"]["preferred"]=[use]
                req.requirements.update(minimum=kw)
                char=Characteristic.objects.get(code=feature,agency=None)
                Requirement.objects.create(request=req,name=feature,characteristic=char,unit=char.unit,
                    priority="required",operator="eq",expected=True,
                    structured_value="any_visitor" if feature=="visitor_entry" else None)
                obj=self.candidate(str(i+90000),area_total=case["size"],price=case["price"],
                                   description=case["text"],heating=None,commercial_types=[use])
                obj.permitted_uses=[use]
                if "Коммунальные отдельно" in case["text"]:
                    obj.utilities=None
                r=self.assessment(req,obj)
                g=r["outcome"]["group"]
                r.update(catalog_group=g,category_rank=0)
                result=dict(segment=s,index=i,group="prospect" if r["rating"].get("prospect") else g,
                    score=r["score"],factors=r["rating"]["factors"],expected=case["expected"],holdout=case["holdout"],
                    issues=[x["code"] for x in r["rows"] if x["status"]!="pass"],
                    question=case["question"],price=case["price"],size=case["size"],
                    order=top_order(r),missing=r["economics"]["missing"])
                print("MEASURE "+json.dumps(result,default=str),flush=True)
                transaction.set_rollback(True)
