from decimal import Decimal
from django.test import SimpleTestCase
from .services import economics
from .test_charge_terms import object_for
from .models import ClientRequest
from .charge_terms import extract_terms


class ServiceContext(SimpleTestCase):
    def test_paid_or_inclusive(self):
        for label in ("Коммунальные платежи","Эксплуатация","OPEX","Обслуживание здания",
                      "Клининг","Охрана","Вывоз мусора","Парковка","Отопление","Электроэнергия"):
            for phrase,amount in (
                ("в том числе {} 1500 рублей",0),("в т.ч. {} 800 ₽",0),
                ("включая {} 900 ₽",0),("{} входит в указанную цену",0),
                ("{} входит в ежемесячную ставку",0),("{} оплачивается собственником",0),
                ("{} 150 руб. кв.м. в месяц",7500),("{} 1800 ₽/м² в год",7500)):
                with self.subTest(label=label,phrase=phrase):
                    # A standalone parking tariff is not an obligation. Retain
                    # both unit conversions for explicitly payable parking.
                    subject="Арендатор оплачивает парковку" if label=="Парковка" and amount else label
                    p=object_for("Аренда 60 000 рублей в месяц, "+phrase.format(subject))
                    e=economics(p)
                    self.assertEqual(Decimal(e["known_monthly"]),60000+amount,p.pricing)
                    self.assertTrue(any(x["amount"] is not None and Decimal(x["amount"])==amount
                                        and x["key"] not in ("other_monthly","vat_mode") for x in e["expenses"]),e)

    def test_uncommitted_parking_rate(self):
        for price in ("150 руб. кв.м. в месяц","1800 ₽/м² в год"):
            e=economics(object_for("Аренда 60 000 рублей в месяц, парковка "+price))
            self.assertEqual(Decimal(e["known_monthly"]),60000)
            self.assertIn("обязательность",str(e["missing_questions"]))

    def test_season(self):
        p=object_for("Коммунальные и эксплуатация 6 500 рублей в месяц, в отопительный сезон 8 500 рублей.")
        e=economics(p,ClientRequest(budget=Decimal(67000)),context=None)
        self.assertEqual((e["minimum_monthly"],e["maximum_monthly"]),("66500.00","68500.00"))
        self.assertTrue(e["budget_risk"])
        self.assertIsNone(e["full_monthly"])

    def test_bill(self):
        p=object_for("Аренда 60 000 рублей в месяц, в том числе коммунальные услуги 5 000 рублей и эксплуатация 1 500 рублей.")
        self.assertEqual(economics(p)["full_monthly"],"60000.00")
        self.assertEqual([x.get("included_amount") for x in p.pricing["charges"]],["5000.00","1500.00"])
        for text in ("Всё включено", "Без дополнительных платежей", "Все дополнительные расходы включены"):
            with self.subTest(text=text):
                self.assertEqual(economics(object_for(text))["full_monthly"],"60000.00")
        for text in ("Коммунальные включены, кроме электричества","Арендатор дополнительно оплачивает только электричество"):
            self.assertIn("Электричество",str(economics(object_for(text))["missing"]))
        for text in ("Есть парковка", "Здание охраняется", "Охрана видеонаблюдение 24/7", "#коммунальные включены"):
            self.assertFalse(extract_terms(dict(description=text)))
