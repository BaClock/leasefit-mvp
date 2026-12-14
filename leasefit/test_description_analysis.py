from copy import deepcopy
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase, SimpleTestCase
from django.utils import timezone

from .description_analysis import VERSION, extract
from .description_reparse import analyze, apply_item, plan
from .listing_catalog import import_listings
from .metrapi import preview_item
from .models import Agency, Membership, Observation, DescriptionReparseJob, ListingPublicationVersion
from .services import check_requirement

MANDATORY = "Помещение свободного назначения в цоколе. Площадь 44 кв.м. Отдельный вход. Доступ 24.7. Санузел. Эл. мощности 8кВт."


class ExtractionRulesTests(SimpleTestCase):
    def test_required_example_and_no_inferred_utilities_or_working_hours(self):
        item = preview_item({"description": MANDATORY})
        self.assertEqual((item["area"], item["floor"], item["power"]), ("44.00", "цоколь", "8.00"))
        for code in ("separate_entrance", "access_24h", "restroom"):
            self.assertIs(item["facts"][code]["boolean"], True)
        for code in ("water_supply", "sewerage", "operating_schedule"):
            self.assertNotIn(code, item["facts"])
        self.assertIsNone(item["operating"])

    def test_power_scope_ranges_and_upgrade(self):
        for text in ("Мощность можно увеличить до 50 кВт", "Напряжение 380В. Три фазы.", "Мощность здания 100 кВт"):
            with self.subTest(text=text):
                self.assertNotIn("power_kw", extract(text)["facts"])
        for text in ("Мощность 40–50 кВт", "Мощность от 40 кВт", "Мощность 8 кВт. Мощность 15 кВт"):
            with self.subTest(text=text):
                self.assertTrue(extract(text)["facts"]["power_kw"]["conflicting"])
                self.assertNotIn("value", extract(text)["facts"]["power_kw"])
        result = extract("Мощность 8 кВт, увеличение до 50 кВт")
        self.assertEqual(result["facts"]["power_kw"]["value"], "8.00")
        self.assertEqual(result["notes"][0]["value"], "50.00")

    def test_block_area_and_whole_building(self):
        result = extract("Площадь здания 830 м². Возможно деление.")
        self.assertNotIn("area_sqm", result["facts"])
        self.assertEqual(result["notes"][0]["value"], "830.00")
        result = extract("Склад 830 м², возможна аренда частями")
        self.assertTrue(result["facts"]["area_sqm"]["conflicting"])
        self.assertEqual(extract("Сдается блок 44 м²")["facts"]["area_sqm"]["value"], "44.00")

    def test_cm_floor_and_no_suitability_guess(self):
        self.assertEqual(extract("Высота потолков 300см")["facts"]["ceiling_height_m"]["value"], "3.00")
        self.assertEqual(extract("В подвале")["facts"]["floor"]["text"], "подвал")
        self.assertEqual(extract("На первом этаже")["facts"]["floor"]["text"], "1")
        self.assertEqual(extract("Подойдет под ПВЗ")["facts"], {})

    def test_boolean_negation_possibility_and_conflict(self):
        result = extract("Вентиляции нет. Можно установить вентиляцию. Вода есть. Воды нет.")
        self.assertIs(result["facts"]["ventilation"]["boolean"], False)
        self.assertTrue(result["facts"]["water_supply"]["conflicting"])
        self.assertEqual(len(result["facts"]["water_supply"]["extraction"]["fragments"]), 2)

    def test_access_hours_case_does_not_create_a_source_conflict(self):
        result = extract("Доступ с 09:00 до 18:00.")
        self.assertFalse(result["facts"]["listing_access_hours"].get("conflicting", False))
        self.assertEqual(result["facts"]["listing_access_hours"]["text"], "доступ с 09:00 до 18:00")
        self.assertNotIn("operating_schedule", result["facts"])

    def test_financial_units_and_no_inferred_zero(self):
        item = preview_item({"description": "Ставка 12000 руб/м² в год. Залог 2 месяца. Коммунальные платежи оплачиваются отдельно. Эксплуатационные платежи включены в аренду."})
        self.assertEqual(item["rate"], "1000.00")
        self.assertEqual(item["deposit_months"], "2.00")
        self.assertIsNone(item["utilities"])
        self.assertEqual(item["operating"], "0.00")
        self.assertIsNone(preview_item({"description": "Без комиссии"})["deposit"])
        self.assertEqual(preview_item({"description": "Без залога"})["deposit"], "0.00")

    def test_financial_ranges_and_conflicting_inclusion_are_not_exact(self):
        result = extract("Аренда от 50000 руб в месяц. Коммунальные платежи включены в аренду. Коммунальные платежи оплачиваются отдельно.")
        self.assertTrue(result["card"]["rent"]["conflicting"])
        self.assertTrue(result["card"]["utilities"]["conflicting"])
        self.assertIsNone(result["card"]["utilities"]["value"])
        self.assertEqual(extract("Коммунальные платежи оплачиваются отдельно 5000 руб в месяц")["card"]["utilities"]["value"], "5000.00")

    def test_reanalysis_keeps_structured_finance_in_a_conflict(self):
        item = preview_item({"price": 50000, "price_period": "в месяц", "description": "Аренда 60000 руб в месяц"})
        for _ in range(2):
            item = analyze(item)
            self.assertEqual(item["rent"], "50000.00")
            self.assertEqual(item["description_analysis"]["card"]["rent"]["value"], "60000.00")


