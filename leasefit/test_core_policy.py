from decimal import Decimal
from django.test import SimpleTestCase
from .description_analysis import extract
from .services import economics
from .test_charge_terms import object_for


class CorePolicy(SimpleTestCase):
    def test_charges(self):
        for phrase, cost in (
            ("Интернет отдельно 1 000 ₽", 0),
            ("Интернет оплачивается отдельно", 0),
            ("Обязательная доплата за интернет 1 000 ₽", 0),
            ("Уборка снега оплачивается арендатором, 1 000 ₽/мес.", 1000),
            ("Арендатор отдельно оплачивает уборку снега 1 000 ₽ в месяц", 1000),
            ("Уборка снега включена в эксплуатацию", 0),
            ("Уборку снега оплачивает собственник", 0),
            ("Уборка снега в зимний период за счет арендодателя", 0),
            ("Уборка территории за счет арендодателя", 0),
            ("На территории производится уборка снега", 0),
            ("Уборка снега оплачивается отдельно", None),
            ("Уборка территории по желанию арендатора 900 ₽", 0),
            ("Охрана здания согласуется индивидуально 900 ₽", 0),
            ("Арендатор оплачивает вывоз мусора отдельно 900 ₽", 900),
            ("Залог 180 000 ₽", 0), ("Комиссия 60 000 ₽", 0),
        ):
            with self.subTest(phrase=phrase):
                e = economics(object_for("КУ и эксплуатация включены. " + phrase))
                self.assertEqual(Decimal(e["known_monthly"]), 60000 + (cost or 0))
                self.assertEqual(e["complete"], cost is not None)
        for phrase in ("Эксплуатация отдельно 1 000 ₽", "Эксплуатация 1 000 ₽ включает уборку снега 300 ₽"):
            with self.subTest(phrase=phrase):
                self.assertEqual(Decimal(economics(object_for("КУ включены. " + phrase))["known_monthly"]), 61000)

    def test_linked_price(self):
        from .offer_price import resolve
        for rate, state in ((1200, "exact"), (1500, "conflict")):
            item = resolve(dict(area=50, description=f"Аренда 60 000 ₽ или {rate} ₽/м² при площади 50 м²"))
            self.assertEqual(item["state"], state)
        self.assertEqual(object_for("Коммунальные, интернет итд всё включено").utilities, 0)

    def test_reserved_phrases(self):
        for phrase, expected in (
            ("В зимний период уборка снега оплачивается отдельно 2 300 ₽ в месяц", None),
            ("Уборка территории по запросу 700 рублей", 60000),
            ("Дополнительно оплачивается интернет 4 200 рублей", 60000),
            ("Арендатор оплачивает уборку территории 18 000 рублей в год", 61500),
            ("Уборку снега оплачивает собственник 1 800 ₽", 60000),
            ("Уборка снега отдельно 700 ₽. Уборка снега отдельно 700 ₽", 60700),
        ):
            with self.subTest(phrase=phrase):
                e = economics(object_for("КУ и эксплуатация включены. " + phrase))
                self.assertEqual(Decimal(e["full_monthly"]) if e["complete"] else None,expected)
        for phrase in ("Для семи офисов доступно 95 кВт", "Мощность 78 кВт на 12 блоков",
                       "На этаже выделено 54 кВт", "На три помещения 77 кВт"):
            with self.subTest(phrase=phrase):
                self.assertNotIn("power_kw",extract(phrase)["facts"])

    def test_scope(self):
        for phrase, expected in (
            ("Общая мощность двух помещений 50 кВт", None),
            ("50 кВт на пять помещений", None),
            ("На пять помещений выделено 100 кВт", None),
            ("Общая мощность здания 200 кВт", None),
            ("В соседнем помещении 50 кВт", None),
            ("На каждый блок приходится 50 кВт", 50),
            ("Мощность электросети 18 кВт — хватит для оборудования", 18),
            ("На помещение выделено 50 кВт", 50),
            ("Общая мощность 100 кВт, на данный блок выделено 15 кВт", 15),
            ("Сейчас 15 кВт, возможно увеличение до 50 кВт", 15),
            ("Электрическая мощность 50 кВт отсутствует", None),
            ("Возможно подключение до 50 кВт", None),
        ):
            with self.subTest(phrase=phrase):
                value = extract(phrase)["facts"].get("power_kw", {}).get("value")
                self.assertEqual(Decimal(value) if value else None, expected)
