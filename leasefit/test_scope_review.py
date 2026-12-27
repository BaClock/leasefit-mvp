"""Regressions through listing ingestion, requirement checks and recommendations."""
from decimal import Decimal as D
from django.test import TestCase
from . import test_context_review as fixtures
from .description_analysis import extract
from .models import Characteristic, Requirement
from .offer_price import resolve
from .listing_catalog import import_listings


class ScopeReview(TestCase):
    setUp=fixtures.ContextReview.setUp
    profile=fixtures.ContextReview.profile
    candidate=fixtures.ContextReview.candidate
    assessment=fixtures.ContextReview.assessment
    assess=fixtures.ContextReview.assess
    item=fixtures.ContextReview.item
    gate=fixtures.ContextReview.gate
    counter=200

    def test_lease_object(self):
        req=self.profile("office.internal")
        for text in ("Сдаю два рабочих места","Сдается кабинет в соаренду",
                     "Сдаётся офис. Цена за одно рабочее место","Сдаю кабинет только по понедельникам",
                     "Не сдаю весь кабинет, только рабочее место","Сдается в аренду анатомическая кушетка",
                     "Ищу соседа или соседку в офис","Я ищу соседа по офису","Сдам парикмахерское кресло",
                     "В аренду предлагаются три рабочих места","Подселю коллегу в кабинет"):
            with self.subTest(text=text):
                r=self.assess(req,"Мощность 50 кВт. "+text,commercial_types=["office"])
                self.gate(r,"excluded")
                self.assertTrue(r["p"].pricing["subject"]["quote"])
        for text in ("В стоимость аренды офиса входит оборудованное рабочее место",
                     "Офис на 20 рабочих мест. Теги: визажист, рабочее место для бровиста",
                     "Сдаётся кабинет с кушеткой. Ключевые слова: соаренда, почасовая аренда",
                     "Сдаю офис. Соседа не ищу","Сдаю кабинет на год. Ранее здесь сдавали рабочее место",
                     "В аренду офис. Подойдёт для салона, рабочее место для визажиста"):
            with self.subTest(text=text):
                self.gate(self.assess(req,"Мощность 50 кВт. "+text,commercial_types=["office"]),"recommended")

    def test_alternative_price_is_not_a_service(self):
        from .offer_price import mentions, clean
        text="Стоимость за 1/2 помещения. Возможно арендовать помещение полностью за 28 тр/мес"
        self.assertIsNone(resolve(dict(description=text,area=45,price=15000))["monthly"])
        self.assertEqual(list(mentions(clean(text)))[0]["value"],"28000.00")

    def test_duration(self):
        for text in ("Сдаётся кабинет по 2 часа","Аренда посуточно с бесплатной парковкой",
                     "Сдаю офис на час с парковкой","Сдаю на 3 дня с доступом 24/7",
                     "Кабинет на два часа с охраной","С парковкой сдаётся офис посуточно"):
            with self.subTest(text=text):
                self.assertTrue(resolve(dict(description=text,area=45,price=60000)).get("short_term"))
        for text in ("Офис на год. Ранее сдавался посуточно","Почасовая оплата парковки",
                     "Кабинет с почасовой парковкой","Офис. В прошлом сдавался на час",
                     "Аренда на год. Паркинг для гостей оплачивается за час"):
            with self.subTest(text=text):
                self.assertEqual(resolve(dict(description=text,area=45,price=60000))["monthly"],"60000.00")

    def test_rent_period_and_service(self):
        req=self.profile("pickup.standard")
        req.budget=D(60000)
        for text,monthly,regular in (
            ("Первые три месяца по 48 900 ₽, затем по 75 000 ₽",75000,75000),
            ("Первые 3 месяца по 48 900 ₽. Далее по 75 000 ₽ в месяц",75000,75000),
            ("48 900 ₽ на первый месяц, далее 75 000 ₽ в квартал",48900,25000),
            ("48 900 ₽ на первый месяц, затем по 300 000 ₽ в год",48900,25000)):
            with self.subTest(text=text):
                r=self.assess(req,"Мощность 50 кВт. "+text,48900)
                self.assertEqual(D(r["economics"]["known_monthly"]),monthly)
                self.assertEqual(D(r["p"].pricing["schedule"][-1]["value"]),regular)
                self.assertEqual(D(r["economics"]["first_rent"]),48900)
                self.gate(r,"excluded" if monthly>60000 else "recommended")
        for text in ("Интернет первый месяц бесплатно","Первый месяц бесплатно только при оплате за год",
                     "Арендные каникулы 1 месяц не даём","Парковка: первый месяц в подарок",
                     "Первый месяц бесплатно для пользователей интернета по тарифу провайдера",
                     "Не даем арендные каникулы 1 месяц"):
            with self.subTest(text=text):
                r=self.assess(req,"Мощность 50 кВт. "+text,48900)
                self.assertEqual(D(r["economics"]["first_rent"]),48900)
                if "только при" in text:
                    self.assertIn("оплат",r["economics"]["schedule_question"])
                else:
                    self.gate(r,"recommended")

    def test_finance(self):
        req=self.profile("pickup.standard")
        req.budget=D(60500)
        for text,amount,result in (
            ("Интернет за счёт арендатора 1 000 ₽ в месяц",60000,"recommended"),
            ("Коммунальные оплачивает арендатор, 1 000 ₽ в месяц",61000,"excluded"),
            ("Уборка снега обязательна для арендатора, 1 000 ₽ ежемесячно",61000,"excluded"),
            ("Уборка снега 700 ₽ за 1 час",60000,"provisional"),
            ("Уборка снега 700 ₽ за час",60000,"provisional"),
            ("Арендатор оплачивает уборку 12 000 ₽ в год",61000,"excluded"),
            ("Арендатор оплачивает уборку снега 12 000 ₽ в год",61000,"excluded"),
            ("Клининг по желанию арендатора, 1000 ₽ ежемесячно",60000,"recommended")):
            with self.subTest(text=text):
                self.counter+=1
                desc=("Мощность 45 кВт. Эксплуатация включена. "+text+
                      ("" if "Коммунальные" in text else ". Коммунальные включены."))
                item=self.item(str(self.counter),price=60000,commercial_types=["retail"],area_total=60,
                               description=desc,tax_form="НДС включён")
                p=import_listings(self.agency.pk,self.user,[item])[0]["premises"]
                self.assertEqual(p.rent,60000,p.pricing.get("reason"))
                r=self.assessment(req,p)
                self.assertEqual(D(r["economics"]["known_monthly"]),amount)
                self.gate(r,result)
                if "час" in text:
                    self.assertIn("час",str(r["economics"]["missing_questions"]))

    def test_power(self):
        req=self.profile("pickup.standard")
        req.requirements.update(minimum=40)
        for text in ("Мощность соседнего арендатора 50 кВт","50 кВт после подписания договора",
                     "50 кВт на два кабинета","50 кВт при условии замены кабеля","В планах 50 кВт",
                     "На три кабинета выделено 50 кВт","После подписания договора выделим 50 кВт",
                     "Ранее было 50 кВт","У соседнего арендатора мощность 50 кВт"):
            with self.subTest(text=text):
                r=self.assess(req,text)
                self.assertEqual(r["rating"]["group"],"clarify")
                self.assertIsNone(r["score"])
        self.gate(self.assess(req,"Мощность блока 50 кВт"),"recommended")
        self.gate(self.assess(req,"Сейчас 15 кВт, возможно увеличение до 50 кВт"),"excluded")

    def test_passage(self):
        req=self.profile("pickup.standard")
        Requirement.objects.create(request=req,characteristic=Characteristic.objects.get(code="visitor_entry"),
            name="Вход",operator="eq",structured_value="open",priority="required")
        for text in ("Посетители не допускаются","Проход только по пропускам","Посетителям вход запрещён",
                     "Клиентам проход запрещён","Проход для посетителей строго по пропускам"):
            for first in ("","Вход без пропусков. "):
                with self.subTest(text=text,first=first):
                    self.gate(self.assess(req,"Мощность 45 кВт. "+first+text),"clarify" if first else "excluded")
        self.gate(self.assess(req,"Мощность 45 кВт. Вход без пропусков. Проход сотрудников по пропускам"),"recommended")

    def test_block(self):
        req=self.profile("pickup.standard",35,55)
        for text,base in (
                ("Склад сдаётся целиком. Общая площадь 830 м², офисный блок 50 м²",996000),
                ("Общая площадь 830 м². Только целиком. Блок 50 м² внутри",996000),
                ("Здание 830 м². Блок 50 м² уже сдан",None),
                ("Склад 830 м². По согласованию выделим блок 50 м²",None),
                ("Общая площадь 830 м². Сдаём от 35 м²",None),
                ("Сдаётся блок 50 м² в здании площадью 830 м²",60000),
                ("Склад 830 м². Блок 50 м² выделим при необходимости",None),
                ("Сдан блок 50 м². Сдаём отдельный блок 45 м² в здании 830 м²",54000)):
            with self.subTest(text=text):
                r=self.assess(req,"Мощность 50 кВт. "+text,1200,area_total=830,price_unit="за м²")
                if base:
                    self.assertEqual(D(r["economics"]["base"]),base)
                    self.gate(r,"excluded" if base>100000 else "recommended")
                else:
                    self.assertIsNone(r["economics"]["base"])
                    self.assertIsNone(r["score"])
                    self.assertFalse(r["rating"]["prospect"])

    def test_groups(self):
        names={"water_supply","sewerage","heating"}
        for text in ("Помещение оборудовано водоснабжением, канализацией и отоплением",
                     "В помещении проведены вода, канализация и отопление"):
            with self.subTest(text=text):
                self.assertTrue(all(extract(text)["facts"].get(k,{}).get("boolean") for k in names))
        for text in ("Вода, канализация и отопление в соседнем блоке",
                     "Водоснабжение, канализация и отопление будут подключены через месяц",
                     "Вода, канализация и отопление у соседнего арендатора",
                     "Вода, канализация и отопление после подписания договора"):
            with self.subTest(text=text):
                self.assertFalse(names & extract(text)["facts"].keys())
        for text in ("Разгрузка со двора запрещена. Разгрузка через служебный вход",
                     "Разгрузка через служебный вход, но разгрузка со двора запрещена"):
            with self.subTest(text=text):
                f=extract(text)["facts"]
                self.assertTrue(f["loading_access"].get("boolean"))
                self.assertEqual(f["unloading_methods"]["structured_value"],["service"])
