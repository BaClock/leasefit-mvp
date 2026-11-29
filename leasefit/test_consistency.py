from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import test_business_fit as fixtures
from .models import Characteristic, Requirement, Observation, ListingPublication, ListingPublicationVersion
from .business_fit import area_bounds
from .business_fit_forms import validate_profile_area
from .services import check_requirement, assess_business_requirements, active_requirements
from .metrics import evidence_summary
from .metrapi import MetrapiError, ListingUnavailable, MetrapiQuota


class ConsistencyTests(TestCase):
    setUp = fixtures.BusinessFitTests.setUp
    profile = fixtures.BusinessFitTests.profile
    candidate = fixtures.BusinessFitTests.candidate
    item = fixtures.BusinessFitTests.item
    assessment = fixtures.BusinessFitTests.assessment

    def rule(self, req, code, **values):
        char = Characteristic.objects.get(code=code)
        return Requirement.objects.create(request=req, characteristic=char, name=values.pop("name", char.label),
                                           unit=char.unit, operator=values.pop("operator", "eq"), **values)

    def fact(self, p, code, **values):
        char = Characteristic.objects.get(code=code)
        return Observation.objects.create(premises=p, characteristic=char, name=char.label, unit=char.unit,
            observed_on=timezone.localdate(), source="Проверочный источник", author=self.user, **values)

    def test_required_and_desired_area_are_independent(self):
        req, p = self.profile("pickup.standard"), self.candidate()
        self.rule(req, "area_sqm", minimum=40, maximum=100, operator="range", priority="required")
        self.rule(req, "area_sqm", name="Желательная площадь", minimum=200, maximum=300, operator="range", priority="desired")
        card = self.assessment(req, p)
        self.assertEqual(card["status"], "pass")
        self.assertTrue(any(row["status"] == "desired_fail" for row in card["rows"]))
        gate = next(row for row in card["compatibility"] if row["code"] == "business_area")
        self.assertEqual(gate["status"], "pass")
        self.assertNotIn("200–100", gate["reason"])

    def test_contradictory_required_bounds_are_clarification_and_cannot_save(self):
        req, p = self.profile("pickup.standard"), self.candidate()
        one = self.rule(req, "area_sqm", minimum=40, maximum=100, operator="range", priority="required")
        two = self.rule(req, "area_sqm", name="Вторая площадь", minimum=200, operator="gte", priority="required")
        self.assertEqual(self.assessment(req, p)["status"], "clarify")
        errors = []
        grouped = SimpleNamespace(ambiguous_codes={"area_sqm"}, add_error=lambda field, message: errors.append(message))
        forms = SimpleNamespace(forms=[SimpleNamespace(instance=r, cleaned_data={key: getattr(r, key) for key in ("operator", "minimum", "maximum", "priority")}) for r in (one, two)])
        self.assertFalse(validate_profile_area(grouped, forms))
        self.assertTrue(errors)

    def test_conflicts_and_confirmed_priority_match_process_and_ordinary_checks(self):
        req, p = self.profile("food.bakery_production"), self.candidate(commercial_types=["manufacturing"])
        req.business_answers["selection"]["engineering"] = ["water_supply"]
        req.save()
        self.fact(p, "water_supply", boolean=True, source_type="owner", status="unverified")
        self.fact(p, "water_supply", boolean=False, source_type="listing", status="unverified")
        probe = Requirement(characteristic=Characteristic.objects.get(code="water_supply"), name="Вода", expected=True, operator="eq", priority="required")
        observations = list(p.observations.select_related("characteristic"))
        ordinary = check_requirement(probe, p, observations=[o for o in observations if o.characteristic.code == "water_supply"], preliminary=True)
        gate = next(row for row in self.assessment(req, p)["compatibility"] if row["code"] == "business_water_supply")
        self.assertEqual((ordinary["status"], gate["status"]), ("clarify", "clarify"))
        self.assertEqual(ordinary["reason"], gate["reason"])
        self.assertEqual(len(gate["sources"]), 2)
        self.fact(p, "water_supply", boolean=True, source_type="owner", status="confirmed", confirmation="Подтверждено собственником")
        gate = next(row for row in self.assessment(req, p)["compatibility"] if row["code"] == "business_water_supply")
        self.assertEqual(gate["status"], "pass")
        self.assertEqual(p.observations.filter(characteristic__code="water_supply").count(), 3)

    def test_m14_does_not_promote_preliminary_listing_to_confirmed(self):
        req, p = self.profile("pickup.standard"), self.candidate()
        power = req.requirements.get(characteristic__code="power_kw")
        observations = list(p.observations.filter(characteristic=power.characteristic).select_related("characteristic"))
        row = check_requirement(power, p, observations=observations, preliminary=True)
        self.assertEqual(row["status"], "pass")
        self.assertEqual(evidence_summary([row]), {"confirmed": 0, "unconfirmed": 1, "unknown": 0})
        for values in ({"scope": "building"}, {"superseded": True}, {"source_type": "archive"}, {"observed_on": timezone.localdate() + timedelta(days=1)}):
            p.observations.all().update(**values)
            row = check_requirement(power, p, observations=list(p.observations.select_related("characteristic")), preliminary=True)
            self.assertEqual(row["status"], "clarify")

    def test_history_supports_structured_and_invalid_values(self):
        p = self.candidate()
        pub = p.publications.get()
        examples = [("visitor_entry", "open", "Свободный вход"), ("unloading_methods", ["yard", "dock"], "Через вход со двора"),
                    ("operating_schedule", {"mode": "always"}, "Круглосуточно"), ("visitor_entry", None, "Неизвестно"),
                    ("visitor_entry", ["invalid"], "историческое значение")]
        for number, (code, value, label) in enumerate(examples, 2):
            ListingPublicationVersion.objects.create(publication=pub, number=number, snapshot={"facts": {code: {"structured_value": value}}})
        ListingPublicationVersion.objects.create(publication=pub, number=7, snapshot={"facts": ["bad"]})
        page = self.client.get(reverse("publication_history", args=[p.pk, pub.pk]))
        for _, _, label in examples:
            self.assertContains(page, label)
        self.assertContains(page, "Некорректные исторические данные")

    @patch("leasefit.listing_checks.find_rental")
    def test_freshness_checks_all_publications_and_keeps_errors_separate(self, find):
        p = self.candidate()
        first = p.publications.get()
        item = self.item(first.source_id, commercial_types=["retail"], area_total=60)
        second = ListingPublication.objects.create(agency=self.agency, premises=p, source="cian", source_id="other", snapshot={}, active=True)
        find.side_effect = [item, MetrapiQuota("Квота")]
        url = reverse("catalog_listing_refresh", args=[p.pk])
        self.assertEqual(self.client.post(url).status_code, 302)
        self.assertEqual(find.call_count, 2)
        check = p.listing_checks.first()
        self.assertEqual(check.status, "error")
        second.refresh_from_db()
        self.assertTrue(second.active)
        self.assertIsNone(second.checked_at)
        find.side_effect = [item, ListingUnavailable("Снято")]
        self.client.post(url)
        second.refresh_from_db()
        self.assertFalse(second.active)
        self.assertEqual(p.listing_checks.first().status, "unavailable")
        find.side_effect = [item, {**item, "source": "cian", "source_id": "other", "url": "https://cian.ru/rent/commercial/other", "rent": "70000"}]
        self.client.post(url)
        check = p.listing_checks.first()
        self.assertEqual(check.status, "changed")
        self.assertTrue(check.results[1]["changes"])
        self.assertContains(self.client.get(reverse("catalog_premises", args=[p.pk])), "Проверить актуальность")

    def test_format_change_requires_preview_and_explicit_transfer(self):
        req = self.profile("pickup.standard")
        url = reverse("business_fit", args=[req.pk])
        payload = {"version": req.version, "business_format": "food.bakery_production", "preferred": ["retail"], "source": "Прежний ПВЗ"}
        preview = self.client.post(url, payload)
        self.assertContains(preview, "Предварительный просмотр смены формата")
        req.refresh_from_db()
        self.assertEqual(req.business_format, "pickup.standard")
        form = preview.context["form"]
        payload = {key: field.value() for key, field in ((field.name, field) for field in form) if field.value() is not None}
        payload.pop("transfer", None)
        self.assertEqual(payload["preferred"], ["manufacturing", "catering"])
        self.assertIn("water_supply", payload["engineering"])
        payload["loading"] = "on"
        self.assertEqual(self.client.post(url, payload).status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.version, 2)
        self.assertEqual(req.business_answers["selection"]["preferred"], ["manufacturing", "catering"])
        self.assertEqual(req.business_answers["selection_origins"]["preferred"], "auto")

    def test_transfer_is_explicit_and_stale_preview_is_rejected(self):
        req = self.profile("pickup.standard")
        req.business_answers.update(storage="yes")
        req.save()
        url = reverse("business_fit", args=[req.pk])
        preview = self.client.post(url, {"version": req.version, "business_format": "food.bakery_production"})
        data = {field.name: field.value() for field in preview.context["form"] if field.value() is not None}
        data["transfer"] = ["selection:preferred", "answer:storage"]
        self.assertEqual(self.client.post(url, data).status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.business_answers["storage"], "yes")
        self.assertEqual(req.business_answers["selection_origins"]["preferred"], "carried")
        self.assertEqual(self.client.post(url, data).status_code, 409)

    @patch("leasefit.listing_checks.find_rental")
    def test_wrong_source_response_cannot_replace_or_archive_publication(self, find):
        p = self.candidate()
        pub = p.publications.get()
        before = pub.snapshot
        find.return_value = self.item("another-object")
        self.client.post(reverse("catalog_listing_refresh", args=[p.pk]))
        pub.refresh_from_db()
        self.assertEqual(pub.snapshot, before)
        self.assertTrue(pub.active)
        self.assertEqual(p.listing_checks.first().status, "error")
