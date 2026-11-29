from decimal import Decimal
from django.test import TestCase
from . import test_parser_automation
from .models import Premises, PremisesListing, RequestPremises, ClientRequest, ListingPublication
from .services import economics
from .metrics import opening_costs
from .metrapi import preview_item
from .rental_payments import deposit_month_count
from .test_metrapi import LISTING
from .listing_catalog import import_listings


class RentalPaymentTests(TestCase):
    setUp = test_parser_automation.AutomationTests.setUp

    def test_fixed_monthly_zero_and_unknown_amounts(self):
        for rent, deposit, months, subtotal, unknown in (
            (50000, 50000, None, "100000.00", False),
            (50000, None, 2, "150000.00", False),
            (50000, 0, None, "50000.00", False),
            (50000, None, None, "50000.00", True),
            (None, 50000, None, "50000.00", True),
            (None, None, None, None, True),
        ):
            with self.subTest(rent=rent, deposit=deposit, months=months):
                p = Premises(agency=self.agency, label="Тест", rent=Decimal(rent) if rent is not None else None,
                             deposit=Decimal(deposit) if deposit is not None else None,
                             deposit_months=Decimal(months) if months is not None else None)
                costs = economics(p)
                self.assertEqual(costs["rental_payment"], subtotal)
                self.assertEqual(costs["rental_payment_unknown"], unknown)

    def test_rate_and_months_recalculate_without_recurring_deposit(self):
        p = Premises.objects.create(agency=self.agency, label="Тест", area=50, rate=1000, deposit_months=2,
                                    commission=5000, operating=0, utilities=0, other_monthly=0, vat_mode="included")
        p.refresh_from_db()
        first = economics(p)
        self.assertEqual(Decimal(first["base"]), Decimal("50000.00"))
        self.assertEqual(first["effective_deposit"], "100000.00")
        self.assertEqual(first["rental_payment"], "150000.00")
        self.assertEqual(first["monthly_total"], "50000.00")
        req = ClientRequest.objects.create(agency=self.agency, owner=self.user, title="Тест")
        link = RequestPremises.objects.create(request=req, premises=p, adaptation=0, equipment=0,
                                             initial_stock=0, other_once=0, cash_reserve=0)
        self.assertEqual(sum(value for _, value in opening_costs(p, link)), Decimal("105000"))
        p.area = Decimal(60)
        self.assertEqual(economics(p)["rental_payment"], "180000.00")
        p.area_scope = "division_unknown"
        self.assertIsNone(economics(p)["rental_payment"])
        self.assertTrue(economics(p)["rental_payment_unknown"])

    def test_month_text_import_remains_dynamic(self):
        for text in ("2 месяца", "за два месяца", "залог за 2 месяца аренды", "2 мес."):
            self.assertEqual(deposit_month_count(text), "2.00")
        for text in ("от 1 до 2 месяцев", "50%", "не указан"):
            self.assertIsNone(deposit_month_count(text))
        item = preview_item({**LISTING, "price": 50000, "price_unit": "", "price_period": "в месяц", "deposit": "2 месяца"})
        imported = import_listings(self.agency.pk, self.user, [item])[0]["premises"]
        self.assertEqual(imported.deposit_months, Decimal(2))
        self.assertIsNone(imported.deposit)
        self.assertEqual(economics(imported)["rental_payment"], "150000.00")
        page = self.client.get("/app/premises", {"initial_max": 160000, "deposit_min": 100000})
        self.assertEqual([row["p"].pk for row in page.context["cards"]], [imported.pk])

    def test_legacy_month_terms_without_overwriting_manual_values(self):
        p = Premises.objects.create(agency=self.agency, label="Прежний импорт", rent=50000, commercial_source_type="listing")
        first = ListingPublication.objects.create(
            agency=self.agency, premises=p, source="avito", source_id="legacy-months",
            snapshot={"state": "active", "deposit_text": "2 месяца"},
        )
        self.assertEqual(economics(p)["effective_deposit"], "100000.00")
        self.assertEqual(economics(p)["rental_payment"], "150000.00")
        p.refresh_from_db()
        self.assertIsNone(p.deposit_months)
        page = self.client.get("/app/premises", {"initial_max": 160000, "deposit_min": 100000})
        self.assertIn(p.pk, [row["p"].pk for row in page.context["cards"]])
        media = PremisesListing.objects.create(premises=p, projected={"deposit": "50000"})
        p = Premises.objects.get(pk=p.pk)
        self.assertTrue(economics(p)["rental_payment_unknown"])
        media.delete()
        ListingPublication.objects.create(
            agency=self.agency, premises=p, source="cian", source_id="legacy-other",
            snapshot={"state": "active", "deposit_text": "3 месяца"},
        )
        p = Premises.objects.get(pk=p.pk)
        self.assertTrue(economics(p)["rental_payment_unknown"])
        p.deposit = Decimal(12000)
        self.assertEqual(economics(p)["effective_deposit"], "12000")
