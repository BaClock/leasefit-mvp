import json
from copy import deepcopy
from datetime import timedelta
from io import StringIO
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .metrapi import preview_item
from .listing_catalog import import_listings, refresh_publication
from .models import Agency, Membership, SemanticRun, SemanticSample, SemanticEvaluation, Observation, ListingPublicationVersion
from .semantic.schema import InvalidExtraction, validate, generation_schema
from .semantic.model_client import example, ModelUnavailable, chunks
from .semantic.adapter import project
from .semantic.queue import enqueue, process_one, model_metadata, apply
from .semantic.dataset import grouped_records, import_payload
from .semantic.evaluation import summarize, save_evaluation, current_approval


class ContractTests(SimpleTestCase):
    def facts(self, text, *rows):
        return validate({"facts": list(rows)}, text)

    def test_exact_quote_and_strict_shape(self):
        text = "Мощность 15 кВт"
        row = example("power_kw", 15, "кВт", text)
        self.assertEqual(self.facts(text, row)[0]["normalized_value"], "15")
        for bad in [{**row, "extra": True}, {**row, "value": 50}, {**row, "quote": "Нет такой цитаты"}, {**row, "value": True}]:
            with self.subTest(bad=bad), self.assertRaises(InvalidExtraction):
                self.facts(text, bad)
        with self.assertRaises(InvalidExtraction):
            validate('{"facts":[],"facts":[]}', text)
        with self.assertRaises(InvalidExtraction):
            validate('{"facts":[NaN]}', text)

    def test_generation_constrains_quotes_and_raw_numbers_without_assigning_semantics(self):
        text = "Аренда 50 000 ₽, залог 100 000 ₽"
        props = generation_schema(text)["properties"]["facts"]["items"]["properties"]
        self.assertIn(text, props["quote"]["enum"])
        self.assertNotIn("Аренда 50 ₽", props["quote"]["enum"])
        numbers = props["value"]["anyOf"][1]["enum"]
        self.assertIn(50000, numbers)
        self.assertIn(100000, numbers)
        self.assertNotIn(50, numbers)
        quotes = generation_schema("Санузел. Эл. мощности 8кВт.")["properties"]["facts"]["items"]["properties"]["quote"]["enum"]
        self.assertIn("Эл. мощности 8кВт", quotes)
        self.assertNotIn("Эл.", quotes)

    def test_omitted_unit_uses_explicit_governing_context_and_preserves_quote(self):
        text = "Мощность 8 кВт, можно увеличить до 50"
        row = self.facts(text, example("power_kw", 50, "кВт", "можно увеличить до 50", state="possible"))[0]
        self.assertEqual(row["quote"], "можно увеличить до 50")
        self.assertIn("8 кВт", row["context_quote"])
        self.assertEqual(text[row["start"]:row["end"]], row["quote"])

    @override_settings(SEMANTIC_MODEL_URL="http://local-model.invalid", SEMANTIC_MODEL_ID="test-model", SEMANTIC_SELECT_SUBJECTS=True)
    def test_model_retry_is_bounded_and_invalid_result_is_not_silently_fixed(self):
        from .semantic.model_client import infer
        def response(value):
            return BytesIO(json.dumps(value).encode())
        models = {"data": [{"id": "test-model"}]}
        wrong = example("power_kw", 50, "кВт", "Мощность 15 кВт")
        selection = {"choices": [{"finish_reason": "stop", "message": {"content": '{"codes":["power_kw"]}'}}]}
        envelope = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"facts": [wrong]})}}]}
        with patch("leasefit.semantic.model_client.urlopen", side_effect=[response(models), response(selection), response(envelope), response(envelope), response(envelope)]) as network:
            with self.assertRaises(InvalidExtraction):
                infer("Мощность 15 кВт")
            self.assertEqual(network.call_count, 5)

    @override_settings(SEMANTIC_MODEL_URL="http://local-model.invalid", SEMANTIC_MODEL_ID="test-model")
    def test_mismatched_runtime_model_never_receives_advertisement(self):
        from .semantic.model_client import infer
        with patch("leasefit.semantic.model_client.urlopen", return_value=BytesIO(b'{"data":[{"id":"other-model"}]}')) as network:
            with self.assertRaises(ModelUnavailable):
                infer("Мощность 15 кВт")
            self.assertEqual(network.call_count, 1)

    def test_scope_and_modality_cannot_be_projected_as_current_measurement(self):
        for text, value in [("Возможно подключение мощности 50 кВт", 50), ("Планируемая мощность 40 кВт", 40),
                ("Мощности 15 кВт нет", 15), ("Мощность здания 100 кВт", 100)]:
            with self.subTest(text=text), self.assertRaises(InvalidExtraction):
                self.facts(text, example("power_kw", value, "кВт", text))

    def test_units_ranges_and_grounding(self):
        result = self.facts("Высота потолков 300 см", example("ceiling_height_m", 300, "см", "Высота потолков 300 см"))
        self.assertEqual(result[0]["normalized_value"], "3")
        for value in (20, 35):
            with self.assertRaises(InvalidExtraction):
                self.facts("Мощность от 20 до 35 кВт", example("power_kw", value, "кВт", "Мощность от 20 до 35 кВт"))
        interval = {"min": 20, "max": 35, "qualifier": "range"}
        result = self.facts("Мощность от 20 до 35 кВт", example("power_kw", interval, "кВт", "Мощность от 20 до 35 кВт"))
        self.assertEqual(result[0]["normalized_value"]["max"], "35")
        with self.assertRaises(InvalidExtraction):
            self.facts("Напряжение 380 В", example("power_kw", 380, "В", "Напряжение 380 В"))
        gate = self.facts("Высота ворот 500 см", example("gate_height", 500, "см", "Высота ворот 500 см"))[0]
        self.assertEqual((gate["normalized_value"], gate["normalized_unit"]), ("5", "м"))
        load = self.facts("Нагрузка на пол 500 кг/м²", example("floor_load", 500, "кг/м²", "Нагрузка на пол 500 кг/м²"))[0]
        self.assertEqual((load["normalized_value"], load["normalized_unit"]), ("0.5", "т/м²"))

    def test_restroom_not_utilities_and_boolean_negation(self):
        for code in ("water_supply", "sewerage"):
            with self.assertRaises(InvalidExtraction):
                self.facts("Санузел", example(code, True, "", "Санузел"))
        with self.assertRaises(InvalidExtraction):
            self.facts("Вытяжки нет", example("separate_exhaust", True, "", "Вытяжки нет"))
        with self.assertRaises(InvalidExtraction):
            self.facts("Это не подвал", example("first_line", False, "", "Это не подвал", state="negated"))
        self.assertIs(self.facts("Помещение на первой линии", example("first_line", True, "", "Помещение на первой линии"))[0]["normalized_value"], True)
        for row in [example("access_24h", True, "", "Круглосуточная охрана"),
                    example("use_restrictions", "офисное здание", "", "Офисное здание"),
                    example("business_opinion", "офис", "", "Сдаётся офис")]:
            with self.subTest(code=row["code"]), self.assertRaises(InvalidExtraction):
                self.facts(row["quote"], row)

    def test_financial_types_thousands_combined_and_inclusion(self):
        self.assertEqual(self.facts("Коммунальные 5 тыс. руб. в месяц", example("utilities", 5, "тыс. руб.",
            "Коммунальные 5 тыс. руб. в месяц", period="month", basis="total"))[0]["normalized_value"], "5000")
        self.assertEqual(self.facts("Эксплуатация включена в аренду", example("operating", 0, "₽",
            "Эксплуатация включена в аренду", period="month", basis="total"))[0]["normalized_value"], "0")
        with self.assertRaises(InvalidExtraction):
            self.facts("Коммунальные отдельно", example("utilities", 0, "₽", "Коммунальные отдельно"))
        with self.assertRaises(InvalidExtraction):
            self.facts("Эксплуатация включена в аренду", example("operating", True, "", "Эксплуатация включена в аренду"))

    def test_chunk_positions_keep_exact_source_span(self):
        text = "Начало. " + "Мощность 15 кВт. " * 400
        self.assertGreater(len(list(chunks(text))), 1)
        for offset, chunk in chunks(text):
            row = self.facts(chunk, example("power_kw", 15, "кВт", "Мощность 15 кВт"))[0]
            self.assertEqual(text[row["start"] + offset:row["end"] + offset], row["quote"])

    def test_adapter_keeps_possible_building_and_range_out_of_scalar_value(self):
        text = "Мощность 8 кВт, можно увеличить до 50 кВт. Мощность здания 100 кВт"
        rows = self.facts(text, example("power_kw", 8, "кВт", "Мощность 8 кВт"),
            example("power_kw", 50, "кВт", "можно увеличить до 50 кВт", state="possible"),
            example("power_kw", 100, "кВт", "Мощность здания 100 кВт", scope="building"))
        result = project({"description": text, "facts": {}, "structured_facts": {}, "structured_commercial": {}}, rows, {"key": "test"})
        self.assertEqual(result["facts"]["power_kw"]["value"], "8")
        self.assertEqual(len(result["description_analysis"]["notes"]), 2)

    def test_api_conflict_and_no_duplicate_combined_fee(self):
        text = "Мощность 50 кВт. Коммунальные и эксплуатационные вместе 5 000 ₽/мес."
        rows = self.facts(text, example("power_kw", 50, "кВт", "Мощность 50 кВт"), example("combined_payment", 5000,
            "₽", "Коммунальные и эксплуатационные вместе 5 000 ₽/мес.", period="month", basis="total", services=["utilities", "operating"]))
        result = project({"description": text, "facts": {}, "structured_facts": {"power_kw": {"value": "30"}}, "structured_commercial": {}}, rows, {"key": "test"})
        self.assertTrue(result["facts"]["power_kw"]["conflicting"])
        self.assertIsNone(result["utilities"])
        self.assertIsNone(result["operating"])
        self.assertEqual(result["description_analysis"]["notes"][0]["normalized_value"], "5000")

    def test_financial_math_stays_out_of_model_and_deposit_not_monthly(self):
        text = "Ставка 12 000 ₽/м² в год. Залог за два месяца. Коммунальные 5 000 ₽/мес."
        rows = self.facts(text, example("rent", 12000, "₽", "Ставка 12 000 ₽/м² в год", period="year", basis="per_sqm"),
            example("deposit", 2, "месяц", "Залог за два месяца", period="once", basis="rent_months"),
            example("utilities", 5000, "₽", "Коммунальные 5 000 ₽/мес.", period="month", basis="total"))
        result = project({"description": text, "facts": {}, "structured_facts": {}, "structured_commercial": {}}, rows, {"key": "test"})
        self.assertEqual(result["rate"], "1000.00")
        self.assertEqual(result["deposit_months"], "2")
        self.assertIsNone(result["deposit"])
        self.assertEqual(result["utilities"], "5000")


