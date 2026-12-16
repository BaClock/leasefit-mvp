from decimal import Decimal
from django.test import SimpleTestCase
from .offer_price import resolve
from .metrapi import preview_item
from .description_reparse import analyze
from .rental_payments import monthly_rent
from .models import Premises


class RentalUnits(SimpleTestCase):
    def test_thousands_abbreviation_in_rent_only(self):
        for text in ("Аренда 42к в месяц","Аренда от собственника 42К (цена за месяц всё включено)","Ставка 42k / мес."):
            with self.subTest(text=text):
                self.assertEqual(resolve({"description":text})["monthly"],"42000.00")
        for text in ("Аренда офиса на улице Новая 12 к.4", "Предлагаю в аренду здание 7к.2", "Аренда по адресу дом 24 к 3"):
            self.assertEqual(resolve({"description":text,"price":"65000"})["monthly"],"65000.00")
        for text in ("Мощность 42кВт","Аренда 42 кв.м","Аренда 42 кВт в месяц","Аренда 42 к Вт в месяц"):
            self.assertIsNone(resolve({"description":text})["monthly"])

    def test_separate_rent_and_included_service(self):
        for text in ("отопление включено в стоимость, 450 р/кв.м", "цена -450рза м2"):
            data = dict(area="40", price="450", description=text)
            self.assertIsNone(resolve(data)["monthly"])
            data["description"] += " в месяц"
            self.assertEqual(resolve(data)["monthly"], "18000.00")
        self.assertIsNone(resolve(dict(area="40", description="Отопление 450рза м2 в месяц"))["monthly"])

    def test_normalization_matrix(self):
        # 14 unit forms x 6 distinct period conventions. 60 m², no API.
        n=0
        for unit in ("₽/м²", "руб. за м2", "руб/кв.м", "рублей с квадратного метра",
                     "рублей за квадрат","р. за метр","руб./кв. м.", "руб. / м²",
                     "₽ за 1 м2","руб/м^2", "руб. за кв.м.", "РУБ/М2", "₽/m2", "рублей на м²"):
            for term,monthly in (("в месяц","90000.00"),("/мес.","90000.00"),("в год","7500.00"),
                                ("ежегодно","7500.00"),("в квартал","30000.00"),("ежеквартально","30000.00")):
                with self.subTest(unit=unit,term=term):
                    text=f"Ставка аренды 1\u202f500 {unit} {term}"
                    result=resolve(dict(area="60",description=text))
                    self.assertEqual(result["monthly"],monthly,result)
                    n+=1
        self.assertEqual(n,84)

    def test_whole_and_rate_context(self):
        for text,expected in [
            ("Аренда 120 000 рублей в месяц","120000.00"),
            ("Стоимость аренды 120 тыс. руб. в месяц","120000.00"),
            ("Аренда 1,2 млн рублей в год","100000.00"),
            ("90 000 рублей за всё помещение","90000.00"),
            ("Арендная плата 270000 руб./квартал","90000.00"),
            ("Аренда 90000 в месяц","90000.00"),
            ("СТАВКА 18&nbsp;000 <b>руб./м²</b> в год","90000.00"),
            ("Аренда 1.500,50руб./м2\nв месяц","90030.00"),
            ("Арендная плата 1 500,5 ₽/м² в месяц","90030.00"),
            ("Стоимость аренды 0 ₽ в месяц","0.00"),
            ("Стоимость аренды от 1500 руб/м2 в месяц",None),
            ("Арендная ставка 1000–1500 ₽/м² в месяц",None),
            ("Аренда до 90 000 руб./мес.",None),
            ("Цена аренды около 120 000 руб. в месяц",None),
            ("Залог 120 000 рублей",None),
            ("Коммунальные 100 рублей с квадратного метра в месяц",None),
            ("Аренда 2000 ₽ за сутки",None),
            ("Аренда 2000 ₽/час",None),
            ("Аренда 2000 ₽ в неделю",None),
            ("Аренда 250 USD в месяц",None),
            ("Ставка аренды 1500",None),
            ("Продажа 300 000 ₽",None),
            ("В месяц 10 кВт, 100 м²",None),
        ]:
            with self.subTest(text=text):
                self.assertEqual(resolve(dict(description=text,area=60))["monthly"],expected)

    def test_structured_evidence_and_reanalysis(self):
        for area,price,period,desc,expected in (
            (63,126000,"","Ставка аренды: 2000 р./м?. УСН.","126000.00"),
            (2000,450,"","Арендная ставка 450 руб/м2 в месяц","900000.00"),
            (1470,2500,"в месяц","Ставка аренды: 2500 руб. / м²","3675000.00"),
            (424,600,"","Арендная плата - 600 руб./кв.м. в месяц","254400.00"),
            (5200,9600,"","Базовая ставка склада: 9 600 руб./кв. м. в год","4160000.00"),
            (52,104000,"","Условия аренды:2000 руб/м2 или 104 000 рублей в месяцКоммунальные отдельно.","104000.00"),
            (60,90000,"в месяц","Аренда 1500 за м², общая стоимость 90 000 руб.","90000.00"),
        ):
            with self.subTest(desc=desc):
                item=preview_item(dict(area_total=area,price=price,price_period=period,description=desc))
                self.assertEqual(item["pricing"]["monthly"],expected,item['pricing'])
                self.assertEqual(analyze(item)["pricing"],item["pricing"])
                self.assertEqual(item["description"],desc)
        self.assertEqual(resolve(dict(price=450,area=2000,price_unit="за помещение",description="450 ₽/м² в месяц"))["state"],"conflict")
        self.assertEqual(resolve(dict(price=450,area=2000,price_unit="за м²",price_period="в год",description="450 ₽/м² в месяц"))["state"],"conflict")
        data=resolve(dict(price=10000,price_unit="за м²",price_period="в год",area="155.75"))
        p=Premises(rate=Decimal(data["rate"]),pricing=data,area=Decimal("155.75"))
        self.assertEqual(monthly_rent(p),Decimal("129791.67"))
        p.area=Decimal(1200)
        self.assertEqual(monthly_rent(p),Decimal("1000000.00"))
