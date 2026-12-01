import uuid
from django.test import TestCase, Client
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from . import tests as fixtures
from .models import AuditEvent, Evaluation
from .services import evaluate, issue_report, current_evaluation


class ManagerEditingTests(TestCase):
    setUpTestData = classmethod(fixtures.AcceptanceTests.setUpTestData.__func__)
    observe = fixtures.AcceptanceTests.observe

    def setUp(self):
        self.client.force_login(self.manager)

    def profile_payload(self):
        return fixtures.grouped_payload({"title": "Исправлено руководителем", "city": self.req.city,
            "business": self.req.business, "budget": "70000", "start_budget": "180000",
            "version": self.req.version, "creation_key": str(self.req.creation_key)}, self.req)

    def test_manager_saves_colleague_profile_preserving_owner_and_audit(self):
        self.observe()
        evaluate(self.p, self.owner, self.req)
        response = self.client.post(reverse("profile", args=[self.req.pk]), self.profile_payload())
        self.assertEqual(response.status_code, 302)
        self.req.refresh_from_db()
        self.assertEqual(self.req.title, "Исправлено руководителем")
        self.assertEqual(self.req.owner_id, self.owner.pk)
        self.assertEqual(self.req.version, 2)
        self.assertIsNone(current_evaluation(self.p, self.req))
        self.assertTrue(AuditEvent.objects.filter(actor=self.manager, action="profile.updated").exists())

    def test_manager_saves_linked_premises(self):
        url = reverse("premises", args=[self.req.pk, self.p.pk])
        page = self.client.get(url)
        self.assertTrue(page.context["can_edit"])
        form = page.context["form"]
        data = {field.html_name: ("on" if field.value() is True else "" if field.value() is None or field.value() is False else field.value()) for field in form}
        data["label"] = "Помещение исправлено руководителем"
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 302, response.context and response.context["form"].errors)
        self.p.refresh_from_db()
        self.assertEqual(self.p.label, data["label"])

    def test_manager_recalculates_and_issues_report_as_actual_author(self):
        self.observe()
        response = self.client.post(reverse("compare", args=[self.req.pk]), {
            "action": "check", "objects": [self.p.pk], "version": self.req.version})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Evaluation.objects.get(request=self.req).author_id, self.manager.pk)
        report = issue_report(self.req, [self.p], "", self.manager, uuid.uuid4())
        self.assertEqual(report.author_id, self.manager.pk)
        page = self.client.get(reverse("compare", args=[self.req.pk]))
        self.assertNotContains(page, "Сформировать отчёт может владелец")

    def test_manager_can_restore_then_edit_closed_profile(self):
        self.req.archived = True
        self.req.save(update_fields=["archived"])
        url = reverse("profile", args=[self.req.pk])
        self.assertContains(self.client.get(url), "Восстановить из архива")
        self.assertEqual(self.client.post(url, self.profile_payload()).status_code, 403)
        self.assertEqual(self.client.post(reverse("lifecycle", args=[self.req.pk]),
            {"version": self.req.version, "action": "restore"}).status_code, 302)
        self.req.refresh_from_db()
        self.assertEqual(self.client.post(url, self.profile_payload()).status_code, 302)

    def test_peer_and_foreign_manager_cannot_edit_or_use_services(self):
        for user in (self.colleague, self.outsider):
            self.client.force_login(user)
            self.assertEqual(self.client.post(reverse("profile", args=[self.req.pk]), self.profile_payload()).status_code, 404)
            with self.assertRaises(PermissionDenied):
                evaluate(self.p, user, self.req)
            with self.assertRaises(PermissionDenied):
                issue_report(self.req, [self.p], "", user, uuid.uuid4())

    def test_disabled_manager_and_csrf_are_rejected(self):
        strict = Client(enforce_csrf_checks=True)
        strict.force_login(self.manager)
        self.assertEqual(strict.post(reverse("profile", args=[self.req.pk]), self.profile_payload()).status_code, 403)
        member = self.manager.membership
        member.active = False
        member.save(update_fields=["active"])
        self.assertEqual(self.client.post(reverse("profile", args=[self.req.pk]), self.profile_payload()).status_code, 403)
        with self.assertRaises(PermissionDenied):
            evaluate(self.p, self.manager, self.req)

    def test_stale_version_is_rejected_and_edit_does_not_grant_deletion(self):
        data = self.profile_payload()
        data["version"] = 0
        self.assertEqual(self.client.post(reverse("profile", args=[self.req.pk]), data).status_code, 409)
        self.assertEqual(self.client.post(reverse("delete_request", args=[self.req.pk]), data).status_code, 403)
        self.req.refresh_from_db()
        self.assertNotEqual(self.req.title, data["title"])
