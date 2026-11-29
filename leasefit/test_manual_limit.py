from unittest.mock import patch

from django.test import TestCase
from django.core import signing

from . import test_parser_automation
from .metrapi import MetrapiError
from .models import ListingPublication
from .parser_forms import ManualSearchForm
from .views import METRAPI_SEARCH_SALT
from .listing_catalog import import_listings


class ManualLimitTests(TestCase):
    setUp = test_parser_automation.AutomationTests.setUp
    item = test_parser_automation.AutomationTests.item

    @patch("leasefit.views.rental_page")
    def test_only_allowed_limits(self, page):
        self.assertEqual(ManualSearchForm()["maximum"].value(), 25)
        for value in ("", "0", "11", "100", "-1", "25.0", "text"):
            response = self.client.post("/app/parser", {"locality": "Новосибирск", "maximum": value})
            self.assertIn("maximum", response.context["form"].errors)
        page.assert_not_called()
        page.return_value = ([], None, 0)
        for value in ("10", "25", "50"):
            result = self.client.post("/app/parser", {"locality": "Новосибирск", "maximum": value})
            self.assertFalse(result.context["form"].errors)
            self.assertEqual(page.call_args.kwargs["limit"], int(value))

    @patch("leasefit.views.rental_page")
    def test_limit_counts_filtered_existing_publications_and_survives_retry(self, page):
        existing = [self.item(str(i)) for i in range(1, 5)]
        import_listings(self.agency.pk, self.user, existing)
        page.side_effect = [
            ([*existing, self.item("99", district="Советский")], "page2", 5),
            MetrapiError("Временная ошибка"),
            ([self.item(str(i)) for i in range(5, 15)], "page3", 10),
        ]
        first = self.client.post("/app/parser", {
            "locality": "Новосибирск", "maximum": "10", "districts": ["Центральный"],
            "categories": ["warehouse", "free_purpose"], "source": ["avito", "cian"],
        })
        self.assertContains(first, "Обработано 4 из 10")
        token = first.context["continuation"]
        paused = self.client.post("/app/parser", {"continuation": token, "maximum": "50"})
        self.assertEqual(paused.context["continuation"], token)
        self.assertEqual(paused.context["search"]["found"], 4)
        final = self.client.post("/app/parser", {"continuation": token, "maximum": "50"})
        self.assertContains(final, "Обработано 10 из 10")
        self.assertIsNone(final.context["continuation"])
        self.assertFalse(final.context["auto_continue"])
        self.assertEqual(ListingPublication.objects.count(), 10)
        self.assertEqual([call.kwargs["limit"] for call in page.call_args_list], [10, 6, 6])

    @patch("leasefit.views.rental_page")
    def test_short_result_and_completed_continuation(self, page):
        page.return_value = ([self.item()], None, 1)
        result = self.client.post("/app/parser", {"locality": "Новосибирск", "maximum": "25"})
        self.assertContains(result, "Обработано 1 из 25")
        self.assertIsNone(result.context["continuation"])
        payload = {"user": self.user.pk, "agency": self.agency.pk, "cursor": "unused", "found": 25,
                   "saved": 25, "created": 0, "linked": 0, "filters": {"locality": "Новосибирск", "maximum": 25}}
        token = signing.dumps(payload, salt=METRAPI_SEARCH_SALT)
        page.reset_mock()
        result = self.client.post("/app/parser", {"continuation": token})
        page.assert_not_called()
        self.assertContains(result, "Обработано 25 из 25")

    @patch("leasefit.views.find_rental")
    def test_direct_link_has_one_item(self, find):
        find.return_value = self.item()
        result = self.client.post("/app/parser", {"mode": "listing", "url": self.item()["url"]})
        self.assertContains(result, "Обработано 1 из 1")
