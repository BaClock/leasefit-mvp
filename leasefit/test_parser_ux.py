from datetime import timedelta
from unittest.mock import patch

from django.utils import timezone
from django.test import TestCase

from .models import ParserConfiguration, ParserRun
from .parser_forms import ManualSearchForm, ScheduleForm
from .parser_schedule import run_due_discovery
from . import test_parser_automation
from .views import schedule_context


class ParserUXTests(TestCase):
    setUp = test_parser_automation.AutomationTests.setUp
    item = test_parser_automation.AutomationTests.item
    def test_checkbox_values_survive_invalid_forms(self):
        for cls in (ManualSearchForm, ScheduleForm):
            form = cls({"locality": "Новосибирск", "districts": ["Центральный", "Советский"],
                        "source": ["avito", "cian"], "categories": ["office", "retail"],
                        "area_min": "100", "area_max": "1"})
            self.assertFalse(form.is_valid())
            for name in ("districts", "source"):
                html = str(form[name])
                self.assertIn('type="checkbox"', html)
                self.assertEqual(html.count(" checked"), 2)
                self.assertNotIn("<select", html)
            if cls == ManualSearchForm:
                self.assertEqual(str(form["categories"]).count(" checked"), 2)

    @patch("leasefit.views.quota_paused", return_value=False)
    def test_queue_is_idempotent_and_plan_is_future(self, quota):
        self.client.post("/app/parser/schedule", {"action": "run"})
        before = list(self.agency.parser_configurations.order_by("pk").values_list("next_run_at", flat=True))
        self.client.post("/app/parser/schedule", {"action": "run"})
        self.assertEqual(before, list(self.agency.parser_configurations.order_by("pk").values_list("next_run_at", flat=True)))
        ctx = schedule_context(list(self.agency.parser_configurations.select_related("agency")))
        for row in ctx["schedule"]:
            self.assertEqual(row["status"], "В очереди")
            self.assertIsNotNone(row["queued_at"])
            self.assertGreater(row["planned_at"], timezone.now())

    @patch("leasefit.parser_schedule.quota_paused", return_value=True)
    def test_quota_keeps_one_due_task_and_recovers_orphan(self, quota):
        config = self.agency.parser_configurations.first()
        scheduled = timezone.now() - timedelta(hours=2)
        orphan = config.runs.create(scheduled_at=scheduled, started_at=scheduled)
        self.assertFalse(run_due_discovery())
        orphan.refresh_from_db()
        config.refresh_from_db()
        self.assertEqual(orphan.status, "partial")
        self.assertEqual(config.next_run_at, scheduled)
        self.assertFalse(run_due_discovery())
        self.assertEqual(config.runs.count(), 1)

    @patch("leasefit.views.quota_paused", return_value=False)
    def test_long_running_job_and_old_unfinished_history(self, quota):
        config = self.agency.parser_configurations.first()
        old = timezone.now() - timedelta(hours=2)
        run = config.runs.create(scheduled_at=old, started_at=old,
                                 stats={"heartbeat": timezone.now().isoformat()})
        self.client.post("/app/parser/schedule", {"action": "run"})
        config.refresh_from_db()
        self.assertGreater(config.next_run_at, timezone.now())
        row = schedule_context([config])["schedule"][0]
        self.assertTrue(row["running"])
        run.stats = {}
        run.save()
        self.client.post("/app/parser/schedule", {"action": "run"})
        config.refresh_from_db()
        self.assertLessEqual(config.next_run_at, timezone.now())

    @patch("leasefit.parser_schedule.rental_page")
    def test_pause_during_page_retains_cursor(self, page):
        config = self.agency.parser_configurations.first()
        config.next_run_at = timezone.now() - timedelta(minutes=1)
        config.save()
        def pause(*args, **kwargs):
            self.agency.parser_paused = True
            self.agency.save()
            return [self.item()], "next-page", 1
        page.side_effect = pause
        self.assertTrue(run_due_discovery())
        config.refresh_from_db()
        self.assertEqual(config.cursor, {})
        self.assertEqual(config.runs.latest("pk").status, "partial")

    @patch("leasefit.views.quota_paused")
    def test_failed_and_quota_queue_states(self, quota):
        config = self.agency.parser_configurations.first()
        config.runs.create(scheduled_at=timezone.now(), status="error", finished_at=timezone.now())
        quota.return_value = False
        self.assertEqual(schedule_context([config])["schedule"][0]["status"], "Ошибка API")
        config.next_run_at = timezone.now() - timedelta(minutes=10)
        config.save()
        self.assertEqual(schedule_context([config])["schedule"][0]["status"], "В очереди")
        quota.return_value = True
        row = schedule_context([config])["schedule"][0]
        self.assertEqual(row["status"], "Достигнут лимит запросов")
        self.assertGreaterEqual(row["waiting"], 600)
