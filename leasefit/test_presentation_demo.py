from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import TestCase

from .models import Agency, Membership, ClientRequest, Premises, Observation, Evaluation, RequestPremises
from .presentation_demo import create_presentation
from .recommendations import for_request_city


class PresentationDemoTests(TestCase):
    def setUp(self):
        self.agency = Agency.objects.create(name="Presentation test")
        self.owner = User.objects.create_user("presentation-owner")
        Membership.objects.create(agency=self.agency, user=self.owner, role="manager")

    def test_command_prepares_distinct_outcomes_and_keeps_demo_out_of_live_selection(self):
        call_command("seed_presentation_demo", owner=self.owner.pk, stdout=StringIO())
        result = create_presentation(self.owner.pk)
        self.assertEqual((result["created_profiles"], result["created_objects"]), (0, 0))
        office, retail, grocery = result["profiles"]
        for profile in result["profiles"]:
            self.assertEqual([c["score"] for c in profile["selected"][:2]], [100, 90])
        self.assertEqual(office["selected"][-1]["group"], "excluded")
        self.assertEqual(retail["selected"][-1]["group"], "clarify")
        self.assertEqual(grocery["selected"][-1]["group"], "excluded")
        costly_deposit = Premises.objects.get(pk=office["selected"][1]["object"])
        self.assertGreater(costly_deposit.deposit, Decimal(office["budget"]))
        self.assertEqual(office["selected"][1]["group"], "recommended")
        live_profile = ClientRequest(agency=self.agency, owner=self.owner, title="Live", city="Новосибирск")
        self.assertFalse(for_request_city(Premises.objects.all(), live_profile).exists())

    def test_repeat_preserves_edits_removed_selection_and_saved_evaluations(self):
        result = create_presentation(self.owner.pk)
        req = ClientRequest.objects.get(pk=result["profiles"][0]["profile"])
        req.title, req.budget = "Edited by employee", Decimal(1)
        req.save(update_fields=["title", "budget"])
        RequestPremises.objects.filter(request=req, premises_id=result["profiles"][0]["selected"][0]["object"]).delete()
        before = tuple(m.objects.count() for m in (ClientRequest, Premises, Observation, Evaluation, RequestPremises))
        create_presentation(self.owner.pk)
        req.refresh_from_db()
        self.assertEqual((req.title, req.budget), ("Edited by employee", Decimal(1)))
        self.assertEqual(before, tuple(m.objects.count() for m in (ClientRequest, Premises, Observation, Evaluation, RequestPremises)))

    def test_other_agency_cannot_reassign_existing_demo(self):
        create_presentation(self.owner.pk)
        agency = Agency.objects.create(name="Another agency")
        owner = User.objects.create_user("another-presentation-owner")
        Membership.objects.create(agency=agency, user=owner, role="manager")
        with self.assertRaises(ValueError):
            create_presentation(owner.pk)
        self.assertFalse(ClientRequest.objects.filter(agency=agency).exists())
        self.assertFalse(Premises.objects.filter(agency=agency).exists())