class ReparseTests(TestCase):
    def setUp(self):
        self.agency = Agency.objects.create(name="Offline")
        self.user = User.objects.create_user("offline")
        Membership.objects.create(user=self.user, agency=self.agency, role="manager")
        self.item = preview_item({"source": "avito", "source_id": "991", "url": "https://avito.ru/991", "address": "Тест", "description": MANDATORY})
        row = import_listings(self.agency.pk, self.user, [self.item])[0]
        self.pub, self.p = row["publication"], row["premises"]

    def legacy(self):
        # Old extraction missed power/access; original source dates stay fixed.
        snapshot = deepcopy(self.pub.snapshot)
        for code in ("power_kw", "access_24h"):
            snapshot["facts"].pop(code, None)
        snapshot.pop("description_analysis", None)
        snapshot.pop("structured_facts", None)
        self.pub.snapshot = snapshot
        self.pub.save(update_fields=["snapshot"])
        self.p.observations.filter(characteristic__code__in=["power_kw", "access_24h"]).delete()

    def test_unchanged_sources_do_not_fill_ledger(self):
        call_command("reparse_listing_descriptions",apply=True,stdout=StringIO())
        from .models import DescriptionReparseItem
        count=DescriptionReparseItem.objects.count()
        call_command("reparse_listing_descriptions",dry_run=True,changes_only=True,stdout=StringIO())
        self.assertEqual(DescriptionReparseItem.objects.count(),count)
        self.assertEqual(DescriptionReparseJob.objects.get(apply=False).filters["inspected"],1)

    def test_promote_preview_once(self):
        from django.core.management.base import CommandError
        self.legacy()
        call_command("reparse_listing_descriptions",dry_run=True,stdout=StringIO())
        job=DescriptionReparseJob.objects.get()
        args=dict(apply=True,from_preview=str(job.pk),stdout=StringIO())
        call_command("reparse_listing_descriptions",**args)
        self.assertEqual(job.items.get().status,"applied")
        self.assertTrue(self.p.observations.filter(characteristic__code="power_kw",superseded=False).exists())
        with self.assertRaises(CommandError):
            call_command("reparse_listing_descriptions",**args)
        self.assertEqual(DescriptionReparseJob.objects.count(),1)

    def test_dry_run_changes_only_job_ledger_and_no_network(self):
        self.legacy()
        before = list(self.p.observations.values())
        checked, version = self.pub.checked_at, self.p.version
        with patch("leasefit.metrapi.HTTPSConnection", side_effect=AssertionError("network")):
            call_command("reparse_listing_descriptions", dry_run=True, stdout=StringIO())
        self.p.refresh_from_db()
        self.pub.refresh_from_db()
        self.assertEqual(before, list(self.p.observations.values()))
        self.assertEqual((self.p.version, self.pub.checked_at), (version, checked))
        self.assertTrue(DescriptionReparseJob.objects.get().items.get().changes)

    def test_apply_idempotency_preserves_source_versions_and_history(self):
        self.legacy()
        history = list(ListingPublicationVersion.objects.values())
        checked = self.pub.checked_at
        call_command("reparse_listing_descriptions", apply=True, stdout=StringIO())
        self.p.refresh_from_db()
        old_version, count = self.p.version, self.p.observations.count()
        observation = self.p.observations.get(characteristic__code="power_kw", superseded=False)
        self.assertEqual(observation.provenance["version"], VERSION)
        self.assertEqual(observation.provenance["publication_id"], self.pub.pk)
        self.assertIn("Эл. мощности 8кВт", observation.provenance["fragments"])
        call_command("reparse_listing_descriptions", apply=True, stdout=StringIO())
        self.p.refresh_from_db()
        self.pub.refresh_from_db()
        self.assertEqual((self.p.version, self.p.observations.count()), (old_version, count))
        self.assertEqual(self.pub.checked_at, checked)
        self.assertEqual(list(ListingPublicationVersion.objects.values()), history)

    def test_concurrent_card_change_is_not_overwritten(self):
        self.legacy()
        job = DescriptionReparseJob.objects.create(apply=True, extractor_version=VERSION)
        item = plan(job, self.pub)
        item.save()
        self.p.version += 1
        self.p.save(update_fields=["version"])
        self.assertEqual(apply_item(item.pk).status, "conflict")
        self.assertFalse(self.p.observations.filter(characteristic__code="power_kw").exists())

    def test_concurrent_source_check_is_not_overwritten(self):
        job = DescriptionReparseJob.objects.create(apply=True, extractor_version=VERSION)
        item = plan(job, self.pub)
        item.save()
        self.pub.checked_at = timezone.now()
        self.pub.save(update_fields=["checked_at"])
        self.assertEqual(apply_item(item.pk).status, "conflict")

    def test_ledger_does_not_prevent_deletion_and_retains_original_id(self):
        job = DescriptionReparseJob.objects.create(apply=True, extractor_version=VERSION)
        item = plan(job, self.pub)
        item.save()
        original_id = self.pub.pk
        self.p.delete()
        item.refresh_from_db()
        self.assertIsNone(item.publication_id)
        self.assertEqual(item.source_publication_id, original_id)
        self.assertEqual(apply_item(item.pk).status, "missing")

    def test_manual_observation_and_card_edits_preserved(self):
        self.legacy()
        self.p.area = 70
        self.p.save(update_fields=["area"])
        c = self.p.observations.first().characteristic
        manual = Observation.objects.create(premises=self.p, characteristic=c, name=c.label,
            source_type="manual", source="Сотрудник", observed_on=timezone.localdate(),
            author=self.user, status="confirmed", confirmation="Проверено", value=99)
        call_command("reparse_listing_descriptions", apply=True, stdout=StringIO())
        self.p.refresh_from_db()
        manual.refresh_from_db()
        self.assertEqual(self.p.area, 70)
        self.assertFalse(manual.superseded)

    def test_resume_keeps_original_selection_and_does_not_repeat_applied_items(self):
        self.legacy()
        job = DescriptionReparseJob.objects.create(apply=True, extractor_version=VERSION, filters={"publication": self.pub.pk})
        item = plan(job, self.pub)
        item.save()
        call_command("reparse_listing_descriptions", resume=str(job.pk), stdout=StringIO())
        before = self.p.observations.count()
        call_command("reparse_listing_descriptions", resume=str(job.pk), stdout=StringIO())
        self.assertEqual(self.p.observations.count(), before)

    def test_interrupted_planning_resumes_frozen_selection(self):
        original_plan = plan
        count = 0
        def interrupted(job, publication):
            nonlocal count
            count += 1
            if count == 1:
                raise KeyboardInterrupt()
            return original_plan(job, publication)
        with patch("leasefit.management.commands.reparse_listing_descriptions.plan", side_effect=interrupted):
            call_command("reparse_listing_descriptions", dry_run=True, stdout=StringIO())
        job = DescriptionReparseJob.objects.get()
        self.assertEqual(job.status, "paused")
        self.assertEqual(job.filters["publication_ids"], [self.pub.pk])
        call_command("reparse_listing_descriptions", resume=str(job.pk), stdout=StringIO())
        self.assertEqual(job.items.get().status, "preview")

    def test_unchanged_api_refresh_after_analysis_does_not_create_source_version(self):
        from .listing_catalog import refresh_publication
        call_command("reparse_listing_descriptions", apply=True, stdout=StringIO())
        self.pub.refresh_from_db()
        before = self.pub.version
        self.assertFalse(refresh_publication(self.pub.pk, self.pub.checked_at, self.item, self.user))
        self.pub.refresh_from_db()
        self.assertEqual(self.pub.version, before)

    def test_unchanged_legacy_readings_do_not_duplicate_or_stale_card(self):
        self.p.observations.update(provenance={})
        self.pub.snapshot.pop("description_analysis", None)
        for fact in self.pub.snapshot["facts"].values():
            if fact.get("extraction"):
                fact["extraction"]["version"] = "4"
        self.pub.save(update_fields=["snapshot"])
        before_count, before_version = self.p.observations.count(), self.p.version
        call_command("reparse_listing_descriptions", apply=True, stdout=StringIO())
        self.p.refresh_from_db()
        self.assertEqual((self.p.observations.count(), self.p.version), (before_count, before_version))

    def test_history_shows_analysis_separately_from_api_versions(self):
        from django.urls import reverse
        self.legacy()
        call_command("reparse_listing_descriptions", apply=True, stdout=StringIO())
        self.client.force_login(self.user)
        page = self.client.get(reverse("publication_history", args=[self.p.pk, self.pub.pk]))
        self.assertContains(page, "Повторный анализ описания")
        self.assertContains(page, "Эл. мощности 8кВт")
        self.assertContains(page, "Версия 1")

    def test_required_example_fails_power_and_floor_requirements(self):
        from .models import Requirement, ClientRequest, Characteristic
        request = ClientRequest.objects.create(agency=self.agency, owner=self.user, title="15 кВт")
        req = Requirement.objects.create(request=request, characteristic=Characteristic.objects.get(code="power_kw"),
            name="Мощность", operator="gte", minimum=15, unit="кВт")
        result = check_requirement(req, self.p)
        self.assertEqual(result["status"], "blocker")
        self.assertIn("7", str(result))
        floor = Requirement.objects.create(request=request, characteristic=Characteristic.objects.get(code="floor"),
            name="Первый этаж", operator="eq", expected_text="1")
        self.assertEqual(check_requirement(floor, self.p)["status"], "blocker")
