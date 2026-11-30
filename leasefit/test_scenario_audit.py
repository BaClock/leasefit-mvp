"""Regression matrix for import, business formats, evidence and finance."""

from copy import deepcopy
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from pypdf import PdfReader

from . import test_business_fit as fixtures
from .business import FORMATS, recommendations
from .business_fit import defaults
from .business_forms import BusinessSetupForm
from .listing_catalog import import_listings
from .metrapi import SOURCES, preview_item
from .listing_filters import CATEGORY_NAMES
from .models import Characteristic, Observation, RequestPremises, Requirement
from .services import (
    active_requirements, assess_premises, check_requirement, current_evaluation,
    economics, evaluate, issue_report, rank_premises,
)
from .metrics import financial_metrics
from .test_metrapi import LISTING

COMPLETE_DESCRIPTION = (
    "Мощность электросети: 50 кВт. Вода и канализация. Вентиляция. Отдельная вытяжка. "
    "Отопление. Отдельный вход с улицы. Свободный вход для клиентов. Пандус. "
    "Витринные окна. Зона хранения. Подъезд грузовиков. "
    "Разгрузка через основной вход с улицы. Доступ 24/7."
)


class ScenarioAuditTests(TestCase):
    setUp = fixtures.BusinessFitTests.setUp
    profile = fixtures.BusinessFitTests.profile
    candidate = fixtures.BusinessFitTests.candidate
    item = fixtures.BusinessFitTests.item
    assessment = fixtures.BusinessFitTests.assessment

    def test_twenty_business_formats_and_eight_outcomes(self):
        count = 0
        for index, code in enumerate(FORMATS, 100):
            with self.subTest(format=code):
                req = self.profile(code)
                req.business_answers = {"selection": {"area_min": "40", "area_max": "100"}}
                req.save()
                power_rule = req.requirements.get(characteristic__code="power_kw")
                power_rule.minimum = 40
                power_rule.save()
                category = defaults(req)["preferred"][0]
                if category == "service":
                    p = self.candidate(str(index), description=COMPLETE_DESCRIPTION,
                                       commercial_types=["free_purpose"], entrance_type="Отдельный")
                    p.permitted_uses = ["service"]
                    p.save()
                else:
                    p = self.candidate(str(index), description=COMPLETE_DESCRIPTION,
                                       commercial_types=[category], entrance_type="Отдельный")
                power = p.observations.get(characteristic__code="power_kw", superseded=False)
                base_status = "clarify" if code == "food.bakery" else "pass"
                card = self.assessment(req, p)
                self.assertEqual(card["status"], base_status, card["unclear"])
                self.assertEqual(card["outcome"]["group"], "clarify" if base_status == "clarify" else "recommended")
                self.assertEqual(card["score"], None if base_status == "clarify" else 100)
                count += 1

                for status, value, expected in (
                    ("unverified", 10, "blocker"),
                    ("unknown", None, "clarify"),
                    ("conflict", 50, "clarify"),
                ):
                    power.status, power.value = status, value
                    power.save()
                    card = self.assessment(req, p)
                    self.assertEqual(card["status"], expected)
                    self.assertNotEqual(card["outcome"]["group"], "recommended")
                    count += 1
                power.status, power.value = "unverified", 50
                power.save()
                p.area = 830
                p.save()
                self.assertEqual(self.assessment(req, p)["status"], "blocker")
                count += 1
                p.area = None
                p.save()
                self.assertEqual(self.assessment(req, p)["status"], "clarify")
                count += 1
                p.area = 60
                p.save()
                req.budget = 1
                req.save()
                card = self.assessment(req, p)
                self.assertEqual(card["outcome"]["monthly"]["state"], "over")
                self.assertNotEqual(card["outcome"]["group"], "recommended")
                count += 1
                req.budget = 100000
                req.save()
                p.utilities = None
                p.save()
                self.assertFalse(self.assessment(req, p)["economics"]["complete"])
                self.assertNotEqual(self.assessment(req, p)["outcome"]["group"], "recommended")
                count += 1
        print(f"Business matrix: {len(FORMATS)} formats, {count} checked outcomes")

    def test_templates_for_every_format_preserve_process_answers(self):
        for code in FORMATS:
            with self.subTest(format=code):
                req = self.profile(code)
                form = BusinessSetupForm(
                    {"business_format": code, "customers": "yes", "unloading": "yes",
                     "visitor_entry": "open", "unloading_methods": ["street"],
                     "preparation": "yes", "baking": "yes", "extraction": "yes"},
                    request_obj=req,
                )
                self.assertTrue(form.is_valid(), form.errors)
                answers = form.answers()
                suggested = recommendations(code, answers)
                self.assertEqual(suggested["visitor_entry"], "open")
                self.assertEqual(suggested["unloading_methods"], ["street"])
                self.assertTrue(set(FORMATS[code].defaults) <= suggested.keys())
                if code.startswith("food."):
                    for characteristic in ("water_supply", "sewerage", "ventilation", "separate_exhaust"):
                        self.assertTrue(suggested[characteristic])
                url = reverse("business_setup", args=[req.pk])
                payload = {
                    "action": "preview", "business_format": code,
                    "customers": "yes", "unloading": "yes", "visitor_entry": "open",
                    "unloading_methods": ["street"], "preparation": "yes", "baking": "yes", "extraction": "yes",
                }
                preview = self.client.post(url, payload)
                self.assertEqual(preview.status_code, 200)
                applied = self.client.post(url, {"action": "apply", "preview": preview.context["preview"]})
                self.assertEqual(applied.status_code, 302)
                req.refresh_from_db()
                actual = {rule.characteristic.code: rule for rule in req.requirements.select_related("characteristic")}
                self.assertTrue(suggested.keys() <= actual.keys())
                self.assertEqual(actual["visitor_entry"].structured_value, "open")
                self.assertEqual(actual["unloading_methods"].structured_value, ["street"])
                self.assertEqual(actual["power_kw"].minimum, 5)
                count, version = req.requirements.count(), req.version
                repeated = self.client.post(url, payload)
                self.client.post(url, {"action": "apply", "preview": repeated.context["preview"]})
                req.refresh_from_db()
                self.assertEqual((req.requirements.count(), req.version), (count, version))

    def test_mixed_letters_and_source_fragments_are_imported(self):
        description = (
            "Мoщнocть элeктрoceти: 50 кBт.\n"
            " — Отдельный вxoд с улицы.\n — Большиe витринныe oкнa.\n"
            " — Вoзможноcть размещения вывески на фасаде.\n"
            " — Кондиционирование.\n — Собственный санузел."
        )
        parsed = preview_item({**LISTING, "description": description, "entrance_type": None})
        self.assertEqual(parsed["facts"]["power_kw"]["value"], "50.00")
        self.assertEqual(parsed["facts"]["power_kw"]["extraction"]["fragments"], ["Мoщнocть элeктрoceти: 50 кBт"])
        for code in ("separate_entrance", "display_windows", "signage", "air_conditioning", "restroom"):
            self.assertIs(parsed["facts"][code]["boolean"], True)
        p = import_listings(self.agency.pk, self.user, [parsed])[0]["premises"]
        req = self.profile("office.internal")
        rule = req.requirements.get(characteristic__code="power_kw")
        rule.minimum = 40
        result = check_requirement(rule, p, preliminary=True)
        self.assertEqual(result["status"], "pass")
        self.assertIn("50", result["value"])
        self.assertEqual(p.observations.get(characteristic__code="power_kw").status, "unverified")

    def test_power_ranges_scope_and_potential_capacity_stay_unknown(self):
        for description in (
            "Возможно увеличить мощность до 50 кВт.",
            "Мощность электросети 40–50 кВт.",
            "Мощность электросети от 50 кВт.",
            "Напряжение 380 В.",
            "Мощность 50 кВт в здании.",
            "У соседей мощность 50 кВт.",
        ):
            with self.subTest(description=description):
                parsed = preview_item({"description": description})
                self.assertIsNone(parsed["facts"].get("power_kw", {}).get("value"))
        parsed = preview_item({"electricity": "50 кВт"})
        self.assertEqual(parsed["facts"]["power_kw"]["value"], "50.00")
        self.assertNotIn("power_kw", preview_item({"electricity": "380 В"})["facts"])
        negative = preview_item({"description": "Не подключена вода. Не установлен кондиционер."})
        self.assertFalse(negative["facts"]["water_supply"]["boolean"])
        self.assertFalse(negative["facts"]["air_conditioning"]["boolean"])

    def test_all_six_listing_categories_and_eight_sources_import_idempotently(self):
        for source in SOURCES:
            for index, category in enumerate(CATEGORY_NAMES, 1):
                with self.subTest(source=source, category=category):
                    identifier = f"{source}-{index}"
                    raw = {
                        **LISTING, "source": source, "source_id": identifier,
                        "url": f"https://example.invalid/fixture/{identifier}",
                        "title": f"ДЕМО {source} {category}",
                        "commercial_types": [category], "area_total": 60,
                        "description": COMPLETE_DESCRIPTION, "entrance_type": "Отдельный",
                        "price": 12000, "price_unit": "за м²", "price_period": "в год",
                        "deposit": "за 1 месяц", "commission": "Без комиссии",
                    }
                    item = preview_item(raw)
                    first = import_listings(self.agency.pk, self.user, [item])[0]
                    second = import_listings(self.agency.pk, self.user, [item])[0]
                    self.assertEqual(first["premises"].pk, second["premises"].pk)
                    self.assertEqual(second["publication"].versions.count(), 1)
                    self.assertEqual(second["premises"].listing.categories, [category])
                    self.assertEqual(second["premises"].listing.title, raw["title"])
                    self.assertEqual(Decimal(economics(second["premises"])["base"]), Decimal("60000"))
                    self.assertEqual(Decimal(economics(second["premises"])["rental_payment"]), Decimal("120000"))
                    self.assertFalse(second["premises"].observations.exclude(status="unverified").exists())

    def test_all_supported_price_bases_and_vat_states(self):
        for price, unit, period in (
            (120000, "", "в месяц"), (1440000, "", "в год"),
            (2000, "за м²", "в месяц"), (24000, "за м²", "в год"),
        ):
            with self.subTest(unit=unit, period=period):
                item = self.item("price-basis", price=price, price_unit=unit, price_period=period, area_total=60)
                p = import_listings(self.agency.pk, self.user, [item])[0]["premises"]
                self.assertEqual(Decimal(economics(p)["base"]), Decimal("120000"))
        p = self.candidate("vat")
        p.rent, p.rate, p.operating, p.utilities, p.other_monthly = Decimal(100000), None, 0, 0, 0
        for mode, expected, complete in (("included", "100000.00", True), ("excluded", "120000.00", True), ("unknown", "100000.00", False)):
            p.vat_mode, p.vat_rate = mode, Decimal(20)
            costs = economics(p)
            self.assertEqual(costs["monthly_total"], expected)
            self.assertEqual(costs["complete"], complete)

    def test_explicit_operation_fields_and_conflicting_schedule(self):
        p = self.candidate(
            description="Мощность 50 кВт. Свободный вход для клиентов. "
                        "Разгрузка через служебный вход. Разрешена работа ежедневно с 08:00 до 22:00.",
        )
        req = self.profile("office.internal")
        for code, expected, status in (
            ("visitor_entry", "open", "pass"),
            ("visitor_entry", "staff", "blocker"),
            ("unloading_methods", ["service"], "pass"),
            ("unloading_methods", ["dock"], "blocker"),
            ("operating_schedule", {"mode": "weekly", "intervals": [[day, 540, 1200] for day in range(7)]}, "pass"),
            ("operating_schedule", {"mode": "always"}, "blocker"),
        ):
            characteristic = Characteristic.objects.get(code=code)
            rule = Requirement(
                characteristic=characteristic, request=req, name=characteristic.label,
                operator="eq", structured_value=expected, priority="required",
            )
            self.assertEqual(check_requirement(rule, p, preliminary=True)["status"], status)
        parsed = preview_item({"description": "Разрешена работа ежедневно с 08:00 до 22:00. Разрешена работа ежедневно с 09:00 до 21:00."})
        self.assertTrue(parsed["facts"]["operating_schedule"]["conflicting"])
        for text in ("Возможно сделать свободный вход.", "Можно разгружаться через док.", "Доступ с 08:00 до 22:00."):
            self.assertFalse(preview_item({"description": text})["facts"].get("operating_schedule"))

    def test_valueless_conflict_cannot_be_hidden_by_another_listing(self):
        p = self.candidate(description="Мощность 50 кВт.")
        req = self.profile("office.internal")
        power = Characteristic.objects.get(code="power_kw")
        conflict = Observation.objects.create(
            premises=p, characteristic=power, name=power.label, unit=power.unit,
            status="conflict", source_type="listing", source="Другой источник, диапазон",
            observed_on=timezone.localdate(), author=self.user,
        )
        rule = req.requirements.get(characteristic=power)
        self.assertEqual(check_requirement(rule, p, preliminary=True)["status"], "clarify")
        conflict.superseded = True
        conflict.save()
        self.assertEqual(check_requirement(rule, p, preliminary=True)["status"], "pass")

    def test_financial_formulas_and_entry_payments(self):
        req = self.profile("office.internal")
        req.start_budget = 200000
        req.financial_plan = {"revenue": "500000", "average": "500", "variable": "200",
                              "fixed": "100000", "target_profit": "25000", "working_days": 25}
        req.save()
        p = self.candidate(price=50000)
        p.operating, p.utilities, p.other_monthly = 5000, 3000, 2000
        p.vat_mode, p.vat_rate, p.deposit, p.commission = "excluded", 20, 50000, 10000
        p.save()
        p.refresh_from_db()
        link = RequestPremises.objects.create(
            request=req, premises=p, adaptation=20000, equipment=30000,
            initial_stock=15000, other_once=5000, cash_reserve=40000,
        )
        costs = economics(p, req, context=link)
        self.assertEqual(costs["monthly_total"], "70000.00")
        self.assertEqual(costs["rental_payment"], "100000.00")
        self.assertEqual(costs["allowed_rent"], "75000.00")
        values = financial_metrics(req, p, link, costs)
        self.assertEqual((values["break_even"], values["daily_break_even"]), (567, 23))
        self.assertEqual(values["opening"], Decimal("170000"))
        self.assertEqual(values["profit_rent"], Decimal("137500.00"))
        self.assertEqual(values["occupancy_share"], Decimal("14.00"))
        self.assertEqual([row["profit"] for row in values["scenarios"]], [Decimal("130000"), Decimal("100000"), Decimal("70000")])
        p.utilities = None
        costs = economics(p, req, context=link)
        self.assertFalse(costs["complete"])
        self.assertIsNone(financial_metrics(req, p, link, costs)["break_even"])
        p.utilities = 0
        req.financial_plan["variable"] = "500"
        values = financial_metrics(req, p, link, economics(p, req, context=link))
        self.assertIsNone(values["break_even"])

    def test_budget_counter_includes_objects_with_technical_questions(self):
        req = self.profile("food.bakery")
        req.budget = 215000
        req.save()
        p = self.candidate(price=320000, description="Мощность 50 кВт.")
        page = self.client.get(reverse("analysis", args=[req.pk]))
        self.assertEqual(page.context["excluded_count"], 1)
        self.assertEqual(page.context["recommendation_counts"]["excluded"], 1)
        self.assertEqual(page.context["top"], [])
        self.assertContains(page, "Показать исключённые (1)")

    def test_recommendation_selected_comparison_and_pdfs_use_same_power(self):
        req = self.profile("office.internal")
        p = self.candidate(description="Мощность электросети 50 кВт.", commercial_types=["office"])
        rule = req.requirements.get(characteristic__code="power_kw")
        rule.minimum = 40
        rule.save()
        RequestPremises.objects.create(request=req, premises=p)
        ev = evaluate(p, self.user, req)
        self.assertEqual(next(row for row in ev.result["rows"] if row["code"] == "power_kw")["status"], "pass")
        self.assertEqual(rank_premises(req)[0][0]["status"], "pass")
        page = self.client.get(reverse("analysis", args=[req.pk]))
        self.assertEqual([card["p"].pk for card in page.context["top"]], [p.pk])
        self.assertEqual(self.client.get(reverse("compare", args=[req.pk])).status_code, 200)
        for kind in ("client_short", "broker_detailed"):
            report = issue_report(req, [p], "", self.user, uuid4(), report_type=kind)
            self.assertTrue(bytes(report.pdf).startswith(b"%PDF"))
            text = "\n".join(page.extract_text() for page in PdfReader(BytesIO(bytes(report.pdf))).pages)
            self.assertNotIn("Нет актуального подтверждённого значения для помещения.", text)
        p.version += 1
        p.save()
        self.assertIsNone(current_evaluation(p, req))
