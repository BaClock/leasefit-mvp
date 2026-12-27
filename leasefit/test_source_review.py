"""Source reconciliation at import, scoring and comparison boundaries."""
from decimal import Decimal as D
from django.test import TestCase
from . import test_context_review as fixtures
from .models import Characteristic, Requirement
from .listing_catalog import import_listings
from .description_analysis import extract
from .offer_price import resolve
from .tax_terms import evidence
from .duplicates import compare_pair, features


class SourceReview(TestCase):
    setUp=fixtures.ContextReview.setUp
    profile=fixtures.ContextReview.profile
    candidate=fixtures.ContextReview.candidate
    assessment=fixtures.ContextReview.assessment
    assess=fixtures.ContextReview.assess
    item=fixtures.ContextReview.item
    gate=fixtures.ContextReview.gate
    counter=500

    def rent(self,req,text,**data):
        self.counter+=1
        item=self.item(str(self.counter),**dict(dict(price=60000,commercial_types=["retail"],area_total=60,
            tax_form="НДС включён",description="Мощность 45 кВт. Коммунальные и эксплуатация включены. "+text),**data))
        p=import_listings(self.agency.pk,self.user,[item])[0]["premises"]
        return self.assessment(req,p)

    def test_tax_disagreement(self):
        req=self.profile("pickup.standard")
        req.budget=D(38000)
        for clause in ("кроме того НДС 5%","плюс НДС 5%","сверх ставки начисляется НДС 5%"):
            with self.subTest(clause=clause):
                r=self.rent(req,"Арендная ставка 890 руб/м2, "+clause,price=37380,area_total=42)
                self.gate(r,"clarify")
                self.assertIn("39249","".join(str(r["rating"]["reasons"]).split()))
                self.assertIn("1249","".join(str(r["rating"]["reasons"]).split()))
        self.assertEqual(next(evidence("НДС нет","description"))["mode"],"exempt")

    def test_fractional_month(self):
        for text in ("Стоимость указана за 15 дней, за весь месяц будет 30.000",
                     "Аренда за полмесяца. За полный месяц 30 000 руб.",
                     "Цена за две недели, на месяц 30 000 ₽"):
            with self.subTest(text=text):
                v=resolve(dict(price=16000,area=45,description=text))
                self.assertEqual(v["monthly"],"30000.00")
                self.assertIsNone(resolve(dict(price=16000,area=45,description=text,price_period="в месяц"))["monthly"])
        self.assertIsNone(resolve(dict(price=16000,area=45,description="Ставка за 15 дней"))["monthly"])
        self.assertEqual(resolve(dict(price=60000,area=45,description="Оплата аренды за 15 дней до начала месяца"))["monthly"],"60000.00")
        req=self.profile("pickup.standard")
        req.budget=20000
        r=self.rent(req,"Стоимость указана за 15 дней, за весь месяц будет 30.000",price=16000,price_period="")
        self.gate(r,"excluded")
        self.assertEqual(D(r["economics"]["base"]),30000)

    def test_money_period(self):
        req=self.profile("pickup.standard")
        for rub in ("руб.","рублей","₽"):
            v=resolve(dict(price=48900,area=45,description="С третьего месяца 75 000 "+rub+" в квартал"))
            self.assertEqual(v["schedule"][-1]["value"],"25000.00")
        for t in ("Первый месяц бесплатно предоставляется парковка","Первый месяц бесплатно доступен интернет"):
            with self.subTest(t=t):
                self.assertEqual(D(self.rent(req,t)["economics"]["first_rent"]),60000)

    def test_payer_and_compensation(self):
        req=self.profile("pickup.standard")
        req.budget=D(60500)
        for t,delta in (("Арендатор возмещает арендодателю расходы на охрану в размере 2 000 ₽ ежемесячно",2000),
                ("Охрана здания не включена в аренду, арендатор платит за неё 2 000 ₽ в месяц",2000),
                ("Арендатор компенсирует расходы на охрану 2 000 ₽ ежемесячно",2000),
                ("Арендатор не обязан оплачивать уборку снега 1 000 ₽ в месяц",0),
                ("Обязательный платёж арендатора за уборку снега 1 000 ₽ в месяц",1000),
                ("Индивидуально согласованный клининг 1 000 ₽ в месяц",0),
                ("Охрану оплачивает собственник",0),("Охрана по желанию арендатора",0),
                ("Интернет за счёт арендатора 1000 ₽ в месяц",0)):
            with self.subTest(t=t):
                r=self.rent(req,t)
                self.assertEqual(r["p"].rent,60000)
                self.assertEqual(D(r["economics"]["known_monthly"]),60000+delta)
                self.gate(r,"excluded" if delta else "recommended")
        r=self.rent(req,"Договор охраны заключает арендодатель, цена около 2 тыс. руб. Не включено: связь, клининг, охрана здания.")
        self.assertEqual(D(r["economics"]["known_monthly"]),60000)
        self.assertIn("возмещ",str(r["economics"]["missing_questions"]).lower())
        self.gate(r,"provisional")

    def test_subject_and_usage(self):
        req=self.profile("office.internal")
        for t in ("Приглашаю к совместному съему кабинета","Сдаю места в аренду мастерам маникюра",
                  "Ищем партнёра для совместного съёма офиса","В аренду предлагаются места для мастеров"):
            with self.subTest(t=t):
                self.gate(self.assess(req,"Мощность 45 кВт. "+t,commercial_types=["office"]),"excluded")
        salon=self.profile("services.hair")
        for t in ("Для косметических салонов, парикмахерских и т.п. не сдаем","Не сдаём под парикмахерскую"):
            with self.subTest(t=t):
                r=self.assess(salon,"Мощность 45 кВт. "+t)
                self.gate(r,"excluded")
                self.assertIn("собственник",str(r["rows"]).lower())
                self.gate(self.assess(req,"Мощность 45 кВт. "+t,commercial_types=["office"]),"recommended")

    def test_activity_boundaries(self):
        from .claim_context import prohibited_uses
        for t in ("Подойдет под:\nпекарня и кофейня\nФрукты не рассматриваем!",
                  "Склад и офисы. Отказ от части офисов запрещен.",
                  "Под косметологию, офис и прочее, что не запрещено законом.",
                  "Предлагается помещение под магазин/офис\nПод медцентр не сдается!"):
            with self.subTest(t=t):
                self.assertEqual(prohibited_uses(t),[])
        self.assertEqual([x["format"] for x in prohibited_uses("Под офис\nПод общепит не сдаём")],["food"])

    def test_power_conflict(self):
        req=self.profile("pickup.standard")
        req.requirements.update(minimum=40)
        for t in ("Через месяц подключим 50 кВт","50 кВт на два этажа","50 кВт в другом помещении",
                  "50 кВт, подключение в следующем году","Мощность соседнего арендатора 50 кВт",
                  "50 кВт после подписания договора","50 кВт на два кабинета","На двух этажах суммарно 50 кВт"):
            for power in (None,50):
                with self.subTest(t=t,power=power):
                    r=self.assess(req,t,power_kw=power)
                    self.assertEqual(r["rating"]["group"],"clarify")
                    self.assertIsNone(r["score"])
                    if power:
                        self.assertFalse(r["rating"]["prospect"])
        self.gate(self.assess(req,"Мощность блока 50 кВт",power_kw=50),"recommended")
        self.gate(self.assess(req,"Сейчас 15 кВт, возможно увеличение до 50 кВт",power_kw=15),"excluded")

    def test_area_and_availability(self):
        req=self.profile("pickup.standard",35,55)
        for t,amount in (("Склад сдаётся только полностью. Общая площадь 830 м², внутри офисный блок 50 м²",996000),
                     ("Склад 830 м² без деления. В составе блок 50 м²",996000),
                     ("Предлагается весь склад 830 м², включая офисный блок 50 м²",996000),
                     ("Здание 830 м². Блок 50 м² освободится через год",None),
                     ("Сдаётся блок 50 м² в здании 830 м²",60000)):
            with self.subTest(t=t):
                r=self.assess(req,"Мощность 45 кВт. "+t,1200,area_total=830,price_unit="за м²")
                self.assertEqual(r["economics"]["base"],None if not amount else f"{amount}.00")
                self.gate(r,"clarify" if not amount else "excluded" if amount>100000 else "recommended")
        for area,actual in ((17,"17,6"),(52,"52,5")):
            with self.subTest(area=area):
                r=self.assess(self.profile("pickup.standard",10,area),"Мощность 45 кВт. "+actual+" кв.м в миниофисном помещении",area_total=area)
                self.gate(r,"clarify")

    def test_restrictions(self):
        req=self.profile("pickup.standard")
        Requirement.objects.create(request=req,characteristic=Characteristic.objects.get(code="visitor_entry"),
            name="Вход",operator="eq",structured_value="open",priority="required")
        for t in ("Клиентов не пускают","Приём клиентов не допускается","Приём посетителей запрещён",
                  "Клиенты допускаются только по разовым пропускам","Посетителей не пропускают"):
            for first in ("","Вход свободный. "):
                with self.subTest(t=t,first=first):
                    self.gate(self.assess(req,"Мощность 45 кВт. "+first+t),"clarify" if first else "excluded")
        f=extract("Разгрузка со двора невозможна. Есть разгрузка с улицы")["facts"]
        self.assertTrue(f["loading_access"]["boolean"])
        self.assertEqual(f["unloading_methods"]["structured_value"],["street"])

    def test_mixed_script(self):
        a=self.candidate("710",description="Код объекта: 1089855. Комната в коммерческом здании с отдельным входом для сотрудников.",price=13000)
        b=self.candidate("720",description="Кoд oбъeктa: 1089855. Кoмнaтa в кoммepчecкoм здaнии c oтдeльным вxoдoм для coтpyдникoв.",price=14000)
        info=compare_pair(a,b,features(a),features(b))
        self.assertIn("1089855",str(info))
        self.assertIn("Аренда",str(info))
