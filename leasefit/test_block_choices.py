from decimal import Decimal
from django.test import SimpleTestCase
from .models import Premises,ClientRequest
from .block_selection import choose_block
from .offer_area import parse_area
from .metrapi import preview_item
from .services import economics


class Blocks(SimpleTestCase):
    def test_scoped_divisions(self):
        for suffix in ("м2","кв.м.","м²","кв. м", "квадратных метров"):
            for phrase,api,expected in (
                ("Склад 830 _ сдаётся только целиком",830,"830.00"),
                ("Склад 830 _, сдаётся от 20 _",830,None),
                ("Помещение 300 _, минимальная площадь от 50 _",300,None),
                ("Здание 2 000 _, сдаётся помещение 60 _",2000,"60.00"),
                ("Клиентская зона 38 _, сдаётся помещение 65 _",38,"65.00"),
                ("Территория 3200 _, сдаётся склад 700 _",3200,"700.00"),
                ("Аренда от 50 до 200 _, цена зависит от площади",200,None),
                ("Сдаются блоки 20, 40 и 80 _",140,None),
            ):
                with self.subTest(phrase=phrase,suffix=suffix):
                    self.assertEqual(parse_area(phrase.replace("_",suffix),api)["offered"],expected)

    def test_regular_area_rate_uses_the_same_block(self):
        data=preview_item(dict(price=180,price_unit="за м²",price_period="в месяц",area_total=600,
                              description="Склад 600 м². Возможна аренда кратно 100 м²"))
        p=Premises(area=Decimal(600),rate=Decimal(180),operating=Decimal(12000),
                   pricing=data["pricing"],commercial_source_type="listing")
        p.pricing["charges"]=[dict(key="operating",basis="m2",kind="exact",condition="",mandatory=True,
                                   period="month",currency="RUB",value="20",quote="20 ₽ за м² в месяц")]
        req=ClientRequest(business_format="other.individual",business_answers={
            "selection":{"area_min":100,"area_max":400},"preferences":{"target":"300"}})
        local,_=choose_block(req,p,[],[])
        self.assertEqual(local.area,300)
        self.assertEqual(local.operating,6000)
        self.assertEqual(p.operating,12000)
        p.operating=Decimal(5000)
        self.assertEqual(choose_block(req,p,[],[])[0].operating,5000)

    def test_block_is_local(self):
        for desc,area,low,high,expected in (
            ("Склад 5 184 м². Возможна аренда кратно 288 м²",5184,300,600,576),
            ("Сдаются блоки 20, 40 и 80 м²",140,30,140,40),
            ("Сдаются блоки 20, 40 и 80 м²",140,30,50,40),
            ("Сдаются блоки 20, 40 и 80 м²",140,60,90,80),
        ):
            with self.subTest(desc=desc,low=low):
                data=preview_item(dict(price=180,price_unit="за м²",price_period="в месяц",area_total=area,description=desc))
                p=Premises(area=Decimal(data["area"]) if data.get("area") else None, rate=Decimal(data["rate"]),
                           pricing=data["pricing"],commercial_source_type="listing")
                req=ClientRequest(business_format="other.individual",business_answers={"selection":{"area_min":low,"area_max":high}})
                original=p.area
                local,_=choose_block(req,p,[],[])
                self.assertEqual(local.area,expected)
                self.assertEqual(Decimal(economics(local)["base"]),expected*180)
                self.assertEqual(p.area,original)
                p.commercial_status="confirmed"
                self.assertIs(choose_block(req,p,[],[])[0],p)
