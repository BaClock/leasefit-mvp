from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from django.test import TestCase
from django.template.loader import render_to_string
from pypdf import PdfReader

from . import test_business_fit as fixtures
from .description_analysis import extract
from .models import RequestPremises
from .services import evaluate, issue_report


class ReviewCases(TestCase):
    setUp = fixtures.BusinessFitTests.setUp
    profile = fixtures.BusinessFitTests.profile
    candidate = fixtures.BusinessFitTests.candidate
    item = fixtures.BusinessFitTests.item
    assessment = fixtures.BusinessFitTests.assessment

    def test_fee(self):
        req = self.profile("pickup.standard")
        req.budget = Decimal(60500)
        for i, phrase in enumerate(("Обязательная доплата за интернет 1 000 ₽ в месяц",
                                    "Дополнительно оплачивается интернет 1 000 ₽ в месяц")):
            with self.subTest(phrase=phrase):
                p = self.candidate(str(i+20), price=60000, description="Мощность 45 кВт. " + phrase)
                card = self.assessment(req, p)
                self.assertEqual(Decimal(card["economics"]["known_monthly"]), 60000)
                self.assertEqual(card["rating"]["group"], "recommended")
                self.assertTrue(any(t["key"]=="internet" and not t["mandatory"] and t["value"]=="1000.00"
                                    for t in p.pricing["charges"]))
                score = card["score"]
                p.pricing = {}
                self.assertEqual(self.assessment(req,p)["score"],score)

    def test_limits_and_top(self):
        from .shortlist_index import shortlist
        req = self.profile("pickup.standard")
        req.budget = Decimal(60500)
        cards = []
        for i in range(7):
            p = self.candidate(str(i+120), price=60000, description="Мощность 45 кВт. Интернет отдельно 990 ₽.")
            if not i:
                p.utilities = None
            card = self.assessment(req,p)
            card["catalog_group"] = card["outcome"]["group"]
            card["category_rank"] = 0
            cards.append(card)
        for n in (0,1,3,5,6,7):
            _,top,_,_ = shortlist(req,None,n,{},lambda _: (cards[:n],{}),
                                  analysis=True,excluded=False,page_number=1)
            self.assertEqual(len({r["p"].pk for r in top}),min(n,5))
            self.assertEqual([r["catalog_group"] for r in top],
                             ["recommended"]*min(max(n-1,0),5)+["provisional"]*(0<n<=5))
        for i,(fee,status) in enumerate(((" 1 000 ₽ в месяц","excluded"),("","provisional"))):
            p = self.candidate(str(130+i), price=60000,
                description="Мощность 45 кВт. Арендатор отдельно оплачивает уборку снега"+fee)
            self.assertEqual(self.assessment(req,p)["rating"]["group"],status)
        req.budget=Decimal(60000)
        self.assertEqual(self.assessment(req,p)["rating"]["group"],"excluded")

    def test_shared(self):
        req = self.profile("pickup.standard")
        req.requirements.update(minimum=40)
        for i, phrase in enumerate(("50 кВт на два помещения", "На все помещения выделено 60 кВт")):
            with self.subTest(phrase=phrase):
                p = self.candidate(str(i+30), description=phrase)
                self.assertEqual(self.assessment(req, p)["rating"]["group"], "clarify")

    def block(self):
        req = self.profile("pickup.standard", 40, 60)
        req.business_answers["preferences"] = {"target":"60"}
        req.budget = Decimal(80000)
        req.save()
        p = self.candidate(price=1200, price_unit="за м²", area_total=150,
                           description="Сдаются блоки 40, 50 и 60 м². Мощность блока 45 кВт.")
        p.operating = Decimal(12000)
        p.deposit = p.commission = Decimal(100000)
        p.save()
        return req, p

    def test_block(self):
        req, p = self.block()
        card = self.assessment(req, p)
        self.assertEqual(card["p"].area, 50)
        self.assertEqual(Decimal(card["economics"]["known_monthly"]), 72000)
        self.assertEqual(card["rating"]["group"], "recommended")

    def test_additional_terms(self):
        from .test_charge_terms import object_for
        from .services import economics
        for phrase, total, missing in (
            ("Необязательная доплата за интернет 1 000 ₽ в месяц", 60000, False),
            ("Обязательная доплата за интернет 1 000 ₽ в месяц включена в стоимость", 60000, False),
            ("Обязательная доплата за интернет по договору", 60000, False),
            ("Обязательная доплата за интернет 1 000 ₽ в месяц. Дополнительно оплачивается интернет 1 000 ₽ в месяц", 60000, False),
        ):
            with self.subTest(phrase=phrase):
                e = economics(object_for(phrase))
                self.assertEqual(Decimal(e["known_monthly"]), total)
                self.assertEqual(any("Интернет" in x for x in e["missing"]), missing)

    def test_local_power(self):
        for phrase, expected in (
            ("50 кВт на два помещения. Для блока выделено 42 кВт", 42),
            ("На все помещения выделено 60 кВт. Можно увеличить до 80 кВт", None),
            ("Мощность блока 15 кВт с увеличением до 50 кВт", 15),
        ):
            value = extract(phrase)["facts"].get("power_kw", {}).get("value")
            self.assertEqual(Decimal(value) if value else None, expected)

    def test_missing_and_manual(self):
        req, p = self.block()
        p.utilities = None
        card = self.assessment(req, p)
        self.assertEqual(card["p"].area, 50)
        self.assertFalse(card["economics"]["complete"])
        self.assertEqual(card["rating"]["group"], "provisional")
        p.commercial_status = "confirmed"
        self.assertEqual(self.assessment(req, p)["p"].area, p.area)

    def test_rendered_results(self):
        req, block = self.block()
        req.requirements.update(minimum=40)
        fee = self.candidate("81", price=79500, description="Мощность 45 кВт. Арендатор отдельно оплачивает уборку снега 1 000 ₽ в месяц.")
        shared = self.candidate("82", price=40000, description="50 кВт на два помещения")
        objects = [block, fee, shared]
        def compact(s):
            return "".join(s.lower().split())
        for p, status, token in zip(objects, ("recommended","excluded","clarify"), ("72000","80500","мощност")):
            p.label = "Проверка " + str(p.pk)
            p.save()
            RequestPremises.objects.create(request=req,premises=p)
            card = self.assessment(req,p)
            self.assertEqual(card["rating"]["group"],status)
            html = render_to_string("recommendation_card.html", {"card":card,"req":req})
            self.assertIn(token, compact(html))
            evaluate(p,self.user,req)
        page = self.client.get(f"/app/requests/{req.pk}/compare")
        self.assertEqual(page.status_code,200)
        results = [compact(page.content.decode())]
        for kind in ("client_short","broker_detailed"):
            rep = issue_report(req,objects,"",self.user,uuid4(),report_type=kind)
            results.append(compact(" ".join(x.extract_text() for x in PdfReader(BytesIO(bytes(rep.pdf))).pages)))
        for i, text in enumerate(results):
            for token in ("72000", "80500", "мощност", "уточн", "блок", "снега", "50", "превыш"):
                with self.subTest(surface=i, token=token):
                    self.assertTrue(token in text, token)
