from decimal import Decimal
from django.test import TestCase, SimpleTestCase
from . import test_business_fit as fixtures
from .description_analysis import extract
from .offer_price import resolve
from .models import Requirement, Characteristic


SCHEDULE = "Арендная плата\n1-3 мес.: 48 900 ?/месяц\n3-6 мес.: 55 420 ?/месяц\nС 7-ого мес.: 65 200 ?/месяц"


class SourceChecks(SimpleTestCase):
    def test_rate(self):
        for text in ("450 ? за 1 м? в месяц", "Цена 450 ₽ за 1 м² в месяц"):
            with self.subTest(text=text):
                self.assertEqual(resolve(dict(price=450, area=27, description=text))["monthly"], "12150.00")
        for size in (10, 27, 41):
            self.assertEqual(resolve(dict(price=450, area=size, description="Цена 450 ? за 1 м?"))["state"], "review")
        self.assertEqual(resolve(dict(price=450, area=27))["state"], "review")
        from .metrapi import preview_item
        item=preview_item(dict(price=450,area_total=10,description="Сдаётся кабинет/офис 15 м? Площадь: 10 м? Цена 450 ? за 1 м?"))
        self.assertIsNone(item.get("rent"))
        self.assertEqual(item["pricing"]["areas"]["scope"],"division_unknown")

    def test_duration(self):
        for text in ("Офис сдаётся по часам", "Кабинеты по суткам", "Почасовая аренда", "Аренда по дням", "Аренда на час"):
            with self.subTest(text=text):
                self.assertTrue(resolve(dict(price=300,area=10,description=text)).get("short_term"))
        self.assertFalse(resolve(dict(price=60000,area=10,description="Разгрузка по часам")).get("short_term"))

    def test_facilities(self):
        for lead in ("", "Есть ", "Обустроена "):
            with self.subTest(lead=lead):
                f=extract(lead+"разгрузка со двора")["facts"]
                self.assertEqual(f["unloading_methods"]["structured_value"], ["yard"])
                self.assertTrue(f["loading_access"]["boolean"])
        for text in ("Есть вода и канализация", "Помещение оборудовано водоснабжением и канализацией",
                     "В помещении есть канализация и вода"):
            with self.subTest(text=text):
                f=extract(text)["facts"]
                self.assertTrue(all(f[k]["boolean"] for k in ("water_supply","sewerage")))
        for text in ("Здание оборудовано водоснабжением и канализацией", "Можно оборудовать водоснабжением и канализацией",
                     "В здании есть разгрузка со двора", "Планируется разгрузка со двора"):
            self.assertFalse({"water_supply","sewerage","loading_access"} & extract(text)["facts"].keys())