@override_settings(SEMANTIC_ENABLED=True)
class QueueTests(TestCase):
    def setUp(self):
        self.agency = Agency.objects.create(name="Semantic test")
        self.user = User.objects.create_user("semantic-test", is_staff=True)
        Membership.objects.create(user=self.user, agency=self.agency, role="manager")
        self.text = "Мощность 15 кВт"
        self.item = preview_item({"source": "avito", "source_id": "67890", "url": "https://avito.ru/67890", "address": "Test", "description": self.text})
        row = import_listings(self.agency.pk, self.user, [self.item])[0]
        self.pub, self.p = row["publication"], row["premises"]
        self.fact = validate({"facts": [example("power_kw", 15, "кВт", self.text)]}, self.text)[0]

    def ready(self):
        with patch("leasefit.semantic.queue.infer", return_value=[self.fact]):
            return process_one()

    def test_import_deduplicates_task_for_same_snapshot(self):
        self.assertEqual(SemanticRun.objects.count(), 1)
        enqueue(self.pub)
        self.assertEqual(SemanticRun.objects.count(), 1)

    def test_shadow_preserves_source_card_observations_and_history(self):
        original = deepcopy(self.pub.snapshot)
        observations = list(self.p.observations.values())
        versions = list(ListingPublicationVersion.objects.values())
        run = self.ready()
        self.pub.refresh_from_db()
        self.p.refresh_from_db()
        self.assertEqual(run.status, "ready")
        self.assertEqual(self.pub.snapshot, original)
        self.assertEqual(list(self.p.observations.values()), observations)
        self.assertEqual(list(ListingPublicationVersion.objects.values()), versions)
        self.assertEqual(run.facts[0]["publication_version"], self.pub.version)

    def test_unavailable_model_keeps_saved_ad_and_retries(self):
        with patch("leasefit.semantic.queue.infer", side_effect=ModelUnavailable("Unavailable")):
            run = process_one()
        self.assertEqual(run.status, "retry")
        self.assertGreater(run.available_at, timezone.now())
        self.assertTrue(self.pub.pk)
        self.assertEqual(run.facts, [])

    def test_invalid_result_never_projects_partial_facts(self):
        with patch("leasefit.semantic.queue.infer", side_effect=InvalidExtraction("Bad quote")):
            run = process_one()
        self.assertEqual(run.status, "invalid")
        self.assertEqual(run.after, {})

    def test_expired_running_task_is_recovered(self):
        SemanticRun.objects.update(status="running", lease_until=timezone.now() - timedelta(seconds=1), claim=None)
        self.assertEqual(self.ready().status, "ready")
        self.assertEqual(SemanticRun.objects.get().attempts, 1)

    def test_concurrent_card_change_marks_result_stale(self):
        def inference(_):
            self.p.version += 1
            self.p.save(update_fields=["version"])
            return [self.fact]
        with patch("leasefit.semantic.queue.infer", side_effect=inference):
            self.assertEqual(process_one().status, "stale")

    def test_parallel_source_check_marks_result_stale(self):
        def inference(_):
            self.pub.checked_at = timezone.now()
            self.pub.save(update_fields=["checked_at"])
            return [self.fact]
        with patch("leasefit.semantic.queue.infer", side_effect=inference):
            self.assertEqual(process_one().status, "stale")

    def test_apply_default_gate_and_missing_manual_review(self):
        run = self.ready()
        with self.assertRaises(PermissionError):
            apply(run.pk, self.user)
        with override_settings(SEMANTIC_ALLOW_APPLY=True), patch("leasefit.semantic.evaluation.current_approval", return_value=True):
            with self.assertRaises(PermissionError):
                apply(run.pk, self.user)

    @override_settings(SEMANTIC_ALLOW_APPLY=True)
    def test_application_uses_existing_history_policy_preserves_manual_and_dates(self):
        run = self.ready()
        run.reviewed_by, run.reviewed_at = self.user, timezone.now()
        run.save(update_fields=["reviewed_by", "reviewed_at"])
        characteristic = self.p.observations.get(characteristic__code="power_kw").characteristic
        manual = Observation.objects.create(premises=self.p, characteristic=characteristic, author=self.user,
            name="Мощность", value=30, source_type="manual", source="Сотрудник", status="confirmed", confirmation="Ручная проверка", observed_on=timezone.localdate())
        checked, due, source_version = self.pub.checked_at, self.pub.next_check_at, self.pub.version
        versions = list(ListingPublicationVersion.objects.values())
        with patch("leasefit.semantic.evaluation.current_approval", return_value=True):
            result = apply(run.pk, self.user)
            count = self.p.observations.count()
            self.assertEqual(apply(run.pk, self.user).pk, result.pk)
        self.pub.refresh_from_db()
        manual.refresh_from_db()
        self.assertEqual(result.status, "applied")
        self.assertFalse(manual.superseded)
        self.assertEqual(self.p.observations.count(), count)
        self.assertEqual((checked, due, source_version), (self.pub.checked_at, self.pub.next_check_at, self.pub.version))
        self.assertEqual(list(ListingPublicationVersion.objects.values()), versions)

    def test_ui_tenant_isolation_and_review_cannot_enable_apply(self):
        run = self.ready()
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("semantic_detail", args=[run.pk])), "Разбор объявления")
        other = Agency.objects.create(name="Other")
        stranger = User.objects.create_user("stranger")
        Membership.objects.create(user=stranger, agency=other, role="manager")
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(reverse("semantic_detail", args=[run.pk])).status_code, 404)

    @override_settings(SEMANTIC_ALLOW_APPLY=True)
    def test_rollback_restores_snapshot_and_keeps_history(self):
        from .semantic.queue import rollback
        run = self.ready()
        before = deepcopy(self.pub.snapshot)
        run.reviewed_by, run.reviewed_at = self.user, timezone.now()
        run.save(update_fields=["reviewed_by", "reviewed_at"])
        with patch("leasefit.semantic.evaluation.current_approval", return_value=True):
            apply(run.pk, self.user)
        rolled = rollback(run.pk, self.user)
        self.pub.refresh_from_db()
        self.assertEqual(rolled.status, "rolled_back")
        self.assertEqual(self.pub.snapshot, before)
        self.assertEqual(rollback(run.pk, self.user).status, "rolled_back")
        self.assertEqual(self.pub.versions.count(), 1)

    def test_annotation_requires_staff_manual_confirmation_and_preserves_versions(self):
        from .models import SemanticAnnotation
        row = SemanticSample.objects.create(key="a" * 64, group="g" * 64, split="train", text=self.text)
        self.client.force_login(self.user)
        url = reverse("semantic_sample", args=[row.pk])
        gold = json.dumps({"facts": [example("power_kw", 15, "кВт", self.text)]})
        self.client.post(url, {"version": "0", "gold": gold})
        row.refresh_from_db()
        self.assertIsNone(row.reviewed_at)
        self.client.post(url, {"version": "0", "gold": gold, "confirm": "yes"})
        row.refresh_from_db()
        self.assertEqual(row.label_version, 1)
        self.assertEqual(SemanticAnnotation.objects.get().gold, row.gold)
        self.client.post(url, {"version": "0", "gold": '{"facts":[]}', "confirm": "yes"})
        row.refresh_from_db()
        self.assertEqual(row.label_version, 1)


