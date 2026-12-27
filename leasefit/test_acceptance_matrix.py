"""Named outcomes set before issuing PDFs. Use only synthetic business inputs."""
from decimal import Decimal
from io import BytesIO
from uuid import uuid4
from django.test import TestCase
from django.urls import reverse
from pypdf import PdfReader

from . import test_business_fit as fixtures
from .test_scenario_audit import COMPLETE_DESCRIPTION
from .business import FORMATS
from .business_fit import defaults
from .models import RequestPremises
from .services import evaluate, issue_report, rank_premises

# rent, utility, result, known recurring amount, reason fragment
CASES = (
    (60000, 4200, "recommended", 66500, "входит в диапазон"),
    (77500, 4200, "close", 84000, "Превышение бюджета"),
    (60000, None, "provisional", 62300, "коммунальные"),
    (300000, 4200, "excluded", 306500, "Превышение бюджета"),
)


class EndToEndMatrix(TestCase):
    setUp = fixtures.BusinessFitTests.setUp
    profile = fixtures.BusinessFitTests.profile
    candidate = fixtures.BusinessFitTests.candidate
    item = fixtures.BusinessFitTests.item
    assessment = fixtures.BusinessFitTests.assessment

    def test_formats_in_shortlist_comparison_and_issued_pdf(self):
        for index, code in enumerate(FORMATS, 1):
            with self.subTest(format=code):
                req=self.profile(code)
                req.budget=Decimal(80000)
                req.business_answers={"selection":{"area_min":"40","area_max":"100",
                        "budget_mode":"flex","budget_tolerance":"10"}}
                req.save()
                category=defaults(req)["preferred"][0]
                p=self.candidate(f"matrix-{index}",description=COMPLETE_DESCRIPTION,
                            commercial_types=["free_purpose" if category=="service" else category],
                            entrance_type="Отдельный")
                if category=="service":
                    p.permitted_uses=["service"]
                if code=="food.bakery":
                    # The historic umbrella profile cannot be recommended without a process.
                    self.assertEqual(self.assessment(req,p)["rating"]["group"],"clarify")
                    req.business_format="food.bakery_retail"
                    req.save()
                RequestPremises.objects.create(premises=p,request=req)
                p.deposit=Decimal(300000)
                p.operating=Decimal(2300)
                for rent,utilities,group,monthly,reason in CASES:
                    p.rent=Decimal(rent)
                    p.utilities=utilities
                    p.version+=1
                    p.save()
                    row=rank_premises(req)[0][0]
                    self.assertEqual(row["rating"]["group"],group,(code,row["rating"]["reasons"]))
                    reasons=row["rating"]["reasons"]+[r["reason"] for r in row["rows"]]
                    self.assertIn(reason," ".join(reasons))
                    ev=evaluate(p,self.user,req)
                    self.assertEqual(evaluate(p,self.user,req).pk,ev.pk)
                    page=self.client.get(reverse("objects",args=[req.pk]),{"show_excluded":1,"q":p.label})
                    catalog=next(r for r in page.context["recommendation_page"] if r["p"].pk==p.pk)
                    comparison=self.client.get(reverse("compare",args=[req.pk])).context["columns"][0]["card"]
                    report=issue_report(req,[p],"",self.user,uuid4())
                    snapshot=report.snapshot["objects"][0]
                    for current in (row,ev.result,catalog,comparison,snapshot):
                        self.assertEqual(current["rating"],row["rating"])
                        self.assertEqual(current["outcome"]["group"],group)
                        self.assertEqual(Decimal(current["economics"]["monthly_total"]),monthly)
                        self.assertEqual(current["economics"]["complete"],utilities is not None)
                    client=report.snapshot["client_content"]["objects"][0]
                    self.assertEqual(client["recommended"],group=="recommended")
                    self.assertEqual(client["close"],group=="close")
                    self.assertEqual(Decimal(client["monthly"]["amount"]),monthly)
                    text=" ".join(page.extract_text() for page in PdfReader(BytesIO(bytes(report.pdf))).pages)
                    self.assertIn(f"{monthly:,}".replace(","," "),text)
                    if utilities is None:
                        self.assertIn("оммуналь",text)
                        self.assertIn("Предварительно подходит"," ".join(text.split()))
                        self.assertIn("Предварительная оценка"," ".join(text.split()))
                        self.assertTrue(client["provisional"])
                        detailed=issue_report(req,[p],"",self.user,uuid4(),report_type="broker_detailed")
                        internal=" ".join(page.extract_text() for page in PdfReader(BytesIO(bytes(detailed.pdf))).pages)
                        self.assertIn("Предварительная оценка"," ".join(internal.split()))
                        self.assertIn(f"{monthly:,}".replace(","," "),internal)
