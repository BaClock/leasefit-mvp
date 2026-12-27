from decimal import Decimal
from django.test import TestCase
from . import test_business_fit as fixtures
from .description_analysis import extract
from .models import Requirement, Characteristic, DuplicatePair
from .offer_price import resolve

STAIRS = "Первый месяц (переезд, адаптация): 30 000 руб. Второй месяц: 40 000 руб. Начиная с третьего месяца: 48 000 руб. — фиксированная долгосрочная ставка."


class ContextReview(TestCase):
    setUp = fixtures.BusinessFitTests.setUp
    profile = fixtures.BusinessFitTests.profile
    candidate = fixtures.BusinessFitTests.candidate
    assessment = fixtures.BusinessFitTests.assessment
    item = fixtures.BusinessFitTests.item
    counter = 100

    def assess(self, req, text, price=60000, **kwargs):
        self.counter += 1
        p=self.candidate(str(self.counter),price=price,description=text,**kwargs)
        return self.assessment(req,p)

    def gate(self, card, group):
        self.assertEqual(card["rating"]["group"],group)
        if group in ("excluded","clarify"):
            self.assertIsNone(card["score"])
            self.assertFalse(card["rating"].get("prospect"))

    def test_subject(self):
        req=self.profile("office.internal")
        for text in ("Сдаётся место в офисе", "Сдаю одно рабочее место в офисе", "Рабочее место для мастера маникюра",
                     "Сдаю в субаренду рабочее место", "Совместная аренда офиса","Сдаётся торговое место",
                     "Кабинет с графиком работы по полмесяца","Аренда по сменам","Сдается место в студии для бровиста"):
            with self.subTest(text=text):
                self.gate(self.assess(req,text+". Мощность 45 кВт.",commercial_types=["office"]),"excluded")
        self.gate(self.assess(req,"Сдается часть офиса. Мощность 45 кВт.",commercial_types=["office"]),"clarify")
        self.gate(self.assess(req,"Офис на 20 рабочих мест. Мощность 45 кВт.",commercial_types=["office"]),"recommended")

    def test_ignore_non_offer_mentions(self):
        for text in ("Это не просто рабочее место, а современный офис", "Вывеска на фасадной части помещения"):
            self.assertFalse(resolve(dict(description=text,price=60000,area=80)).get("subject"))
        for text in ("Оплата за 3 месяца — 16 500 ₽", "Минимальный срок аренды 1 месяц. Арендная плата 60000 рублей"):
            self.assertFalse(resolve(dict(description=text,price=60000,area=80)).get("schedule"))

    def test_term(self):
        for desc in ("Подземная парковка с посуточной и почасовой оплатой","Платная почасовая парковка",
                     "Паркинг в здании (почасовая и длительная аренда)","Клининг с почасовой оплатой",
                     "Не сдаём по часам","Почасовая аренда не предусмотрена"):
            with self.subTest(desc=desc):
                v=resolve(dict(area=50,price=60000,description="Сдаётся офис. "+desc))
                self.assertFalse(v.get("short_term"))
                self.assertEqual(v["monthly"],"60000.00")
        for text in ("Аренда только на 2 часа","Сдаю только на 3 дня","Сдаём на двое суток"):
            with self.subTest(text=text):
                self.assertTrue(resolve(dict(area=50,price=300,description=text)).get("short_term"))
        for text in ("Почасовая аренда 300 ₽/час. Долгосрочная аренда 60 000 ₽ в месяц.",
                     "Аренда 60 000 ₽ в месяц или 300 ₽ за час."):
            with self.subTest(text=text):
                v=resolve(dict(area=50,price=300,description=text))
                self.assertEqual(v["monthly"],"60000.00")

    def test_stages(self):
        req=self.profile("pickup.standard")
        for text in (STAIRS,"1-й месяц 30000 ₽. 2-й месяц 40000 ₽. С 3-го месяца 48000 ₽."):
            with self.subTest(text=text):
                req.budget=Decimal(40000)
                r=self.assess(req,"Мощность 45 кВт. "+text,30000)
                self.gate(r,"excluded")
                self.assertEqual(Decimal(r["economics"]["gap"]),8000)
                self.assertEqual(Decimal(r["economics"]["first_rent"]),30000)
                req.budget=Decimal(50000)
                self.gate(self.assessment(req,r["p"]),"recommended")
        for text in ("Со второго месяца 75 000 ₽","С третьего месяца 75 000 ₽ — долгосрочная ставка"):
            with self.subTest(text=text):
                r=self.assess(req,"Мощность 45 кВт. "+text,48900)
                self.gate(r,"excluded")
        r=self.assess(req,"Мощность 45 кВт. Первый месяц 48 900 ₽, потом 75 000 ₽ в квартал",48900)
        self.assertEqual(Decimal(r["economics"]["base"]),48900)
        self.assertEqual(r["p"].pricing["schedule"][1]["value"],"25000.00")

    def test_free(self):
        req=self.profile("pickup.standard")
        for text,expected in (("Первый месяц бесплатно",0),("Первый месяц аренды без оплаты",0),
            ("Арендные каникулы 1 месяц не предоставляются",60000),
            ("Арендные каникулы 1 месяц по согласованию",60000),("Возможны арендные каникулы 1 месяц",60000)):
            with self.subTest(text=text):
                e=self.assess(req,"Мощность 45 кВт. "+text)["economics"]
                self.assertEqual(Decimal(e["first_rent"]),expected)
                self.assertEqual(Decimal(e["commission"]),30000)  # 50% in the source fixture
                self.assertEqual(Decimal(e["entry_total"]),expected+30000)
                self.assertEqual(Decimal(e["known_monthly"]),60000)

    def test_power_context(self):
        req=self.profile("pickup.standard")
        req.requirements.update(minimum=40)
        for phrase in ("после согласования","будут выделены после заключения договора","запрошено",
                       "после модернизации","на два павильона","на 2 склада"):
            with self.subTest(phrase=phrase):
                r=self.assess(req,"50 кВт "+phrase)
                self.assertEqual(r["rating"]["group"],"clarify")
                self.assertIsNone(r["score"])
        self.gate(self.assess(req,"На каждый склад выделено по 50 кВт"),"recommended")

    def test_payer_and_period(self):
        req=self.profile("pickup.standard")
        req.budget=Decimal(60500)
        for text,amount,status in (
            ("Арендодатель отдельно оплачивает уборку снега 1 000 ₽/мес.",60000,"recommended"),
            ("Уборку снега 1000 ₽ в месяц оплачивает арендодатель",60000,"recommended"),
            ("Арендатор обязан оплачивать уборку снега 1 000 ₽/мес.",61000,"excluded"),
            ("Раз в год арендатор оплачивает уборку снега 12 000 ₽",61000,"excluded"),
            ("Арендатор оплачивает уборку снега 700 ₽ за час",60000,"provisional"),
            ("Индивидуально согласуемый клининг 1 000 ₽/мес.",60000,"recommended")):
            with self.subTest(text=text):
                r=self.assess(req,"Мощность 45 кВт. КУ и эксплуатация включены. "+text)
                self.assertEqual(Decimal(r["economics"]["known_monthly"]),amount)
                self.gate(r,status)
                if "Раз в год" in text:self.assertIn("12 000",str(r["economics"]["payment_calendar"]))
                if status=="provisional":self.assertIn("час",str(r["economics"]["missing_questions"]))

    def test_access_context(self):
        req=self.profile("pickup.standard")
        Requirement.objects.create(request=req, characteristic=Characteristic.objects.get(code="visitor_entry"),
            name="Вход", operator="eq", structured_value="open", priority="required")
        for text in ("Вход строго по пропускам","Вход для посетителей запрещён","Вход по предъявлению пропуска"):
            with self.subTest(text=text):
                self.gate(self.assess(req,"Мощность 45 кВт. "+text),"excluded")
        self.gate(self.assess(req,"Мощность 45 кВт. Вход без пропусков. Вход строго по пропускам"),"clarify")
        self.gate(self.assess(req,"Мощность 45 кВт. Вход без пропусков. Въезд машин по пропускам. Вход сотрудников по пропускам."),"recommended")

    def test_size(self):
        req=self.profile("pickup.standard",35,100)
        for text in ("Возможна аренда от 35 м², общая площадь 830 м²",
                     "Сдаётся часть помещения от 35 м². Всего 830 м²",
                     "Минимальный блок 35 м², общая площадь склада 830 м², деление обсуждается"):
            with self.subTest(text=text):
                r=self.assess(req,"Мощность 45 кВт. "+text,1200,area_total=830,price_unit="за м²")
                self.gate(r,"clarify")
                self.assertIsNone(r["economics"]["base"])
        r=self.assess(req,"Мощность 45 кВт. Сдаётся блок 50 м² в здании площадью 830 м²",1200,area_total=830,price_unit="за м²")
        self.assertEqual(Decimal(r["economics"]["base"]),60000)

    def test_facility_context(self):
        for text in ("В помещении проведена вода и канализация","В помещение заведены вода и канализация",
                     "Вода и канализация в помещении","Проведены водоснабжение, канализация и отопление", "Водоснабжение, канализация и отопление"):
            with self.subTest(text=text):
                f=extract(text)["facts"]
                self.assertTrue(f["water_supply"]["boolean"] and f["sewerage"]["boolean"])
                if "отопление" in text:self.assertTrue(f["heating"]["boolean"])
        for text,value in (("Погрузка и разгрузка со двора",True),("Есть зона разгрузки со двора",True),
                           ("Разгрузка со двора запрещена",False)):
            with self.subTest(text=text):
                self.assertEqual(extract(text)["facts"]["loading_access"]["boolean"],value)
        for text in ("В здании проведена вода и канализация","Можно провести воду и канализацию",
                     "В здании проведены водоснабжение, канализация и отопление",
                     "Планируются водоснабжение, канализация и отопление"):
            self.assertFalse({"water_supply","sewerage","heating"} & extract(text)["facts"].keys())

    def test_new_wording(self):
        req=self.profile("office.internal")
        for text in ("Аренда переговорной только на три дня", "Предлагается кабинет на несколько часов"):
            self.assertTrue(resolve(dict(description=text,price=15000,area=24)).get("short_term"))
        for text in ("Почасовая парковка рядом. Офис на двадцать рабочих мест",
                     "Кабинет. Посуточная оплата стоянки", "Возможна аренда офиса. Не сдаем по часам"):
            self.gate(self.assess(req,"Мощность 50 кВт. "+text,commercial_types=["office"]),"recommended")
        for text in ("Запрошено 50 кВт","После модернизации будет 50 кВт","Для трех павильонов 50 кВт"):
            self.assertNotIn("power_kw",extract(text)["facts"])
        for text in ("Уборка снега — 12 000 ₽ в год, оплачивает арендатор",
                     "Арендатор платит 12 000 ₽ в год за уборку снега"):
            with self.subTest(text=text):
                r=self.assess(req,"Мощность 50 кВт. КУ и эксплуатация включены. "+text,commercial_types=["office"])
                self.assertEqual(Decimal(r["economics"]["known_monthly"]),61000)

    def test_invoice_issuer_and_conversion_are_not_actors(self):
        from .charge_terms import extract_terms
        for recipient in ("по счетам арендодателя","по квитанциям собственника","по тарифам арендодателя"):
            text="Водоснабжение оплачивается дополнительно "+recipient
            row=next(r for r in extract_terms(dict(description=text)) if r["key"]=="water")
            self.assertTrue(row["mandatory"])
            self.assertIsNone(row["value"])
            self.assertNotEqual(row["kind"],"included")
        for verb in ("переоборудовать в","оборудовать","организовать"):
            text="Сдаётся салон целиком. При необходимости можно "+verb+" рабочее место для мастера."
            self.assertFalse(resolve(dict(description=text,price=60000,area=60)).get("subject"))

    def test_city_only(self):
        from .duplicates import scan
        kw=dict(price=6000,area_total=24,floor=3,locality="Новосибирск",
                description="Сдаётся место в офисе! Охрана, видеонаблюдение, в выходные дни здание закрыто. Есть парковка для гостей.")
        a=self.candidate("8483",address="Новосибирск",group_id="one",**kw)
        b=self.candidate("8484",address="Тестовая ул, 5/2",group_id="two",**kw)
        scan(self.agency)
        pair=DuplicatePair.objects.get(first=a,second=b)
        self.assertEqual(pair.status,"pending")
        self.assertIn("Адрес",pair.evidence["missing"])
        self.assertIsNone(a.merged_into_id)