class Review27(TestCase):
    setUp=fixtures.BusinessFitTests.setUp
    profile=fixtures.BusinessFitTests.profile
    candidate=fixtures.BusinessFitTests.candidate
    assessment=fixtures.BusinessFitTests.assessment
    item=fixtures.BusinessFitTests.item

    def test_long_term(self):
        req=self.profile("pickup.standard", 10, 60)
        req.budget=Decimal(10000)
        for i, (text,price) in enumerate([("450 ? за 1 м? в месяц",450), ("Офис сдаётся по часам",300)]):
            with self.subTest(text=text):
                p=self.candidate(str(i+1),area_total=27,price=price,description=text+". Мощность 45 кВт.")
                r=self.assessment(req,p)
                self.assertEqual(r["rating"]["group"],"excluded")
                self.assertIsNone(r["score"])

    def test_schedule(self):
        req=self.profile("pickup.standard")
        req.budget=Decimal(60000)
        p=self.candidate(price=48900,description="Мощность 45 кВт. "+SCHEDULE)
        r=self.assessment(req,p)
        self.assertEqual(r["rating"]["group"],"excluded")
        self.assertEqual(Decimal(r["economics"]["known_monthly"]),65200)
        self.assertEqual(Decimal(r["economics"]["rental_payment"]),48900)
        req.budget=Decimal(80000)
        r=self.assessment(req,p)
        self.assertEqual(r["rating"]["group"],"clarify")
        self.assertIsNone(r["score"])
        self.assertEqual(len(p.pricing["schedule"]),3)
        p=self.candidate("2",price=48900,description="Мощность 45 кВт. "+SCHEDULE.replace("3-6","4-6"))
        self.assertEqual(self.assessment(req,p)["rating"]["group"],"recommended")
        p.commercial_status="confirmed"
        p.rent=Decimal(56000)
        self.assertEqual(Decimal(self.assessment(req,p)["economics"]["base"]),56000)

    def test_power(self):
        req=self.profile("pickup.standard")
        req.requirements.update(minimum=40)
        for i,text in enumerate(("Подана заявка на 50 кВт","50 кВт в перспективе",
                                 "Мощность на весь складской комплекс 50 кВт","Суммарная мощность трёх секций 50 кВт",
                                 "Мощность блока 50 кВт","На каждый блок выделено по 50 кВт",
                                 "Сейчас 15 кВт, возможно увеличение до 50 кВт")):
            with self.subTest(text=text):
                r=self.assessment(req,self.candidate(str(i+1),description=text))
                self.assertEqual(r["rating"]["group"],"clarify" if i<4 else "recommended" if i<6 else "excluded")
                if i<4:self.assertIsNone(r["score"])

    def test_charges(self):
        req=self.profile("pickup.standard")
        req.budget=Decimal(60500)
        for i,text in enumerate(("Арендатор оплачивает уборку снега 1 000 ₽ ежемесячно",
                "Интернет отдельно 1 000 ₽","Арендатор не оплачивает уборку снега 1 000 ₽ в месяц",
                "Уборка снега 1 000 ₽ за каждый выезд","Разовый вывоз снега 2 000 ₽",
                "По желанию арендатора уборка снега 1 500 ₽","Уборку снега арендатор не оплачивает 1 000 ₽ в месяц")):
            with self.subTest(text=text):
                p=self.candidate(str(i+1),price=60000,description="Мощность 45 кВт. КУ и эксплуатация включены. "+text)
                r=self.assessment(req,p)
                e=r["economics"]
                self.assertEqual(Decimal(e["known_monthly"]),61000 if not i else 60000)
                self.assertEqual(r["rating"]["group"],"excluded" if not i else "provisional" if i==3 else "recommended")
                if i==3:self.assertIn("выезд",str(e["missing_questions"]))
                if i==4:self.assertIn("2000",str(e["once"]))
                if i in [1,2,5,6]:
                    p.pricing={}
                    self.assertEqual(r["score"],self.assessment(req,p)["score"])

    def test_passes(self):
        req=self.profile("pickup.standard")
        Requirement.objects.create(request=req, characteristic=Characteristic.objects.get(code="visitor_entry"),
            name="Вход",operator="eq",structured_value="open",priority="required")
        for i,text in enumerate(("Вход по пропускам","Вход только по пропускам","Вход для клиентов только по пропускам",
                "Доступ исключительно при наличии пропуска","Вход без пропусков","Вход с улицы без пропусков",
                "Доступ посетителей без пропусков. Вход для клиентов только по пропускам")):
            with self.subTest(text=text):
                r=self.assessment(req,self.candidate(str(i+1),description="Мощность 45 кВт. "+text))
                self.assertEqual(r["rating"]["group"],"excluded" if i<4 else "recommended" if i<6 else "clarify")
                if i!=4 and i!=5:
                    self.assertFalse(r["rating"]["prospect"])
                    self.assertIsNone(r["score"])

    def test_holiday_discount_and_alternative_term(self):
        req=self.profile("pickup.standard")
        p=self.candidate(price=58000,description="Мощность 45 кВт. Арендные каникулы — 1 месяц.")
        e=self.assessment(req,p)["economics"]
        self.assertEqual(Decimal(e["base"]),58000)
        self.assertEqual(Decimal(e["rental_payment"]),0)
        self.assertEqual(Decimal(e["known_monthly"]),58000)
        p=self.candidate("2",price=58000,description="Мощность 45 кВт. Скидка 50% на первые 2 месяца.")
        self.assertEqual(self.assessment(req,p)["rating"]["group"],"clarify")
        p=self.candidate("3",price=58000,description="Мощность 45 кВт. Возможна помесячная и почасовая аренда.")
        self.assertFalse(p.pricing.get("short_term"))
        p=self.candidate("4",price=58000,description="Мощность 45 кВт. Первые 2 месяца 58 000 ₽, далее 75 000 ₽.")
        self.assertEqual(Decimal(self.assessment(req,p)["economics"]["known_monthly"]),75000)

    def test_rate_increase(self):
        for mark in ("₽","?"):
            req=self.profile("pickup.standard")
            req.budget=Decimal(60000)
            text=f"Мощность 45 кВт. Ставка 900 {mark}/м2 на первые 6 месяцев, далее - 1200 {mark}/м2."
            p=self.candidate(str(req.pk),price=54000,area_total=60,description=text)
            card=self.assessment(req,p)
            self.assertEqual(Decimal(card["economics"]["known_monthly"]),72000)
            self.assertEqual(card["rating"]["group"],"excluded")

    def test_real_schedule_reports(self):
        from io import BytesIO
        from uuid import uuid4
        from pypdf import PdfReader
        from django.template.loader import render_to_string
        from .models import RequestPremises
        from .services import evaluate,issue_report
        req=self.profile("pickup.standard")
        req.budget=Decimal(60000)
        req.save()
        p=self.candidate(price=48900,description="Мощность 45 кВт. Тариф управляющей компании для собственника — 165,47 ?/м? в месяц. "+SCHEDULE)
        r=self.assessment(req,p)
        self.assertEqual(r["rating"]["group"],"excluded")
        RequestPremises.objects.create(request=req,premises=p)
        evaluate(p,self.user,req)
        outputs=[render_to_string("recommendation_card.html",{"card":r,"req":req}),
                 self.client.get(f"/app/requests/{req.pk}/compare").content.decode()]
        for kind in ("client_short","broker_detailed"):
            report=issue_report(req,[p],"",self.user,uuid4(),report_type=kind)
            outputs.append(" ".join(page.extract_text() for page in PdfReader(BytesIO(bytes(report.pdf))).pages))
        for i,output in enumerate(outputs):
            for token in ["48900","55420","65200"]:
                with self.subTest(surface=i,token=token):
                    self.assertIn(token,"".join(output.split()).replace("&nbsp;",""))



    def test_merged_schedules(self):
        from types import SimpleNamespace
        from .rent_schedule import combine_schedules
        def publication(price):
            return SimpleNamespace(snapshot={"pricing":resolve(dict(price=48900,area=60,
                description=SCHEDULE.replace("3-6","4-6").replace("65 200",price)))})
        p=publication("65 200")
        self.assertEqual(combine_schedules({},[p])["schedule"][-1]["value"],"65200.00")
        combined=combine_schedules({},[p,publication("87 000")])
        self.assertIn("разные ставки",combined["schedule_question"])
        self.assertFalse(combined["schedule"])