@override_settings(SEMANTIC_ENABLED=True, SEMANTIC_ALLOW_APPLY=True)
class SemanticConsumerTests(TestCase):
    from .test_business_fit import BusinessFitTests as helpers
    setUp = helpers.setUp
    profile = helpers.profile
    candidate = helpers.candidate
    assessment = helpers.assessment
    item = helpers.item

    def test_conflicting_combined_charge_is_not_counted_as_two_confirmed_expenses(self):
        from .services import economics
        from decimal import Decimal
        p = self.candidate()
        p.utilities = p.operating = Decimal(5000)
        p.listing_conflicts = [{"key": field} for field in ("utilities", "operating")]
        p.commercial_status = "unverified"
        costs = economics(p)
        self.assertFalse(costs["complete"])
        self.assertEqual(Decimal(costs["monthly_total"]), p.rent)
        self.assertIsNone(costs["allowed_rent"])
        p.commercial_status = "confirmed"  # explicit employee decision retains priority
        self.assertEqual(Decimal(economics(p)["monthly_total"]), p.rent + Decimal(10000))

    def test_new_shared_fact_updates_catalog_comparison_and_report_and_stales_old_evaluation(self):
        from .models import Characteristic, RequestPremises, Report
        from .services import evaluate, report_snapshot, compare_rows
        req = self.profile("pickup.standard")
        rule = req.requirements.get(characteristic__code="power_kw")
        rule.minimum = 40
        rule.save(update_fields=["minimum"])
        p = self.candidate(description="Мощность 50 кВт.")
        pub = p.publications.get()
        # Reproduce a legacy missed extraction, keeping the original description.
        pub.snapshot["facts"].pop("power_kw", None)
        pub.snapshot["structured_facts"].pop("power_kw", None)
        pub.snapshot["description_analysis"]["facts"].pop("power_kw", None)
        pub.save(update_fields=["snapshot"])
        p.observations.filter(characteristic__code="power_kw").update(superseded=True)
        RequestPremises.objects.create(request=req, premises=p)
        old = evaluate(p, self.user, req)
        historical = Report.objects.create(request=req, version=1, snapshot={"frozen": True},
            pdf=b"preserved historical bytes", fingerprint="old-pdf", author=self.user)
        SemanticRun.objects.update(status="stale")
        pub.premises = p
        run = enqueue(pub)
        fact = validate({"facts": [example("power_kw", 50, "кВт", "Мощность 50 кВт")]}, pub.snapshot["description"])[0]
        with patch("leasefit.semantic.queue.infer", return_value=[fact]):
            self.assertEqual(process_one().pk, run.pk)
        run.refresh_from_db()
        run.reviewed_by, run.reviewed_at = self.user, timezone.now()
        run.save(update_fields=["reviewed_by", "reviewed_at"])
        with patch("leasefit.semantic.evaluation.current_approval", return_value=True):
            self.assertEqual(apply(run.pk, self.user).status, "applied")
        p.refresh_from_db()
        old.refresh_from_db()
        self.assertFalse(old.current)
        assessed = self.assessment(req, p)
        self.assertEqual(next(row for row in assessed["rows"] if row.get("requirement_id") == rule.pk)["status"], "pass")
        self.assertEqual(assessed["rating"]["group"], "recommended")
        evaluate(p, self.user, req)
        comparison = compare_rows([p], request_obj=req)
        self.assertIn("50", str(comparison))
        snapshot = report_snapshot(req, [p], "")
        self.assertEqual(next(row for row in snapshot["objects"][0]["rows"] if row.get("requirement_id") == rule.pk)["status"], "pass")
        historical.refresh_from_db()
        self.assertEqual(bytes(historical.pdf), b"preserved historical bytes")
        self.assertEqual(historical.snapshot, {"frozen": True})


