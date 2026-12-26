from decimal import Decimal
from django.test import SimpleTestCase
from .tax_terms import evidence,combine
from .description_reparse import analyze
from .metrapi import preview_item
from .test_charge_terms import object_for
from .services import economics


class VAT(SimpleTestCase):
    def test_extra_tax_verb_before_subject(self):
        for phrase in ("К арендной ставке дополнительно начисляется НДС -5%.",
                       "На аренду отдельно начисляется НДС 5%",
                       "На стоимость аренды начисляется дополнительно НДС 5%",
                       "Дополнительно уплачивается НДС — 5%"):
            with self.subTest(phrase=phrase):
                data=preview_item(dict(price=31125,area_total=41.5,price_period="в месяц",
                                       tax_form="НДС не включён",description=phrase))
                self.assertEqual(data["vat_rate"],"5.00")
                self.assertEqual(Decimal(economics(object_for(phrase))["monthly_total"]),63000)
        for phrase in ("Дополнительно не начисляется НДС 5%","НДС 5% не начисляется",
                       "На залог дополнительно начисляется НДС 5%"):
            with self.subTest(phrase=phrase):
                self.assertNotEqual(preview_item(dict(description=phrase))["vat_mode"],"excluded")

    def test_scoped_tax(self):
        for label,key in (("Арендная плата","rent"),("Эксплуатация","operating"),
                          ("Коммунальные платежи","utilities"),("Охрана","security"),
                          ("Общая стоимость","total")):
            for phrase,mode in (
                ("НДС включён","included"),("включая НДС","included"),
                ("в том числе НДС 7%","included"),("в т.ч.НДС 5%","included"),
                ("с учётом НДС","included"),("с НДС","included"),
                ("НДС сверху","excluded"),("НДС оплачивается отдельно","excluded"),
                ("НДС 5% дополнительно","excluded"),("без учёта НДС","unknown"),
                ("НДС не облагается","exempt"),("без НДС","unknown"),
            ):
                with self.subTest(key=key,phrase=phrase):
                    terms=combine(evidence(label+" 1200 ₽, "+phrase,"description"))
                    self.assertEqual(terms[key]["mode"],mode)

    def test_ownership_and_conflict(self):
        for text,mode in (("УСН","unknown"),("Арендодатель работает без НДС","included"),
                          ("Аренда без НДС","unknown"),("С НДС или без НДС","unknown")):
            self.assertEqual(preview_item(dict(description=text))["vat_mode"],mode)
        data=preview_item(dict(price=60000,area_total=50,tax_form="НДС включён",
                               description="Аренда 60 000 ₽. НДС сверху 5%"))
        self.assertEqual(data["vat_mode"],"unknown")
        self.assertEqual(analyze(data)["pricing"],data["pricing"])
        for text,expected in (("НДС 5% дополнительно",63000),
                              ("НДС 7,5% дополнительно",64500),
                              ("Эксплуатация 2000 ₽ плюс НДС 5%",62100),
                              ("Аренда 60 000 ₽, с НДС",60000)):
            with self.subTest(text=text):
                p=object_for(text)
                self.assertEqual(Decimal(economics(p)["monthly_total"]),expected)
