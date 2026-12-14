from decimal import Decimal
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from .models import Premises, Agency
from .quality import market, inspect, critical, audit_catalog
from . import test_business_fit as fixtures


class QualityTests(TestCase):
    setUp=fixtures.BusinessFitTests.setUp
    profile=fixtures.BusinessFitTests.profile
    candidate=fixtures.BusinessFitTests.candidate
    item=fixtures.BusinessFitTests.item
    assessment=fixtures.BusinessFitTests.assessment

    def unit(self, rent):
        return Premises(agency=self.agency,city="Новосибирск",district="Центральный",
                        location_confirmed=True,commercial_date=timezone.localdate(),
                        premises_type="office",area=Decimal(50),rent=Decimal(rent))

    def test_inclusive_and_per_seat_offers(self):
        from .services import economics
        from .charge_terms import extract_terms
        from .offer_price import resolve
        for suffix in ("кроме уборки","свет отдельно","+ КУ","сверх ставки","по счётчику","не включена вода"):
            self.assertFalse(any(t.get("all_recurring") for t in extract_terms({"description":"Ставка «всё включено», "+suffix})))
        self.assertEqual(resolve({"price":1000,"description":"Аренда 1000 руб за место"})["state"],"review")
        p=self.candidate("inclusive",description="Ставка «Всё включено», без дополнительных платежей.")
        p.utilities=p.operating=p.other_monthly=None
        self.assertTrue(economics(p)["complete"])
        p.vat_mode="unknown"
        self.assertFalse(economics(p)["complete"])
        p.vat_mode="included"
        p.other_monthly=Decimal(2300)
        self.assertFalse(economics(p)["complete"])

    def test_cohorts_and_safety(self):
        pool=[self.unit(60000+i*10) for i in range(12)]
        self.assertFalse(market(pool[:11]))
        stats=market(pool)
        for rent in (5000,720000):
            p=self.unit(rent)
            p.quality=inspect(p,stats)
            self.assertTrue(critical(p))
            self.assertEqual(p.rent,rent)
            self.assertEqual(p.quality["issues"][0]["code"],"period")
            p.district="Советский"
            self.assertIsNone(inspect(p,stats)["reference"])
        p=self.unit(60000)
        p.rate=p.rent
        p.utilities=p.rent
        p.listing_conflicts=[{"key":"floor"}]
        codes={row["code"] for row in inspect(p,previous=1000)["issues"]}
        self.assertTrue({"jump","basis","product","repeated","source_floor"}<=codes)

    def test_review_is_scoped(self):
        p=self.candidate("quality")
        p.rent=p.utilities=Decimal(30000)
        p.save()
        secret=Agency.objects.create(name="Other agency")
        Premises.objects.create(agency=secret,label="foreign review")
        audit_catalog(True)
        self.assertEqual(audit_catalog(True).get("changed",0),0)
        p.refresh_from_db()
        self.assertTrue(critical(p))
        self.assertNotEqual(self.assessment(self.profile("pickup.standard"),p)["rating"]["group"],"recommended")
        page=self.client.get(reverse("catalog_quality"))
        self.assertContains(page,"двойное начисление")
        self.assertNotContains(page,"foreign review")
        member=self.user.membership
        member.role="realtor"
        member.save()
        self.assertEqual(self.client.get(reverse("catalog_quality")).status_code,403)
