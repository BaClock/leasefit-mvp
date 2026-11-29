from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.db import connection, connections
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from . import test_business_fit as fixtures
from . import tests as old_fixtures
from .models import AuditEvent, ClientRequest, Membership, Report, ReportIssueReceipt, Evaluation
from .services import issue_report, evaluate
from .report_lifecycle import delete_saved_report


class ReportLifecycleTests(TestCase):
    profile = fixtures.BusinessFitTests.profile
    candidate = fixtures.BusinessFitTests.candidate
    item = fixtures.BusinessFitTests.item

    def setUp(self):
        fixtures.BusinessFitTests.setUp(self)
        self.req = self.profile("pickup.standard")
        self.p = self.candidate()
        self.req.premises.add(self.p)
        evaluate(self.p, self.user, self.req)
        self.render = patch("leasefit.pdf.render_pdf", return_value=b"%PDF-1.4\nLifecycle fixture").start()
        self.addCleanup(patch.stopall)

    def issue(self, **kwargs):
        return issue_report(self.req, [self.p], kwargs.pop("comment", ""), self.user, kwargs.pop("key", uuid4()), **kwargs)

    def payload(self, action="issue", **extra):
        self.req.refresh_from_db()
        return {"objects": [self.p.pk], "version": self.req.version, "selection_version": self.req.selection_version,
                "creation_key": str(uuid4()), "report_type": "client_short", "action": action, **extra}

    def test_reuse_changed_content_forced_version_and_request_receipts(self):
        first = self.issue()
        key = uuid4()
        reused = self.issue(key=key)
        self.assertEqual(reused.pk, first.pk)
        self.assertFalse(reused.issued_new)
        self.assertEqual(self.issue(key=key, force_new=True).pk, first.pk)
        tomorrow = timezone.now() + timedelta(days=1)
        force_key = uuid4()
        with patch("django.utils.timezone.now", return_value=tomorrow):
            second = self.issue(force_new=True, key=force_key)
        self.assertEqual(second.version, 2)
        self.assertGreater(second.created_at, first.created_at)
        self.assertEqual(first.fingerprint, second.fingerprint)
        self.assertEqual(self.issue(force_new=True, key=force_key).pk, second.pk)
        third = self.issue(comment="Изменённый комментарий")
        self.assertEqual(third.version, 3)
        self.assertEqual(Report.objects.count(), 3)

    def test_failed_render_does_not_consume_number_or_key(self):
        key = uuid4()
        self.render.side_effect = RuntimeError("renderer unavailable")
        with self.assertRaises(RuntimeError):
            self.issue(key=key, force_new=True)
        self.req.refresh_from_db()
        self.assertEqual(self.req.report_sequence, 0)
        self.assertFalse(ReportIssueReceipt.objects.exists())
        self.render.side_effect = None
        self.assertEqual(self.issue(key=key).version, 1)

    def test_delete_preserves_other_data_and_never_reuses_numbers(self):
        reports = [self.issue(force_new=True) for _ in range(3)]
        evaluations = Evaluation.objects.count()
        delete_saved_report(self.req,self.user,reports[1].pk)
        self.assertEqual(list(self.req.reports.order_by("version").values_list("version",flat=True)), [1,3])
        self.assertEqual(self.issue(force_new=True).version,4)
        for report in self.req.reports.all():
            delete_saved_report(self.req,self.user,report.pk)
        self.assertEqual(Evaluation.objects.count(),evaluations)
        self.assertTrue(self.req.premises.filter(pk=self.p.pk).exists())
        self.assertEqual(self.issue(force_new=True).version,5)

    def test_deleted_request_receipt_cannot_recreate_report(self):
        key = uuid4()
        report = self.issue(key=key, force_new=True)
        delete_saved_report(self.req,self.user,report.pk)
        with self.assertRaisesRegex(ValueError,"удалён"):
            self.issue(key=key, force_new=True)
        self.assertEqual(self.issue(force_new=True).version,2)

    def test_delete_confirmation_csrf_permissions_download_and_repeated_post(self):
        report = self.issue()
        url = reverse("report_delete",args=[self.req.pk,report.pk])
        confirmation = self.client.get(url)
        self.assertContains(confirmation,"Версия №1")
        self.assertContains(confirmation,timezone.localtime(report.created_at).strftime("%d.%m.%Y"))
        self.assertTrue(Report.objects.filter(pk=report.pk).exists())
        secure = Client(enforce_csrf_checks=True)
        secure.force_login(self.user)
        self.assertEqual(secure.post(url).status_code,403)
        manager = User.objects.create_user("other-report-manager")
        Membership.objects.create(user=manager,agency=self.agency,role="manager")
        self.client.force_login(manager)
        response = self.client.post(url,follow=True)
        self.assertContains(response,"Отчёт №1 удалён")
        self.assertContains(response,"Сохранённых отчётов пока нет")
        self.assertEqual(self.client.get(reverse("report_download",args=[report.pk])).status_code,404)
        self.assertEqual(self.client.post(url).status_code,302)
        events=AuditEvent.objects.filter(action="report.deleted")
        self.assertEqual(events.count(),1)
        self.assertEqual(events.get().actor_id,manager.pk)
        self.assertIn(f"request:{self.req.pk};report:{report.pk};version:1",events.get().resource)
        colleague = User.objects.create_user("other-report-realtor")
        Membership.objects.create(user=colleague,agency=self.agency,role="realtor")
        self.client.force_login(colleague)
        self.assertEqual(self.client.post(url).status_code,404)

    def test_legacy_report_high_water_survives_deleting_last_version(self):
        report=Report.objects.create(request=self.req,version=6,snapshot={},pdf=b"legacy",fingerprint="legacy",author=self.user)
        delete_saved_report(self.req,self.user,report.pk)
        self.assertEqual(self.issue().version,7)

    def test_ui_reuse_message_download_and_history_pagination(self):
        url=reverse("compare",args=[self.req.pk])
        first=self.client.post(url,self.payload(),follow=True)
        self.assertContains(first,"Сформирован отчёт №1")
        repeated=self.client.post(url,self.payload(),follow=True)
        self.assertContains(repeated,"Такой отчёт уже сформирован. Доступна версия №1 от ")
        self.assertContains(repeated,reverse("report_download",args=[Report.objects.get().pk]))
        for _ in range(11):
            self.issue(force_new=True)
        page=self.client.get(url)
        self.assertEqual(len(page.context["versions"]),10)
        self.assertEqual(page.context["version_page"].paginator.num_pages,2)
        older=self.client.get(url,{"report_page":2})
        self.assertEqual(len(older.context["versions"]),2)
        self.assertContains(page,"Удалить отчёт")

    def test_blocked_reason_is_next_to_buttons(self):
        self.req.version+=1
        self.req.save(update_fields=["version"])
        page=self.client.get(reverse("compare",args=[self.req.pk]))
        self.assertIn("устарела",page.context["report_block_reason"])
        self.assertFalse(page.context["can_issue_report"])
        self.assertContains(page,'id="report-block-reason"')
        self.req.premises.clear()
        page=self.client.get(reverse("compare",args=[self.req.pk]))
        self.assertIn("Выберите от 1 до 4",page.context["report_block_reason"])


@skipUnless(connection.vendor=="postgresql","Requires PostgreSQL row locks")
class ConcurrentReportLifecycleTests(TransactionTestCase):
    setUp=old_fixtures.ConcurrentSubmissionTests.setUp

    def run_pair(self, same_key=False, force=True):
        barrier=Barrier(2)
        key=uuid4()
        def worker(_):
            try:
                req=ClientRequest.objects.get(pk=self.req.pk)
                p=type(self.p).objects.get(pk=self.p.pk)
                user=User.objects.get(pk=self.u.pk)
                barrier.wait(timeout=10)
                return issue_report(req,[p],"",user,key if same_key else uuid4(),force_new=force).version
            finally:
                connections.close_all()
        with patch("leasefit.pdf.render_pdf",return_value=b"%PDF-concurrency"), ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(worker,range(2)))

    def test_concurrent_forced_versions_have_consecutive_numbers(self):
        self.assertEqual(sorted(self.run_pair()),[1,2])

    def test_concurrent_repeat_of_same_forced_request_is_single_version(self):
        self.assertEqual(self.run_pair(same_key=True),[1,1])
        self.assertEqual(Report.objects.count(),1)
