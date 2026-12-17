from django.test import SimpleTestCase
from .offer_price import resolve


class RentNotation(SimpleTestCase):
    def test_rate_order(self):
        for phrase in (
            "ставка 1500 руб. м²", "аренда 1500 руб. кв.м.", "ставка 1500 руб.кв.м.",
            "ставка склада 1 500 руб. 1 м2", "стоимость за 1 кв.м. — 1500 рублей",
            "цена за один квадратный метр составляет 1500", "1 квадратный метр стоит 1500 рублей",
            "ставка на квадратный метр 1500 рублей", "стоимость одного метра 1500",
            "аренда 1500 за метр", "1500 руб. м?", "базовая ставка 1500 руб. м�",
            "аренда 1500 руб.м^2", "за м²: 1500₽", "ставка 1500 за 1 кв.м.",
            "ставка 1500 руб. кв. м. плюс OPEX 120 руб. кв. м.",
        ):
            for prefix,suffix,expected in (("", " в месяц","90000.00"),("в год ","","7500.00"),
                                           (""," ежеквартально","30000.00"),("","",""),
                                           ("ежемесячно ","","90000.00")):
                with self.subTest(phrase=phrase,prefix=prefix,suffix=suffix):
                    # An appended period after an OPEX amount belongs to OPEX.
                    term = phrase.replace(" плюс",suffix+" плюс") if " плюс" in phrase else phrase+suffix
                    data=resolve(dict(price=1500,area=60,description=prefix+term))
                    self.assertEqual(data["monthly"],expected or None,data)

    def test_price_provenance(self):
        for text in ("цена за 1 кв.м от 1200 руб.", "ставка за метр от 1000 до 1500 рублей",
                     "аренда от 1200 руб. за 1 кв.м."):
            with self.subTest(text=text):
                self.assertIsNone(resolve(dict(area=300,price=1200,price_period="в месяц",description=text))["monthly"])
        data=resolve(dict(description="Стоимость аренды в месяц за 1 кв.м. - 180 руб., без учета НДС.",price=180,area=5184))
        self.assertEqual(data["monthly"],"933120.00",data)
        self.assertEqual(resolve(dict(description="Склад",price=500,area=450))["state"],"review")
        self.assertEqual(resolve(dict(description="Аренда 500 рублей в месяц за весь объект",price=500,area=450))["monthly"],"500.00")
        self.assertEqual(resolve(dict(description="1400 руб./мес. за кв. м.",price=1400,area=10))["monthly"],"14000.00")
