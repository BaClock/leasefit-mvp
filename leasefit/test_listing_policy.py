from io import BytesIO
from uuid import uuid4
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader

from . import test_business_fit as fixtures
from .models import Characteristic, Observation, Requirement, RequestPremises
from .business import FORMATS
from .listing_catalog import import_listings, refresh_publication
from .metrapi import preview_item
from .services import check_requirement, active_requirements, economics, evaluate, current_evaluation, issue_report, RULES_VERSION
from .metrics import evidence_summary
from .evidence import verified
from .test_metrapi import LISTING


class ListingPolicyTests(TestCase):
    setUp = fixtures.BusinessFitTests.setUp
    profile = fixtures.BusinessFitTests.profile
    candidate = fixtures.BusinessFitTests.candidate
    item = fixtures.BusinessFitTests.item
    assessment = fixtures.BusinessFitTests.assessment

    def test_power_pass_fail_and_legacy_values_are_not_rewritten(self):
        req, p = self.profile("pickup.standard"), self.candidate(description="Мощность 15 кВт.")
        rule = req.requirements.get(characteristic__code="power_kw")
        observation = p.observations.get(characteristic__code="power_kw")
        before = (observation.status, observation.source, observation.source_url, observation.observed_on)
        rule.minimum = 8
        passed = check_requirement(rule, p)
        self.assertEqual(passed["status"], "pass")
        self.assertEqual(evidence_summary([passed]), {"confirmed": 1, "unconfirmed": 0, "unknown": 0})
        self.assertNotIn("Не подтверждено", passed["value"])
        rule.minimum = 40
        failed = check_requirement(rule, p)
        self.assertEqual(failed["status"], "blocker")
        self.assertIn("25", failed["reason"])
        observation.refresh_from_db()
        self.assertEqual((observation.status, observation.source, observation.source_url, observation.observed_on), before)

    def test_every_value_kind_is_accepted_without_preliminary_mode(self):
        p = self.candidate()
        for code, values, expected in (
            ("area_sqm", {"value": 60}, {"operator": "gte", "minimum": 40}),
            ("water_supply", {"boolean": False}, {"operator": "eq", "expected": False}),
            ("floor", {"text": "1"}, {"operator": "eq", "expected_text": "1"}),
            ("visitor_entry", {"structured_value": "open"}, {"operator": "eq", "structured_value": "open"}),
            ("unloading_methods", {"structured_value": ["yard", "dock"]}, {"operator": "eq", "structured_value": ["yard"]}),
            ("operating_schedule", {"structured_value": {"mode": "always"}}, {"operator": "eq", "structured_value": {"mode": "always"}}),
        ):
            with self.subTest(code=code):
                char = Characteristic.objects.get(code=code)
                observation = Observation.objects.create(premises=p, characteristic=char, name=char.label, unit=char.unit,
                    source_type="listing", source="Объявление", source_url=LISTING["url"], observed_on=timezone.localdate(), author=self.user, **values)
                rule = Requirement(characteristic=char, name=char.label, priority="required", unit=char.unit, **expected)
                row = check_requirement(rule, p, observations=[observation])
                self.assertEqual(row["status"], "pass")
                self.assertEqual(evidence_summary([row])["confirmed"], 1)

    def test_missing_wet_point_is_only_asked_when_required_and_false_is_known(self):
        req, p = self.profile("pickup.standard"), self.candidate(description="Мощность 15 кВт.")
        self.assertFalse(any("мокрой" in row["question"] for row in self.assessment(req, p)["rows"]))
        char = Characteristic.objects.get(code="wet_points")
        rule = Requirement.objects.create(request=req, characteristic=char, name=char.label, unit=char.unit, operator="eq", expected=True)
        row = check_requirement(rule, p)
        self.assertEqual(row["status"], "clarify")
        self.assertIn("мокрой точки", row["question"])
        item = self.item("wet-negative", description="Мокрой точки нет.")
        other = import_listings(self.agency.pk, self.user, [item])[0]["premises"]
        self.assertEqual(check_requirement(rule, other)["status"], "blocker")
        rule.expected = False
        self.assertEqual(check_requirement(rule, other)["status"], "pass")

    def test_potential_and_ranges_do_not_replace_current_power(self):
        req = self.profile("pickup.standard")
        rule = req.requirements.get(characteristic__code="power_kw")
        for description in ("Мощность можно увеличить до 40 кВт.", "Мощность 15–40 кВт."):
            item = self.item("uncertain-"+str(len(description)), description=description)
            p = import_listings(self.agency.pk, self.user, [item])[0]["premises"]
            self.assertEqual(check_requirement(rule, p)["status"], "clarify")
            self.assertFalse(p.observations.filter(characteristic__code="power_kw", value=40).exists())
        upgrade = preview_item({**LISTING, "description": "Мощность можно увеличить до 40 кВт."})
        self.assertTrue(upgrade["facts"]["power_upgrade"]["boolean"])
        self.assertIn("40", upgrade["facts"]["power_upgrade"]["text"])

    def test_explicit_listing_conflicts_with_owner_even_if_owner_confirmed(self):
        req, p = self.profile("pickup.standard"), self.candidate(description="Мощность 15 кВт.")
        char = Characteristic.objects.get(code="power_kw")
        Observation.objects.create(premises=p, characteristic=char, name=char.label, unit=char.unit, value=40,
            source_type="owner", source="Собственник", observed_on=timezone.localdate(), status="confirmed", confirmation="Ответ", author=self.user)
        rule = req.requirements.get(characteristic=char)
        row = check_requirement(rule, p)
        self.assertEqual(row["status"], "clarify")
        self.assertEqual(evidence_summary([row])["unconfirmed"], 1)

    def test_finance_zero_values_and_missing_regular_payments(self):
        req, p = self.profile("pickup.standard"), self.candidate(description="Мощность 15 кВт.", price=50000, deposit="Без залога")
        complete = economics(p, req)
        self.assertEqual(complete["rental_payment"], "50000.00")
        self.assertTrue(self.assessment(req,p)["outcome"]["monthly"]["confirmed"])
        p.utilities = None
        missing = economics(p, req)
        self.assertFalse(missing["complete"])
        self.assertTrue(any("Коммуналь" in text for text in missing["missing"]))

    def test_catalog_selected_compare_and_new_pdf_share_policy(self):
        req, p = self.profile("pickup.standard"), self.candidate(description="Мощность 15 кВт.")
        RequestPremises.objects.create(request=req, premises=p)
        req.requirements.filter(characteristic__code="power_kw").update(minimum=8)
        ev = evaluate(p, self.user, req)
        self.assertEqual(ev.result["status"], "pass")
        self.assertEqual(ev.result["evidence_summary"]["confirmed"], 1)
        page = self.client.get(reverse("catalog_premises", args=[p.pk]))
        self.assertContains(page, "Подтверждено по объявлению")
        self.assertEqual(self.client.get(reverse("objects", args=[req.pk])).context["cards"][0]["status"], "pass")
        ev.rules_version = "p0-3.5"
        ev.save(update_fields=["rules_version"])
        self.assertIsNone(current_evaluation(p,req))
        evaluate(p, self.user, req)
        report = issue_report(req,[p],"",self.user,uuid4(),report_type="broker_detailed")
        text = " ".join(page.extract_text() for page in PdfReader(BytesIO(bytes(report.pdf))).pages)
        self.assertIn("подтверждено 1", text)
        self.assertNotIn("Не подтверждено", text)

    def test_policy_applies_to_all_business_formats(self):
        p = self.candidate(description="Мощность 15 кВт.")
        for code in FORMATS:
            with self.subTest(code=code):
                req = self.profile(code)
                rule = req.requirements.get(characteristic__code="power_kw")
                self.assertEqual(check_requirement(rule,p)["status"], "pass")

    def test_refresh_retires_legacy_confirmed_listing_and_url_based_observations(self):
        p = self.candidate(description="Мощность 15 кВт.")
        pub = p.publications.get()
        original = p.observations.get(characteristic__code="power_kw")
        original.status = "confirmed"
        original.source = pub.snapshot["url"]
        original.save(update_fields=["status", "source"])
        fresh = self.item(pub.source_id, description="Мощность 20 кВт.", commercial_types=["retail"], area_total=60)
        refresh_publication(pub.pk,pub.checked_at,fresh,self.user)
        original.refresh_from_db()
        self.assertTrue(original.superseded)
        self.assertEqual(original.value, 15)
        self.assertEqual(p.observations.filter(characteristic__code="power_kw",superseded=False).get().value, 20)
