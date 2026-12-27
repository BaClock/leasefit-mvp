from django.test import SimpleTestCase
from .description_analysis import extract
from .test_fact_scope import FEATURES


class Ownership(SimpleTestCase):
    def test_scoped_contexts(self):
        for code,feature in FEATURES.items():
            for phrase in ("В торговом центре есть ","В БЦ есть ","В производственном комплексе есть ",
                           "После реконструкции будет ","В соседнем блоке есть ", "На этаже есть ", "На пять помещений есть "):
                with self.subTest(feature=feature,phrase=phrase):
                    self.assertNotIn(code,extract(phrase+feature)["facts"])

    def test_list_conditions(self):
        for phrase,keys in (
            ("Вода и канализация отсутствуют",["water_supply","sewerage"]),
            ("Нет воды и канализации",["water_supply","sewerage"]),
            ("Водоснабжение, канализация и вентиляция отсутствуют",["water_supply","sewerage","ventilation"]),
            ("Ни воды, ни канализации нет",["water_supply","sewerage"]),
            ("Нет отдельного входа и возможности разгрузки",["separate_entrance","loading_access"]),
        ):
            with self.subTest(phrase=phrase):
                f=extract(phrase)["facts"]
                self.assertEqual([f[k]["boolean"] for k in keys],[False]*len(keys))
        f=extract("Вода имеется, канализации нет")["facts"]
        self.assertTrue(f["water_supply"]["boolean"])
        self.assertFalse(f["sewerage"]["boolean"])

    def test_scope_and_possibility(self):
        for phrase,present,possible in (
            ("40 кВт на весь торговый центр",None,None),
            ("На весь БЦ выделено 200 кВт",None,None),
            ("На помещение выделено 40 кВт","40.00",None),
            ("На здание выделено 150 кВт, помещение имеет 20 кВт","20.00",None),
            ("Мощность этажа 100 кВт, сдаваемого блока 15 кВт","15.00",None),
            ("Сейчас 15 кВт, после согласования будет 50 кВт","15.00","50.00"),
            ("Мощность 20 кВт, возможно увеличить ещё на 10 кВт","20.00","30.00"),
            ("Мощность 15 кВт с увеличением до 50 кВт","15.00","50.00"),
        ):
            with self.subTest(phrase=phrase):
                result=extract(phrase)
                self.assertEqual(result["facts"].get("power_kw",{}).get("value"),present,result)
                self.assertEqual([r.get("value") for r in result["notes"] if r["kind"]=="potential_power_kw"],[possible] if possible else [])
        self.assertNotIn("water_supply",extract("Возможно проведение воды")["facts"])
        self.assertNotIn("separate_exhaust",extract("Собственник готов установить вытяжку")["facts"])
        self.assertFalse(extract("Вентиляции нет, возможен монтаж")["facts"]["ventilation"]["boolean"])
