from copy import copy
from decimal import Decimal
from django.test import TestCase
from . import test_business_fit as fixtures
from .test_scenario_audit import COMPLETE_DESCRIPTION
from .business import FORMATS
from .business_fit import defaults
from .models import RequestPremises
from .services import active_requirements, assess_premises, rank_premises
from .preferences import PreferenceForm


class GateMatrix(TestCase):
    setUp=fixtures.BusinessFitTests.setUp
    profile=fixtures.BusinessFitTests.profile
    candidate=fixtures.BusinessFitTests.candidate
    item=fixtures.BusinessFitTests.item
    assessment=fixtures.BusinessFitTests.assessment

    def test_four_column_client_report_wraps(self):
        from io import BytesIO
        from pypdf import PdfReader
        from uuid import uuid4
        from .services import evaluate, issue_report
        req=self.profile("pickup.standard")
        objects=[]
        for i in range(4):
            p=self.candidate(f"wide-{i}",price=60000,area_total=60+i*10)
            p.label="Длинное название помещения с отдельным входом и витриной " * 2 + str(i)
            p.deposit=Decimal(120000)
            p.utilities=None if i==2 else Decimal(4200)
            p.operating=Decimal(2300)
            p.save()
            RequestPremises.objects.create(request=req,premises=p)
            evaluate(p,self.user,req)
            objects.append(p)
        report=issue_report(req,objects,"",self.user,uuid4())
        text=" ".join(page.extract_text() for page in PdfReader(BytesIO(bytes(report.pdf))).pages)
        for label in ("180 000","66 500","Вариант 4","Деньги на открытие","Заключение риелтора"):
            self.assertIn(label,text)

    def test_visible_entry_payment(self):
        from django.template.loader import render_to_string
        req=self.profile("pickup.standard")
        p=self.candidate()
        p.district="Советский"
        p.location_confirmed=True
        p.location_result={}
        p.deposit=Decimal(55000)
        card=self.assessment(req,p)
        html=render_to_string("recommendation_card.html",{"card":card,"req":req})
        summary=html.split('<ul class="main-reasons"')[0].replace("\xa0"," ")
        self.assertIn("Советский район",summary)
        self.assertIn("Аренда + залог",summary)
        self.assertIn("100 000",summary)

    def test_weights(self):
        req=self.profile("pickup.standard")
        p=self.candidate()
        form=PreferenceForm({"pref-target":"60","pref-ready":"on","pref-weight_area_sqm":"3"},req)
        self.assertTrue(form.is_valid(),form.errors)
        req.business_answers["preferences"]=form.values()
        self.assertEqual(self.assessment(req,p)["rating"]["factors"]["W"],"0.750")
        req.business_answers["preferences"]["weight_repair_state"]="3"
        self.assertEqual(self.assessment(req,p)["rating"]["factors"]["W"],"0.500")
        p.rent=Decimal(300000)
        self.assertIsNone(self.assessment(req,p)["score"])

    def test_target_distance_and_financial_confidence(self):
        req=self.profile("pickup.standard")
        req.budget=Decimal(80000)
        req.business_answers={"selection":{"area_min":"35","area_max":"80"}}
        for size in (35,48,50,55,80):
            p=self.candidate(f"distance-{size}",price=70000,area_total=size,description=COMPLETE_DESCRIPTION,entrance_type="Отдельный")
            p.operating=Decimal(0)
            for utilities in (Decimal(0),None):
                p.utilities=utilities
                for target in (None,50,60,75):
                    with self.subTest(target=target,size=size,utilities=utilities):
                        req.business_answers["preferences"]={"target":str(target)} if target else {}
                        rating=self.assessment(req,p)["rating"]
                        expected=max(0,1-abs(size-target)/target) if target else 1
                        self.assertAlmostEqual(float(rating["factors"]["W"]),expected,delta=.00051)
                        self.assertEqual(rating["group"],"recommended" if utilities is not None else "provisional")
                        self.assertEqual(rating["provisional"],utilities is None)
                        self.assertLessEqual(rating["known_count"],rating["parameter_count"])

    def test_process_and_explicit_priority(self):
        from .business import recommendations
        from .business_fit import settings_for
        from .preferences import weight
        for code in FORMATS:
            with self.subTest(format=code):
                req=self.profile(code)
                req.business_answers={}
                config=defaults(req)
                self.assertFalse(set(config["preferred"]) & set(config["conditional"]))
                if code.startswith("office."):
                    self.assertEqual(config["customer_access"],code=="office.clients")
                req.business_answers=dict.fromkeys(("customers","storage","oversize","unloading","extraction"),"no")
                config=defaults(req)
                self.assertFalse(any(config[k] for k in ("customer_access","storage","loading","truck")))
                self.assertNotIn("separate_exhaust",config["engineering"])
                self.assertNotIn("separate_exhaust",recommendations(code,req.business_answers))
                req.business_answers.update(selection={"customer_access":True,"engineering":["water_supply"]},
                                            preferences={"weight_water_supply":"3"})
                self.assertTrue(settings_for(req)["customer_access"])
                self.assertEqual(settings_for(req)["engineering"],["water_supply"])
                self.assertEqual(weight(req,"water_supply"),3)

    def test_every_format(self):
        for i,code in enumerate(FORMATS):
            with self.subTest(format=code):
                self.exercise(i,code)

    def exercise(self,i,code):
        req=self.profile(code)
        req.budget=Decimal(80000)
        req.business_answers={"selection":{"area_min":"40","area_max":"100"}}
        category=defaults(req)["preferred"][0]
        params=dict(description=COMPLETE_DESCRIPTION, commercial_types=["free_purpose" if category=="service" else category],
                    entrance_type="Отдельный",price=70000,locality="Новосибирск")
        p=self.candidate(f"gate-{i}",**params)
        p.permitted_uses=[category]
        p.save()
        if code=="food.bakery":
            self.assertEqual(self.assessment(req,p)["rating"]["group"],"clarify")
            req.business_format="food.bakery_retail"
        req.save()
        rules=list(active_requirements(req))
        facts=list(p.observations.select_related("characteristic"))
        power=[o for o in facts if o.characteristic.code=="power_kw"]
        self.assertTrue(power)
        def check(name,expected,obs=facts,**kwargs):
            with self.subTest(format=code,scenario=name):
                obj=copy(p)
                for k,v in kwargs.items():
                    setattr(obj,k,v)
                card=assess_premises(req,obj,rules,obs,context=None,preliminary=True)
                self.assertEqual(card["rating"]["group"],expected,(card["rating"]["reasons"],[r["reason"] for r in card["rows"] if r["status"]!="pass"]))
                self.assertEqual(card["score"] is None,expected in ("clarify","excluded"))
        check("fit","recommended")
        req.budget=None
        check("budget absent","clarify")
        check("incomplete","clarify",area=None,utilities=None,rent=None,rate=None)
        req.budget=Decimal(80000)
        selection=req.business_answers.pop("selection")
        check("bounds absent","clarify")
        req.business_answers["selection"]=selection
        for key,quote in (("internet","интернет отдельно"),("cleaning","клининг согласуется индивидуально")):
            check(key,"recommended",pricing={"charges":[dict(key=key,mandatory=True,quote=quote,kind="missing")]})
        # Test sorting and admission from the same cards used by the comparison.
        from .shortlist_index import TOP_GROUPS
        from .recommendations import top_order
        ranked=[]
        for index,(base,utilities,expected) in enumerate((
            (70000,0,"recommended"),(79000,None,"provisional"),(81000,None,"excluded"))):
            obj=copy(p)
            obj.rent=Decimal(base)
            obj.utilities=utilities
            result=assess_premises(req,obj,rules,facts,context=None,preliminary=True)
            result.update(catalog_group=result["outcome"]["group"],category_rank=0)
            self.assertEqual(result["catalog_group"],expected)
            self.assertEqual(expected in TOP_GROUPS,index<2)
            ranked.append(result)
        self.assertEqual(sorted(reversed(ranked),key=top_order),ranked)
        self.assertLess(ranked[1]["score"], ranked[0]["score"])
        self.assertLess(ranked[1]["rating"]["known_count"],ranked[1]["rating"]["parameter_count"])
        self.assertTrue(ranked[1]["economics"]["budget_risk"])
        self.assertFalse(ranked[0]["rating"]["provisional"])
        safe=copy(p)
        safe.utilities=None
        self.assertGreater(assess_premises(req,safe,rules,facts,context=None,preliminary=True)["score"],ranked[1]["score"])
        req.business_answers["selection"]["excluded"]=["warehouse"]
        check("purpose","excluded",permitted_uses=["warehouse"])
        for size,group in ((20,"excluded"),(830,"excluded"),(None,"clarify")):
            check(f"area-{size}",group,area=Decimal(size) if size else None)
        check("strict","excluded",rent=Decimal(84000))
        req.business_answers["selection"].update(budget_mode="flex",budget_tolerance="10")
        check("flex","close",rent=Decimal(84000))
        check("deposit","recommended",deposit=Decimal(300000))
        check("utilities","provisional",utilities=None)
        check("unmentioned other","recommended",other_monthly=None)
        check("tax unknown","provisional",vat_mode="unknown")
        check("unit unknown","clarify",rent=None,rate=None)
        check("unavoidable expenses","excluded",rent=None,rate=None,utilities=Decimal(95000))
        check("partial expenses","clarify",rent=None,rate=None,utilities=Decimal(2000))
        check("low with unresolved unit","clarify",rent=Decimal(500),rate=None,
              pricing={"unit_uncertain":True,"reason":"Уточните единицу ставки"})
        check("offered block","recommended",area_scope="block",area=Decimal(55))
        req.business_answers["selection"]["budget_mode"]="strict"
        check("tenant mention is not a payment","provisional",rent=Decimal(80000),pricing={"charges":[
            dict(key="water",kind="missing",mandatory=True,condition="",currency="RUB",
                 quote="водоснабжение — электрическая мощность под запрос арендатора",period="month",basis="whole")]})
        check("base consumes budget","excluded",rent=Decimal(80000),pricing={"charges":[
            dict(key="security",kind="missing",mandatory=True,condition="",currency="RUB",
                 quote="охрана отдельно",period="month",basis="whole")]})
        rest=[o for o in facts if o not in power]
        check("missing","clarify",rest)
        weak=copy(power[0])
        weak.value=Decimal(1)
        check("weak","excluded",rest+[weak])
        req.districts=["Советский"]
        check("district","excluded",district="Центральный",location_confirmed=True)
        check("unknown","clarify",district="",location_confirmed=False,location_result={})
        req.districts=[]
        check("conflict","clarify",facts+[weak])
        pub=p.publications.get()
        pub.active=False
        check("inactive","excluded",fit_publications=[pub])
        rules[0].minimum=Decimal(60)
        check("changed requirement","excluded")
        rules[0].minimum=Decimal(5)
        check("changed price","excluded",rent=Decimal(300000))
        weak.value=Decimal(8)
        check("changed power","recommended",rest+[weak])
        b=self.candidate(f"copy-{i}",**params)
        b.merged_into=p
        b.save()
        for candidate in (p,b):
            RequestPremises.objects.create(request=req,premises=candidate)
        cards=rank_premises(req)[0]
        self.assertEqual(len(cards),1)
        self.assertEqual(cards[0]["rating"]["group"],"recommended")
        req.budget=Decimal(1000)
        self.assertFalse([r for r in rank_premises(req)[0] if r["rating"]["group"]=="recommended"])
