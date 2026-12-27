"""Paired semantic controls, exercised through import and business assessment."""
from decimal import Decimal as D
from django.test import TestCase
from . import test_source_review as fixture
from .models import Requirement, Characteristic
from .description_analysis import extract
from .offer_price import resolve
from .charge_terms import extract_terms
from .claim_context import prohibited_uses


class InterpretationTests(TestCase):
    setUp = fixture.SourceReview.setUp
    profile = fixture.SourceReview.profile
    candidate = fixture.SourceReview.candidate
    assessment = fixture.SourceReview.assessment
    assess = fixture.SourceReview.assess
    rent = fixture.SourceReview.rent
    item = fixture.SourceReview.item
    gate = fixture.SourceReview.gate
    counter = 900

    def test_tax_alphabets(self):
        req = self.profile("office.internal", 10, 70)
        req.budget = D(75000)
        for tax in ("HДС", "HДC", "НДС", "hдc"):
            with self.subTest(tax=tax):
                r = self.rent(req, "Арендная ставка 1500 руб/м2, кроме того "+tax+" 5%",
                              price=73500, area_total=49, commercial_types=["office"])
                self.gate(r, "clarify")
                self.assertIn("2175", "".join(str(r["rating"]["reasons"]).split()))

    def test_metre_quotes(self):
        for area, rate, price in ((32,780,23040),(29.9,780,22130),(58,780,44660),(37.6,860,31960),
                                  (33,760,24450),(35,770,26250),(30.8,760,22800)):
            for basis in ("за 1м2. - ", "за 1 кв. м. — ", "за квадратный метр: "):
                with self.subTest(area=area,basis=basis):
                    r = resolve(dict(area=area, price=price, description=f"Ставка аренды {basis}{rate},0 руб."))
                    self.assertEqual(r["state"], "conflict")
                    self.assertIn(str(int(D(str(area))*rate)),r["reason"])
        for term, rate in (("в месяц","780.0"), ("в год","9360,00")):
            v = resolve(dict(area=32, price=24960, description=f"Ставка аренды за 1м². — {rate} руб. {term}"))
            self.assertEqual(v["monthly"],"24960.00")
        self.assertIsNone(resolve(dict(area=32,description="Ставка аренды за 1 м². — 780,0 руб."))["monthly"])

    def test_alternative_budget(self):
        req=self.profile("office.internal",10,65)
        for area,total,limit,gap in ((32,23040,24000,960),(29.9,22130,23000,322)):
            with self.subTest(area=area):
                req.budget=D(limit)
                card=self.rent(req,"Ставка аренды за 1м2. - 780,0 руб.",price=total,
                               area_total=area,commercial_types=["office"],price_period="")
                self.gate(card,"clarify")
                self.assertIn(str(gap),str(card["rating"]["reasons"]))

    def test_inclusion_and_tariffs(self):
        for text in ("Цена 1 кв. м помещения включает в себя: — арендную плату за 1 кв. м., — стоимость коммунальных платежей, приходящихся на 1 кв. м арендованной площади, — эксплуатационные расходы",
                     "В ставку аренды включены коммунальные и эксплуатационные расходы"):
            with self.subTest(text=text):
                rows = extract_terms(dict(description=text))
                self.assertTrue(any(r["key"] in ("utilities","bundle") and r["kind"]=="included" for r in rows))
        for area,base in ((38,32000),(40.7,40700)):
            r=self.assess(self.profile("office.internal",10,80),"Дополнительно оплачиваются коммунальные платежи в размере 200р/м2",base,area_total=area)
            # Use the real projection here, without the fixture's explicit zero.
            p=r["p"]
            p.utilities=None
            from .service_charges import charges
            self.assertIn("200",str(charges(p)[1]))
            self.assertIn("период",str(charges(p)[1]))

    def test_cost_ownership(self):
        req=self.profile("pickup.standard")
        req.budget=60500
        for text,amount,group in (
            ("Арендатор не возмещает собственнику расходы на охрану 2 000 ₽ в месяц",60000,"recommended"),
            ("Арендатор возмещает собственнику расходы на охрану 2 000 ₽ в месяц",62000,"excluded"),
            ("Арендатор не компенсирует охрану здания 2 000 ₽ в месяц",60000,"recommended"),
            ("Уборка снега 1000 ₽ за каждые 2 часа работы",60000,"provisional"),
            ("Уборка снега 1 000 ₽ за смену",60000,"provisional"),
            ("Парковка — 5 000 руб./мес.",60000,"provisional"),
            ("Арендатор обязан оплачивать парковку 5 000 руб./мес.",65000,"excluded"),
            ("Парковка рядом с офисом. Общее водоснабжение/водоотведение, интернет-линия",60000,"recommended"),
            ("Отдельно оплачивается уборка помещения (2500р/мес)",62500,"excluded"),
            ("Индивидуально согласованный клининг 2500р/мес",60000,"recommended")):
            with self.subTest(text=text):
                r=self.rent(req,text)
                self.assertEqual(D(r["economics"]["known_monthly"]),amount)
                self.gate(r,group)
                if "Парковка —" in text:
                    self.assertIn("5000",str(r["economics"]["missing_questions"]))

    def test_beneficiary_is_not_payer(self):
        for text in ("Парковка для арендаторов и клиентов на 40-50 автомобилей",
                     "Парковка для сотрудников предприятий - арендаторов",
                     "Парковка на 60 машино-мест для арендаторов и посетителей",
                     "Парковка, интернет, видеонаблюдение",
                     "Парковка для арендаторов. Общее водоснабжение/водоотведение, интернет-линия"):
            with self.subTest(text=text):
                services=extract_terms(dict(description=text+". В ставку аренды включены все эксплуатационные и коммунальные расходы"))
                self.assertFalse({"water","parking"}.intersection(s["key"] for s in services))
                self.assertTrue(any(s["key"]=="bundle" and s["kind"]=="included" for s in services))

    def test_tax_in_total(self):
        req=self.profile("office.internal", 10,45)
        req.budget=18000
        text="Парковка расположена рядом с офисом\n650p/кв.м + 5% HДC\nОтдельно оплачивается уборка помещения (2500р/мес)\nОтдельно оплачивается интернет"
        r=self.rent(req,text,price=16380,area_total=24,tax_form="",commercial_types=["office"])
        self.assertEqual(D(r["economics"]["known_monthly"]),18880)
        self.assertNotIn("Парковка", str(r["economics"]["missing_questions"]))
        self.gate(r,"excluded")

    def test_area_subject(self):
        req=self.profile("pickup.standard",35,55)
        for t,v in (("Склад сдаётся исключительно целиком. Общая площадь 830 м², внутри офисный блок 50 м²",996000),
                    ("Склад 830 м², сдаётся одним помещением, включает офисный блок 50 м²",996000),
                    ("Склад 830 м² сдается единым лотом, в составе блок 50 м²",996000),
                    ("Здание 830 м². Блок 50 м² доступен с 2030 года",None),
                    ("Сдаётся блок 50 м² в здании 830 м². Без деления самого блока",60000),
                    ("В здании 830 м² сдаём блок 50 м² целиком",60000)):
            with self.subTest(t=t):
                r=self.assess(req,"Мощность 45 кВт. "+t,1200,area_total=830,price_unit="за м²")
                self.assertEqual(r["economics"]["base"],None if not v else f"{v}.00")
                self.gate(r,"clarify" if not v else "excluded" if v>100000 else "recommended")

    def test_power_boundaries(self):
        req=self.profile("pickup.standard")
        req.requirements.update(minimum=40)
        for t in ("В этом помещении нет 50 кВт","Мощность 50 кВт в офисе по соседству",
                  "На помещение выделено менее 50 кВт","50 кВт к этому помещению не относятся",
                  "50 кВт в резерве собственника, к помещению не подключены",
                  "Мощность не более 50 кВт","Не подключены 50 кВт","Мощность до 50 кВт","Мощность не выше 50 кВт"):
            for api in (None,50):
                with self.subTest(t=t,api=api):
                    r=self.assess(req,t,power_kw=api)
                    self.assertEqual(r["rating"]["group"],"clarify")
                    self.assertIsNone(r["score"])
        for t in ("Мощность менее 40 кВт","Мощность до 25 кВт","Выделено не более 30 кВт"):
            with self.subTest(t=t):
                self.gate(self.assess(req,t),"excluded")
        self.gate(self.assess(req,"Выделено 50 кВт. Воды нет."),"recommended")

    def test_ban_target(self):
        for t,want in (("Под офис сдаём, под общепит не сдаём",["food"]),
                       ("Под офис не сдаём, под общепит сдаём",["office"]),
                       ("Не сдаю офис по частям. Только целиком",[]),
                       ("Не сдаётся офис в субаренду",[]),
                       ("Сдача в аренду под офис исключена",["office"])):
            with self.subTest(t=t):
                self.assertEqual([r["format"] for r in prohibited_uses(t)],want)

    def test_time_and_subject(self):
        req=self.profile("office.internal")
        for t in ("Сдаю рабочий стол в офисе на месяц","Сдам половину офиса с совместным использованием",
                  "Кабинет сдаётся по вторникам и четвергам","Сдам офис только на полдня","Аренда только на 2 недели","Срок аренды 2 недели"):
            with self.subTest(t=t):
                self.gate(self.assess(req,t+". Мощность 45 кВт.",commercial_types=["office"]),"excluded")
        for t in ("Аренда на месяц 12 150 ₽, на день 450 ₽","Аренда на день 450 ₽, на месяц 12 150 ₽"):
            with self.subTest(t=t):
                self.assertEqual(resolve(dict(price=450,area=27,description=t))["monthly"],"12150.00")
        self.assertEqual(resolve(dict(price=16000,area=45,description="16 000 ₽ за 15 дней. Полный месяц — 30 000 ₽."))["monthly"],"30000.00")
        self.assertEqual(resolve(dict(price=15000,area=45,description="Аренда 15 000 руб. за 14 дней. Весь месяц – 28 000 руб."))["monthly"],"28000.00")
        for t in ("Первый месяц бесплатно пользование парковкой","Первый месяц бесплатно только для интернета",
                  "Первый месяц бесплатно при заключении договора на три года"):
            with self.subTest(t=t):
                r=self.rent(req,t,commercial_types=["office"])
                self.assertEqual(D(r["economics"]["first_rent"]),60000)
                if "договора" in t:
                    self.assertTrue(r["economics"]["schedule_question"])

    def test_access_and_facilities(self):
        req=self.profile("pickup.standard")
        Requirement.objects.create(request=req,characteristic=Characteristic.objects.get(code="visitor_entry"),
            name="Вход",operator="eq",structured_value="open",priority="required")
        for t,g in (("Вход свободный. Принимать клиентов нельзя","clarify"),
                    ("Вход без пропусков. Посетителей внутрь не пускают","clarify"),
                    ("Клиенты проходят исключительно по пропускам","excluded"),
                    ("Посетители проходят без пропуска","recommended")):
            with self.subTest(t=t):
                self.gate(self.assess(req,"Мощность 45 кВт. "+t),g)
        for t,drain in (("Вода есть в помещении. Канализации нет",False),("Есть вода в помещении. Канализации нет",False),("Вода и канализация в помещении есть",True)):
            with self.subTest(t=t):
                facts=extract(t)["facts"]
                self.assertTrue(facts["water_supply"]["boolean"])
                self.assertEqual(facts["sewerage"]["boolean"],drain)
