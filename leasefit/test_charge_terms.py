from decimal import Decimal
from types import SimpleNamespace
from django.test import SimpleTestCase
from .charge_terms import cost, extract_terms, commission
from .metrapi import preview_item
from .models import Premises
from .rental_payments import effective_deposit
from .service_charges import bundle_evidence
from .services import economics


def object_for(text):
    item=preview_item(dict(price=60000,area_total=50,price_period="в месяц",description=text))
    pub=SimpleNamespace(pk=1,version=1,source="fixture",source_id="sample",snapshot=item)
    p=Premises(commercial_source_type="listing",area=Decimal(50),rent=Decimal(60000),
               vat_mode="included",other_monthly=0,pricing=item["pricing"],bundle_sources=bundle_evidence([pub]))
    for key in ("utilities","operating","commission","deposit","deposit_months"):
        if item.get(key) is not None:
            setattr(p,key,Decimal(item[key]))
    return p


class PaymentMatrix(SimpleTestCase):
    def test_service_matrix(self):
        for label in ("Услуги","Коммунальные и эксплуатация", "Эксплуатация и коммунальные",
                      "Коммунальные платежи", "Эксплуатационные расходы", "Обслуживание"):
            for phrase,amount in (
                ("6 500",6500), ("6 500 включены в аренду",0), ("6 500 не взимаются",0),
                ("6 500 за квартал","2166.67"),("12 000 в год",1000),
                ("100 ₽/м² в месяц",5000),("1 200 руб./кв.м. в год",5000),
                ("300 рублей за квадрат в квартал",5000),
                ("примерно 6 500",None), ("от 5 000 до 8 000",None),
                ("около 4 200 руб.",None),("0 рублей",0),("2,3 тыс. руб. в месяц",2300),
                ("6 500 ₽ оплачивает собственник",0),
                ("12 000 рублей ежегодно",1000),("9000 ₽ ежеквартально",3000),
                ("6 500 ₽ включены частично",None),("100 USD",None),
            ):
                text=label+" "+phrase
                with self.subTest(text=text):
                    rows=extract_terms({"description":text})
                    self.assertTrue(rows)
                    self.assertEqual(cost(rows[0],50),None if amount is None else Decimal(amount),rows)
    def test_business_totals(self):
        for text,expected in (
            ("Коммунальные 4 200, эксплуатация 2 300",66500),
            ("Коммунальные и эксплуатация вместе 6 500",66500),
            ("Коммунальные и эксплуатация по 6 500 каждая",73000),
            ("Услуги 6 500 включены в аренду",60000),
            ("Услуги 6 500 не взимаются",60000),
            ("Услуги 6 500 за квартал","62166.67"),
            ("Услуги 12 000 в год",61000),
            ("Услуги 100 ₽/м² в месяц",65000),
            ("Коммунальные отдельно",60000),
            ("Эксплуатация 2 300, коммунальные по счётчикам",62300),
            ("Коммунальные услуги оплачиваются сверху - минимальный срок аренды: 12 месяцев",60000),
            ("Сдача в эксплуатацию май 2027 г.",60000),
            ("Условия аренды:1200 руб/м2 или 60 000 рублей в месяцКоммунальный и эксплуатационные платежи оплачиваются отдельно.",60000),
        ):
            with self.subTest(text=text):
                p=object_for(text)
                e=economics(p)
                self.assertEqual(Decimal(e["monthly_total"]),Decimal(expected),p.pricing)
        for text in ("Коммунальные отдельно","Услуги примерно 6 500","Услуги от 5 000 до 8 000"):
            self.assertFalse(economics(object_for(text))["complete"])
    def test_estimate_separate_from_known(self):
        e=economics(object_for("Услуги от 5 000 до 8 000"))
        self.assertIn("65 000,00–68 000,00",e["indicative"])
        self.assertEqual(Decimal(e["monthly_total"]),60000)
        self.assertFalse(e["complete"])
        self.assertIn("66 500",economics(object_for("Услуги примерно 6 500"))["indicative"])

    def test_warehouse(self):
        for suffix,expected in (("",None),(" в месяц",80000),(" в год",Decimal("6666.67"))):
            line="Стоимость коммунальных и эксплуатационных платежей составляет 100 рублей с квадратного метра"+suffix+" при условии использования помещения в качестве склада."
            row=extract_terms({"description":line})[0]
            self.assertEqual(cost(row,800,usage="warehouse"),expected)
            self.assertIsNone(cost(row,800,usage="office"))
    def test_opening(self):
        for label in ("Залог","Депозит","Обеспечительный платёж","Комиссия"):
            for term,expected in (("100%",60000),("50%",30000),("0 рублей",0),("отсутствует",0),
                                  ("не взимается",0),("120 тыс. рублей",120000),("нет",0),
                                  ("60 000 руб.",60000),("обсуждается",None),("по договоренности",None)):
                with self.subTest(label=label,term=term):
                    p=object_for(label+" "+term)
                    actual=commission(p) if label=="Комиссия" else effective_deposit(p)
                    self.assertEqual(actual,expected)
                    self.assertEqual(Decimal(economics(p)["monthly_total"]),60000)
        for phrase,expected in (("за один месяц",60000),("за два месяца",120000),("1,5 месяца",90000)):
            self.assertEqual(effective_deposit(object_for("Залог "+phrase)),expected)
