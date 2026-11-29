from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from . import test_parser_automation
from .business_fit import compatibility
from .listing_catalog import import_listings
from .models import Characteristic, ClientRequest, Observation, Premises, RequestPremises, Requirement
from .services import active_requirements, assess_premises, evaluate, compare_rows


class BusinessFitTests(TestCase):
    setUp = test_parser_automation.AutomationTests.setUp
    item = test_parser_automation.AutomationTests.item

    def profile(self, code, low=40, high=100):
        req = ClientRequest.objects.create(
            agency=self.agency, owner=self.user, title=code, business_format=code, budget=100000,
            business_answers={"selection": {"area_min": str(low), "area_max": str(high),
                "customer_access": False, "storage": False, "loading": False, "truck": False, "engineering": []}},
        )
        Requirement.objects.create(request=req, characteristic=Characteristic.objects.get(code="power_kw"),
                                   name="Мощность", unit="кВт", operator="gte", minimum=5, priority="required")
        return req

    def candidate(self, identifier="1", **kwargs):
        row = import_listings(self.agency.pk, self.user, [self.item(
            identifier, **{"commercial_types": ["retail"], "area_total": 60, **kwargs},
        )])[0]
        p = row["premises"]
        p.operating = p.utilities = p.other_monthly = 0
        p.vat_mode = "included"
        p.save()
        return p

    def assessment(self, req, p):
        return assess_premises(req, p, active_requirements(req), list(p.observations.select_related("characteristic")),
                               context=None, preliminary=True)

    def test_warehouse_830_is_blocked_and_cannot_beat_small_pickup(self):
        req = self.profile("pickup.standard")
        small = self.candidate()
        large = self.candidate("2", commercial_types=["warehouse"], area_total=830, price=1)
        page = self.client.get(reverse("analysis", args=[req.pk]))
        self.assertEqual([c["p"].pk for c in page.context["top"]], [small.pk])
        card = self.assessment(req, large)
        self.assertEqual(card["status"], "blocker")
        self.assertEqual(card["score"], 100)
        self.assertTrue(any("830" in row["reason"] for row in card["blockers"]))
        bakery = self.profile("food.bakery_retail")
        self.assertEqual(self.assessment(bakery, large)["status"], "blocker")
        self.assertEqual(self.assessment(bakery, small)["status"], "pass")

    def test_production_bakery_and_conflicting_usage(self):
        req = self.profile("food.bakery_production", 400, 1000)
        p = self.candidate(commercial_types=["manufacturing"], area_total=830)
        self.assertEqual(self.assessment(req, p)["status"], "pass")
        retail = self.profile("pickup.standard", 400, 1000)
        self.assertEqual(self.assessment(retail, p)["status"], "blocker")
        p.premises_type = "office"
        p.save()
        self.assertTrue(any(row["status"] == "clarify" for row in self.assessment(req, p)["compatibility"] if row["code"] == "business_purpose"))

    def test_missing_area_and_division_remain_unknown(self):
        req = self.profile("pickup.standard")
        p = self.candidate()
        p.area_scope = "division_unknown"
        p.save()
        self.assertEqual(self.assessment(req, p)["status"], "clarify")
        p.area_scope, p.area = "whole", None
        p.save()
        self.assertEqual(self.assessment(req, p)["status"], "clarify")
        page = self.client.get(reverse("analysis", args=[req.pk]))
        self.assertEqual(page.context["top"], [])
        self.assertContains(page, "Подходящих помещений по имеющимся данным пока нет.")

    def test_explicit_area_requirement_wins_over_selection(self):
        req = self.profile("food.bakery_retail", 1, 1000)
        Requirement.objects.create(
            request=req, characteristic=Characteristic.objects.get(code="area_sqm"), name="Площадь",
            unit="м²", minimum=40, maximum=100, operator="range", priority="required",
        )
        p = self.candidate(area_total=830)
        self.assertEqual(self.assessment(req, p)["status"], "blocker")

    def test_oversize_requires_storage_and_unloading(self):
        req = self.profile("pickup.oversize")
        req.business_answers = {}
        req.save()
        Requirement.objects.create(request=req, characteristic=Characteristic.objects.get(code="area_sqm"),
                                   name="Площадь", unit="м²", minimum=40, maximum=100, operator="range", priority="required")
        p = self.candidate(description="Мощность 25 кВт. Есть зона хранения. Разгрузка товара отсутствует. Подъезд грузовиков.")
        card = self.assessment(req, p)
        self.assertTrue(any(row["code"] == "business_loading_access" and row["status"] == "blocker" for row in card["compatibility"]))

    def test_same_gate_in_selected_compare_and_report_rows(self):
        req = self.profile("food.bakery_retail")
        p = self.candidate(area_total=830)
        RequestPremises.objects.create(request=req, premises=p)
        ev = evaluate(p, self.user, req)
        self.assertEqual(ev.result["status"], "blocker")
        self.assertTrue(any(row.get("compatibility") for row in ev.result["rows"]))
        rows = compare_rows([p], request_obj=req)
        self.assertTrue(any(row["name"] == "Масштаб и площадь сдаваемого объекта" for row in rows))
        page = self.client.get(reverse("objects", args=[req.pk]))
        self.assertEqual(page.context["cards"][0]["status"], "blocker")

    def test_settings_edit_increments_version_and_preserves_existing_requirements(self):
        req = self.profile("pickup.standard")
        old = list(req.requirements.values_list("pk", flat=True))
        response = self.client.post(reverse("business_fit", args=[req.pk]), {
            "version": req.version, "business_format": "food.bakery_production",
            "preferred": ["manufacturing"], "conditional": ["warehouse"], "area_min": "40", "area_max": "100",
            "source": "Технологическая планировка клиента", "loading": "on",
        })
        self.assertEqual(response.status_code, 200)
        token = response.context["form"]["transition_token"].value()
        response = self.client.post(reverse("business_fit", args=[req.pk]), {
            "version": req.version, "business_format": "food.bakery_production", "transition_token": token,
            "preferred": ["manufacturing"], "conditional": ["warehouse"], "area_min": "40", "area_max": "100",
            "source": "Технологическая планировка клиента", "loading": "on",
        })
        self.assertEqual(response.status_code, 302)
        req.refresh_from_db()
        self.assertEqual(req.version, 2)
        self.assertEqual(req.business_answers["selection"]["area_max"], "100")
        self.assertTrue(set(old).issubset(req.requirements.values_list("pk", flat=True)))

    def test_standard_pickup_requires_a_customer_entrance(self):
        req = self.profile("pickup.standard")
        req.business_answers = {"selection": {"area_min": "40", "area_max": "100"}}
        req.save()
        p = self.candidate()
        self.assertEqual(self.assessment(req, p)["status"], "clarify")
        Observation.objects.create(
            premises=p, characteristic=Characteristic.objects.get(code="visitor_entry"), name="Клиентский вход",
            structured_value="open", source_type="owner", source="Учебная проверка", observed_on="2026-11-29",
            status="confirmed", confirmation="Вход для посетителей проверен", author=self.user,
        )
        self.assertEqual(self.assessment(req, p)["status"], "pass")

    def test_unselected_format_and_incomplete_range_require_clarification(self):
        req = self.profile("pickup.standard")
        p = self.candidate()
        req.business_format = ""
        req.save()
        self.assertEqual(self.assessment(req, p)["status"], "clarify")
        req.business_format = "pickup.standard"
        req.business_answers["selection"].pop("area_max")
        req.save()
        self.assertTrue(any(row["code"] == "business_area" and row["status"] == "clarify" for row in self.assessment(req, p)["compatibility"]))
