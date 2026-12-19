"""Cases fixed before implementation, originally tmp/fit-1217/holdout.json."""
from decimal import Decimal
from django.test import SimpleTestCase
from .offer_price import resolve
from .offer_area import parse_area
from .metrapi import preview_item
from .description_analysis import extract
from .test_charge_terms import object_for
from .services import economics


CASES = {
    "rent": [
        [
            "За каждый квадратный метр в месяц — 1 350 ₽",
            40,
            54000
        ],
        [
            "В год за 1 кв. м. просят 12 600 рублей",
            30,
            31500
        ],
        [
            "Цена продажи 6 млн. Арендная плата 72 тыс. в месяц",
            65,
            72000
        ]
    ],
    "area": [
        [
            "В здании 900 м² в аренду предлагается офис 54 м²",
            54
        ],
        [
            "Сдаётся только целиком 340 м², минимальный срок 11 месяцев",
            340
        ]
    ],
    "vat": [
        [
            "В арендную плату уже входит НДС 7%",
            "included"
        ],
        [
            "На УСН. Режим работы без выходных",
            "unknown"
        ],
        [
            "За охрану сумма с НДС. Аренда договорная",
            "unknown"
        ]
    ],
    "charges": [
        [
            "Аренда 60 000 ₽. За вывоз мусора отдельно 900 ₽/мес.",
            60900
        ],
        [
            "Электричество по прибору учёта",
            60000
        ],
        [
            "Парковка по желанию за 6 000 ₽",
            60000
        ]
    ],
    "power": [
        [
            "Для соседнего цеха выделено 90 кВт. Для офиса доступно 12 кВт.",
            12
        ],
        [
            "Вопрос о выделении 55 кВт решается",
            None
        ]
    ]
}


class SelectionHoldout(SimpleTestCase):
    def test_adjacent_rate_and_monthly_total(self):
        for symbol in ("?", "₽", ""):
            phrase = f"Аренда 1 050 {symbol} за м? в месяц — 73 710 {symbol} в месяц"
            result = resolve(dict(area="70.2", price="1050", description=phrase))
            self.assertEqual(result["monthly"], "73710.00", result)

    def test_question_does_not_imply_currency(self):
        from .offer_price import quote_text
        self.assertNotIn("₽", quote_text("Зал 100 ? за м² в месяц отдельно эксплуатация"))

    def test_followup(self):
        for phrase,amount in (
            ("За квадратный метр в квартал запрашивают 4 200 руб.",84000),
            ("Ежегодно на один квадратный метр просят 16800 ₽",84000),
            ("Сдаём целиком — 76 м²",76),
        ):
            with self.subTest(phrase=phrase):
                result=parse_area(phrase)["offered"] if "целиком" in phrase else resolve(dict(area=60,description=phrase))["monthly"]
                self.assertEqual(Decimal(result),amount)
        self.assertEqual(preview_item(dict(description="В стоимость аренды входит НДС"))["vat_mode"],"included")
        self.assertNotEqual(preview_item(dict(description="В аренду не входит НДС"))["vat_mode"],"included")
        self.assertNotIn("power_kw",extract("В соседнем складе 65 кВт")["facts"])
        self.assertNotIn("power_kw",extract("Мощность 35 кВт на согласовании")["facts"])

    def test_reserved_phrases(self):
        for topic,rows in CASES.items():
            for phrase,*params,expected in rows:
                with self.subTest(topic=topic,phrase=phrase):
                    if topic=="rent":
                        actual=resolve(dict(description=phrase,area=params[0]))["monthly"]
                    elif topic=="area":
                        actual=parse_area(phrase)["offered"]
                    elif topic=="vat":
                        actual=preview_item(dict(description=phrase))["vat_mode"]
                    elif topic=="charges":
                        actual=economics(object_for(phrase))["known_monthly"]
                    else:
                        actual=extract(phrase)["facts"].get("power_kw",{}).get("value")
                    if topic!="vat" and actual is not None:
                        actual=Decimal(actual)
                    self.assertEqual(actual,expected)