class DatasetTests(TestCase):
    def test_sft_export_excludes_holdout_and_supplemental_source_fields(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from django.core.management import call_command
        from .semantic.dataset import record_review
        actor = User.objects.create_user("sft-reviewer", is_staff=True)
        for key, split, power in [("a", "train", 15), ("b", "holdout", 202)]:
            text = f"Мощность {power} кВт"
            sample = SemanticSample.objects.create(key=key * 64, group=key * 64, split=split, text=text,
                references=[{"fields": [{"code": "area_sqm", "value": 99999}]}])
            record_review(sample.pk, {"facts": [example("power_kw", power, "кВт", text)]}, actor, 0)
        with TemporaryDirectory() as temporary:
            target = Path(temporary) / "train.jsonl"
            call_command("semantic_corpus", export_train=str(target), stdout=StringIO())
            rows = [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["messages"][1]["content"], "Мощность 15 кВт")
            self.assertNotIn("99999", json.dumps(rows))
            self.assertNotIn("human_review", rows[0]["messages"][2]["content"])
            manifest = json.loads(target.with_suffix(".jsonl.manifest.json").read_text(encoding="utf-8"))
            self.assertFalse(manifest["holdout_included"])
            self.assertFalse(manifest["source_supplements_included"])

    def test_supplement_is_separate_idempotent_and_exposes_a_source_conflict(self):
        from .semantic.source_notes import attach_source_note, display_notes
        row = SemanticSample.objects.create(key="d" * 64, group="g" * 64, split="train", text="Отдельный вход")
        row.gold = validate({"facts": [example("separate_entrance", True, "", row.text)]}, row.text)
        row.save(update_fields=["gold"])
        original_gold = deepcopy(row.gold)
        actor = User.objects.create_user("source-reviewer", is_staff=True)
        fields = [{"code": "separate_entrance", "label": "Отдельный вход", "value": False,
            "unit": "", "scope": "premises", "raw": "Общий с улицы", "note": "Поле карточки"}]
        first = attach_source_note(row.pk, fields, "https://example.invalid/ad?session=discard", actor, "user-message")
        second = attach_source_note(row.pk, fields, "https://example.invalid/ad", actor, "user-message")
        self.assertEqual(first["id"], second["id"])
        row.refresh_from_db()
        self.assertEqual(len(row.references), 1)
        self.assertEqual(row.references[0]["url"], "https://example.invalid/ad")
        self.assertEqual(row.gold, original_gold)
        self.assertEqual(row.label_version, 0)
        self.assertEqual(len(display_notes(row)[0]["conflicts"]), 1)
        Membership.objects.create(user=actor, agency=Agency.objects.create(name="Review UI"), role="manager")
        self.client.force_login(actor)
        page = self.client.get(reverse("semantic_sample", args=[row.pk]))
        self.assertContains(page, "Дополнительные поля источника")
        self.assertContains(page, "Требует уточнения: Отдельный вход")
        with self.assertRaises(ValueError):
            attach_source_note(row.pk, fields, "https://example.invalid/ad", actor, "api-record", origin="api-snapshot")
        api = attach_source_note(row.pk, fields, "https://example.invalid/ad", actor, "api-record",
            origin="api-snapshot", observed_at="2026-11-28T10:00:00+00:00")
        self.assertEqual(api["source_observed_at"], "2026-11-28T10:00:00+00:00")
        self.assertNotEqual(api["id"], first["id"])
        with self.assertRaises(ValueError):
            attach_source_note(row.pk, [{**fields[0], "code": "password"}], "https://example.invalid/ad", actor, "user-message")

    def record(self, ref, text="Мощность 15 кВт", provider="", source="1"):
        return {"reference": ref, "provider_groups": [provider] if provider else [],
            "items": [{"source": "avito", "source_id": source, "description": text, "area": "44"}]}

    def test_duplicates_and_versions_stay_together_transitively(self):
        records = [self.record("a", provider="x"), self.record("b", "Другое описание", provider="x", source="2"),
            self.record("c", "Другое описание", source="3"), self.record("d", "Высота 3 м", source="4")]
        groups = grouped_records(records)
        self.assertEqual(groups[0], groups[1])
        self.assertEqual(groups[1], groups[2])
        self.assertNotEqual(groups[2], groups[3])
        report = import_payload({"schema": "leasefit-real-corpus-v1", "records": records})
        self.assertEqual(report["reviewed"], 0)
        for group in set(groups):
            self.assertEqual(SemanticSample.objects.filter(group=group).values("split").distinct().count(), 1)

    def test_drafts_do_not_count_as_manual_gold_or_independent_evaluation(self):
        import_payload({"schema": "leasefit-real-corpus-v1", "records": [self.record("a"), self.record("b", "Высота 3 м", source="2")]})
        result = save_evaluation("model", [], [], mandatory={"passed": True})
        self.assertFalse(result.eligible)
        self.assertEqual(result.report["reviewed_total"], 0)
        self.assertIsNone(current_approval("model"))

    def test_chat_confirmation_retains_provenance_and_rejects_stale_labels(self):
        from .semantic.dataset import record_review
        row = SemanticSample.objects.create(key="c" * 64, group="g" * 64, split="train", text="Мощность 15 кВт")
        actor = User.objects.create_user("reviewer", is_staff=True)
        raw = {"facts": [example("power_kw", 15, "кВт", row.text)]}
        with self.assertRaises(InvalidExtraction):
            record_review(row.pk, raw, actor, 0, method="user-chat")
        reviewed = record_review(row.pk, raw, actor, 0, method="user-chat", reference="test-confirmation")
        self.assertEqual(reviewed.gold[0]["human_review"]["method"], "user-chat")
        self.assertEqual(reviewed.annotations.get().gold, reviewed.gold)
        with self.assertRaises(InvalidExtraction):
            record_review(row.pk, raw, actor, 0, method="user-chat", reference="test-confirmation")

    def test_per_group_scoring_does_not_hide_critical_error(self):
        text = "Мощность 15 кВт"
        fact = validate({"facts": [example("power_kw", 15, "кВт", text)]}, text)[0]
        wrong = {**fact, "normalized_value": "50"}
        report = summarize([([fact], [fact])] * 10 + [([fact], [wrong])])
        self.assertEqual(report["groups"]["code:power_kw"]["fp"], 1)
        self.assertEqual(report["groups"]["code:power_kw"]["fn"], 1)
        self.assertFalse(report["passed"])
