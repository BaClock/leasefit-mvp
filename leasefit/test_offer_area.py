from django.test import SimpleTestCase
from .offer_area import parse_area
from .metrapi import preview_item
from .description_reparse import analyze


class AreaMatrix(SimpleTestCase):
    def test_components_and_subjects(self):
        for other in ("Здание 2 000 м²","Площадь участка 3000 кв.м", "Первый этаж 500 м²",
                      "Полезная площадь 42 м2", "Торговый зал 35 м²", "Дополнительное помещение 12 м²"):
            for offered in ("Сдаётся офис 50 м²","Арендуемый блок 50 м²","Общая площадь 50 кв. м.",
                            "Помещение 50 м²", "Склад площадью 50 м2", "Сдаётся блок 50 м²"):
                for line in (f"{other}, {offered}",f"{offered}. {other}"):
                    with self.subTest(line=line):
                        self.assertEqual(parse_area(line)["offered"],"50.00")
    def test_available_units(self):
        for text,api,expected in (
            ("Здание 2 000 м², сдаётся офис 50 м²",2000,"50.00"),
            ("Здание 1200 м². 1100 м² складская зона и 100 м² офисы",1200,None),
            ("Здание 1800 м² из двух помещений по 900 м²",1800,None),
            ("Сдаётся помещение 75 м². Для тех, кто ищет аренду склада от 50 кв. метров",75,"75.00"),
            ("Общая площадь 300 м², 1 этаж 180 м², подвал 120 м². Аренда 1 месяц",300,"300.00"),
            ("Помещение 750 м², бытовое помещение 20 м²",750,"750.00"),
            ("Склад 830 м² сдаётся целиком",830,"830.00"),
            ("Склад 830 м², блоки от 50 м²",830,None),
            ("Помещение 100 м², торговый зал 70 м²",100,"100.00"),
            ("Площадь участка 3 000 м², помещение 200 м²",3000,"200.00"),
            ("Первый этаж 500 м², второй этаж 300 м², аренда второго",None,"300.00"),
            ("Первый этаж 500 м², второй 300 м², аренда второго",None,"300.00"),
            ("Помещение 100 м²",70,None),
            ("Помещения от 2000 м2 до 4600 м2",2000,"2000.00"),
            ("Помещения от 2000 м2 до 4600 м2",None,None),
            ("Склад 500 м², в том числе офис 50 м²",500,"500.00"),
            ("Склад 500 м². Возможна аренда частями.",500,None),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_area(text,api)["offered"],expected)
        item=preview_item(dict(area_total=300,price=1200,price_unit="за м²",price_period="в месяц",
                               description="Сдаются блоки 50, 100 и 150 м²"))
        self.assertIsNone(item["area"])
        rows=item["pricing"]["areas"]["options"]
        self.assertEqual([x["monthly"] for x in rows],["60000.00","120000.00","180000.00"])
        self.assertEqual(analyze(item)["pricing"],item["pricing"])
