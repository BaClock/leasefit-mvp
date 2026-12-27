from decimal import Decimal
from django.test import TestCase
from django.urls import reverse
from . import test_business_fit as fixtures
from .models import Requirement, Characteristic, RequestPremises, Evaluation
from .services import evaluate


class SelectionPolicyTests(TestCase):
    setUp=fixtures.BusinessFitTests.setUp
    profile=fixtures.BusinessFitTests.profile
    candidate=fixtures.BusinessFitTests.candidate
    item=fixtures.BusinessFitTests.item
    assessment=fixtures.BusinessFitTests.assessment

    def setup_case(self,flex=True):
        req=self.profile("pickup.standard",35,55)
        req.budget=Decimal(80000)
        if flex:
            req.business_answers["selection"].update({key+suffix:value for key in ("budget","area_low","area_high") for suffix,value in (("_mode","flex"),("_tolerance","10"))})
        req.save()
        return req,self.candidate(area_total=45,price=75000)

    def test_preferences_rank_eligible_objects_without_rewarding_surplus(self):
        req,p=self.setup_case(False)
        req.business_answers["preferences"]={"target":"45","ready":True,"entry":"open","layout":"open","unloading":"street"}
        req.save()
        card=self.assessment(req,p)
        self.assertEqual(card["rating"]["group"],"recommended")
        self.assertLess(card["score"],100)
        self.assertIn("нет надёжных сведений"," ".join(card["rating"]["explanations"]))
        p.area=Decimal(55)
        p.observations.filter(characteristic__code="area_sqm").update(value=p.area)
        moved=self.assessment(req,p)
        self.assertLess(Decimal(moved["rating"]["factors"]["W"]),Decimal(card["rating"]["factors"]["W"]))
        p.observations.filter(characteristic__code="power_kw").update(value=150)
        self.assertEqual(self.assessment(req,p)["score"],moved["score"])
        p.rent=Decimal(300000)
        self.assertEqual(self.assessment(req,p)["rating"]["group"],"excluded")

    def test_reuse_and_invalidation(self):
        from unittest.mock import patch
        from django.db import connection
        if connection.vendor != "postgresql":
            self.skipTest("PostgreSQL index")
        from .models import ShortlistIndex,Premises
        req,p=self.setup_case(False)
        url=reverse("objects", args=[req.pk])
        with patch("leasefit.shortlist_index.MIN_CATALOG_SIZE",1):
            self.assertEqual(self.client.get(url).context["recommendation_counts"]["recommended"],1)
            self.assertEqual(ShortlistIndex.objects.count(),1)
            self.assertEqual(self.client.get(reverse("analysis",args=[req.pk])).context["top"][0]["p"].pk,p.pk)
            self.assertEqual(ShortlistIndex.objects.count(),1)
            Premises.objects.filter(pk=p.pk).update(rent=300000)
            self.assertEqual(self.client.get(url).context["excluded_count"],1)
            self.assertEqual(ShortlistIndex.objects.count(),2)
            self.assertEqual(self.client.get(url,{"show_excluded":1}).context["recommendation_page"].paginator.count,1)
            self.assertEqual(ShortlistIndex.objects.count(),2)
            self.assertEqual(self.client.get(url,{"area_min":100}).context["excluded_count"],0)
            self.assertEqual(ShortlistIndex.objects.count(),3)

    def test_catalog_cache_isolated_and_district_gate(self):
        from unittest.mock import patch
        from django.db import connection
        from .shortlist_index import fingerprint
        from .models import Premises, Agency
        from .location import policy
        if connection.vendor!="postgresql":
            self.skipTest("PostgreSQL index")
        req,p=self.setup_case(False)
        req.districts=["Советский"]
        req.save()
        key=fingerprint(req,{})
        other=Agency.objects.create(name="Соседнее агентство")
        Premises.objects.create(agency=other,label="Чужой объект")
        self.profile("office.internal")
        self.assertEqual(key,fingerprint(req,{}))
        url=reverse("objects",args=[req.pk])
        p.district="Ленинский"
        p.location_result={"method":"listing","policy":policy(),"district":{"trusted":True},"city":{"trusted":True}}
        p.save()
        self.assertNotEqual(key,fingerprint(req,{}))
        with patch("leasefit.shortlist_index.MIN_CATALOG_SIZE",1):
            self.assertEqual(sum(self.client.get(url).context["recommendation_counts"].values()),0)
            p.location_result["policy"]={"version":"old"}
            p.save()
            self.assertEqual(self.client.get(url).context["recommendation_counts"]["clarify"],1)
            p.location_result={}
            p.district="Советский"
            p.save()
            self.assertEqual(self.client.get(url).context["recommendation_counts"]["recommended"],1)

    def test_budget_acceptance_matrix_and_monotonic_score(self):
        req,p=self.setup_case()
        scores=[]
        for cost,group in ((75000,"recommended"),(80000,"recommended"),(84000,"close"),(88000,"close"),(100000,"excluded"),(88001,"excluded"),(300000,"excluded")):
            p.rent=Decimal(cost)
            card=self.assessment(req,p)
            self.assertEqual(card["rating"]["group"],group)
            if group=="excluded":self.assertIsNone(card["score"])
            else:scores.append(card["score"])
        self.assertEqual(scores,[100,95,80,65])
        self.assertIn("275%"," ".join(card["rating"]["reasons"]))

    def test_area_acceptance_matrix_and_independent_boundaries(self):
        req,p=self.setup_case()
        Requirement.objects.create(request=req,characteristic=Characteristic.objects.get(code="area_sqm"),name="Площадь",unit="м²",operator="range",minimum=35,maximum=55,priority="required")
        for area,group in ((20,"excluded"),(30,"excluded"),(31.5,"close"),(34,"close"),(35,"recommended"),(45,"recommended"),(55,"recommended"),(70,"excluded"),(58,"close"),(57,"close"),(60.5,"close"),(830,"excluded")):
            p.area=Decimal(str(area))
            p.observations.filter(characteristic__code="area_sqm").update(value=p.area)
            self.assertEqual(self.assessment(req,p)["rating"]["group"],group,area)
        req.business_answers["selection"]["area_low_mode"]="hard"
        p.area=Decimal(34)
        p.observations.filter(characteristic__code="area_sqm").update(value=p.area)
        self.assertEqual(self.assessment(req,p)["rating"]["group"],"excluded")
        req.business_answers["selection"]["area_high_mode"]="hard"
        for area,group in ((20,"excluded"),(30,"excluded"),(31.5,"excluded"),(34,"excluded"),(35,"recommended"),(45,"recommended"),(55,"recommended"),(70,"excluded"),(58,"excluded"),(57,"excluded"),(60.5,"excluded"),(830,"excluded")):
            p.area=Decimal(str(area))
            p.observations.filter(characteristic__code="area_sqm").update(value=p.area)
            self.assertEqual(self.assessment(req,p)["rating"]["group"],group)

    def test_wishes_are_separate_from_mandatory_threshold_and_duplicates(self):
        req,p=self.setup_case()
        req.requirements.filter(characteristic__code="power_kw").update(minimum=15)
        char=Characteristic.objects.get(code="power_kw")
        Requirement.objects.create(request=req,characteristic=char,name="Желательная мощность",unit="кВт",operator="gte",minimum=40,priority="desired")
        score=self.assessment(req,p)["score"]
        self.assertEqual(score,90)
        Requirement.objects.create(request=req,characteristic=char,name="Повтор пожелания",unit="кВт",operator="gte",minimum=40,priority="desired")
        self.assertEqual(self.assessment(req,p)["score"],score)

    def test_strict_missing_conflicting_and_zero_budget(self):
        req,p=self.setup_case(False)
        for cost,group in ((75000,"recommended"),(80000,"recommended"),(84000,"excluded"),(88000,"excluded"),(100000,"excluded"),(88001,"excluded"),(300000,"excluded")):
            p.rent=Decimal(cost)
            self.assertEqual(self.assessment(req,p)["rating"]["group"],group)
        p.rent=Decimal(84000)
        p.utilities=None
        self.assertEqual(self.assessment(req,p)["rating"]["group"],"excluded")
        p.rent=Decimal(75000)
        card=self.assessment(req,p)
        self.assertEqual(card["rating"]["group"],"provisional")
        self.assertTrue(card["rating"]["provisional"])
        self.assertIsNotNone(card["score"])
        p.commercial_status="conflict"
        p.rent=Decimal(300000)
        self.assertEqual(self.assessment(req,p)["rating"]["group"],"clarify")
        p.commercial_status="unverified"
        req.budget=Decimal(0)
        self.assertEqual(self.assessment(req,p)["rating"]["group"],"excluded")
        req.budget=None
        self.assertIsNone(self.assessment(req,p)["score"])

    def test_combined_deviations_unknown_division_and_top_order(self):
        from .recommendations import sort_key, top_order
        req,p=self.setup_case()
        p.rent=Decimal(84000)
        p.area=Decimal(57)
        card=self.assessment(req,p)
        self.assertEqual(card["rating"]["group"],"close")
        self.assertLess(card["score"],83)
        card.update(p=p,catalog_group="close",category_rank=False)
        self.assertEqual(top_order(card),sort_key(card,None))
        p.area_scope="division_unknown"
        self.assertEqual(self.assessment(req,p)["rating"]["group"],"clarify")
        p.rent=Decimal(300000)
        self.assertEqual(self.assessment(req,p)["rating"]["group"],"excluded")
        p.rent=Decimal(75000)
        p.area=None
        self.assertIsNone(self.assessment(req,p)["score"])

    def test_critical_violation_not_compensated_and_selected_matches_catalog(self):
        req,p=self.setup_case()
        p.observations.filter(characteristic__code="power_kw").update(value=1)
        card=self.assessment(req,p)
        self.assertEqual(card["rating"]["group"],"excluded")
        self.assertIsNone(card["score"])
        RequestPremises.objects.create(request=req,premises=p)
        p.save()
        result=evaluate(p,self.user,req).result
        self.assertEqual(result["rating"],card["rating"])

    def test_report_keeps_near_reason_without_claiming_full_match(self):
        from .services import report_snapshot
        req,p=self.setup_case()
        p.area=Decimal(34)
        p.save()
        RequestPremises.objects.create(request=req,premises=p)
        evaluate(p,self.user,req)
        report=report_snapshot(req,[p],"")
        obj=report["client_content"]["objects"][0]
        self.assertEqual(obj["comparison_status"],"Близкий вариант")
        self.assertIn("34",obj["limits"][0]["title"])
        self.assertEqual(report["client_content"]["summary"]["close"],["1"])
        self.assertEqual(report["broker_conclusion"]["code"],"conditional")

    def test_ordinary_listing_hides_excluded_but_action_reveals_them_read_only(self):
        req,p=self.setup_case(False)
        p.rent=Decimal(300000);p.save()
        url=reverse("objects",args=[req.pk])
        before=Evaluation.objects.count()
        page=self.client.get(url)
        self.assertEqual(page.context["recommendation_page"].paginator.count,0)
        self.assertEqual(page.context["excluded_count"],1)
        shown=self.client.get(url,{"show_excluded":1})
        self.assertEqual(shown.context["recommendation_page"].paginator.count,1)
        self.assertEqual(Evaluation.objects.count(),before)

    def test_startup_amounts_do_not_change_eligibility_or_score(self):
        from .services import report_snapshot
        req,p=self.setup_case(False)
        req.start_budget=Decimal(100000)
        req.save()
        for deposit in (Decimal(0),Decimal(300000),None):
            p.deposit=deposit
            p.save()
            card=self.assessment(req,p)
            self.assertEqual(card['rating']['group'],'recommended')
            self.assertEqual(card['score'],100)
            self.assertFalse(card['outcome']['financial_limits'])
            self.assertFalse(card['outcome']['primary'])
        p.deposit=Decimal(300000)
        p.save()
        card=self.assessment(req,p)
        self.assertIsNotNone(card['outcome']['startup_warning'])
        RequestPremises.objects.create(request=req,premises=p)
        evaluate(p,self.user,req)
        pdf=report_snapshot(req,[p],'')['client_content']['objects'][0]
        self.assertTrue(pdf['recommended'])
        self.assertFalse(pdf['blocked'])
        self.assertEqual(Decimal(pdf['rental_payment']),375000)

    def test_unaccepted_manual_monthly_data_cannot_be_recommended(self):
        req,p=self.setup_case(False)
        p.commercial_source_type='owner'
        p.commercial_status='unverified'
        p.location_confirmed=True
        card=self.assessment(req,p)
        self.assertEqual(card['rating']['group'],'clarify')
        self.assertIsNone(card['score'])
        p.commercial_status='confirmed'
        self.assertEqual(self.assessment(req,p)['score'],100)

    def test_four_counters_are_global_and_independent_of_visibility(self):
        req,p=self.setup_case()
        self.candidate('counter-close',price=84000,area_total=45)
        self.candidate('counter-excluded',price=300000,area_total=45)
        unknown=self.candidate('counter-unknown',price=75000,area_total=45)
        unknown.utilities=None
        unknown.save()
        url=reverse('objects',args=[req.pk])
        for query in ({},{'show_excluded':'1'},{'page':2}):
            response=self.client.get(url,query)
            counts=response.context['recommendation_counts']
            self.assertEqual([counts[k] for k in ('recommended','provisional','close','clarify','excluded')],[1,1,1,0,1])
            self.assertEqual(sum(counts.values()),4)
