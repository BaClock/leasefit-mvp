from decimal import Decimal
from django.test import SimpleTestCase
from .models import Premises, ClientRequest
from .services import economics
from .test_charge_terms import object_for


class ExpenseStates(SimpleTestCase):
    def test_partial_bounds(self):
        for label, key in (("Коммунальные платежи","utilities"),("Эксплуатация","operating"),
                           ("Коммунальные и эксплуатация","bundle"),("Охрана","security"),
                           ("Электричество","electricity"),("Отопление","heat")):
            for phrase,state,known,low,estimate in (
                ("1 500 ₽","known",61500,61500,None),
                ("включены в аренду","included",60000,60000,None),
                ("не взимаются","absent",60000,60000,None),
                ("отдельно","separate",60000,60000,None),
                ("по счетчику","metered",60000,60000,None),
                ("около 2 000 ₽","estimate",60000,60000,62000),
                ("от 800 до 2 100 ₽","range",60000,60800,None),
                ("оплачиваются при условии использования помещения в качестве склада","conditional",60000,60000,None),
                ("1 200 ₽ в год","known",60100,60100,None),
                ("60 ₽/м² в месяц","known",63000,63000,None)):
                with self.subTest(label=label,phrase=phrase):
                    p=object_for(label+" "+phrase)
                    p.other_monthly=None
                    e=economics(p,ClientRequest(budget=Decimal(65000)),context=None)
                    line=next(x for x in e["expenses"] if x["key"]==key)
                    self.assertEqual(line["state"],state)
                    self.assertEqual(Decimal(e["known_monthly"]),known)
                    self.assertEqual(Decimal(e["minimum_monthly"]),low)
                    self.assertEqual(Decimal(e["budget_reserve"]),65000-known)
                    self.assertEqual(e["estimated_monthly"],f"{estimate}.00" if estimate else None)
                    self.assertIsNone(p.other_monthly)
                    self.assertNotIn("Прочие регулярные",str(e["missing"]))

    def test_absence_is_not_zero(self):
        p=Premises(vat_mode="included")
        self.assertIsNone(economics(p)["known_monthly"])
        self.assertIsNone(economics(p)["once_total"])
        self.assertIsNone(economics(p)["entry_total"])
        p.deposit=Decimal(0)
        self.assertEqual(Decimal(economics(p)["once_total"]),0)
        p.deposit=None
        p.rent=Decimal(60000)
        p.operating=p.utilities=Decimal(0)
        e=economics(p)
        self.assertEqual(e["full_monthly"],"60000.00")
        self.assertIsNone(p.other_monthly)
        self.assertEqual(e["expenses"][-1]["state"],"unmentioned")
        p.listing_conflicts=[{"key":"other_monthly"}]
        self.assertIsNone(economics(p)["full_monthly"])

    def test_mandatory_extra(self):
        for phrase,amount,required in (
            ("дополнительно охрана",60000,True),
            ("охрана 2 000 ₽",62000,False),
            ("парковка по желанию 3 000 ₽",60000,False),
            ("здание охраняется, есть парковка",60000,False),
            ("дополнительных платежей нет",60000,False),
        ):
            with self.subTest(phrase=phrase):
                p=object_for("Аренда 60 000 ₽, "+phrase)
                p.other_monthly=None
                e=economics(p)
                self.assertEqual(Decimal(e["known_monthly"]),amount)
                self.assertEqual(e["extra_required"],required)
