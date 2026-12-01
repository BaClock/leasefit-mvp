import json
from pathlib import Path
from django.core.management.base import BaseCommand
from leasefit.semantic.cases import CASES, assess
from leasefit.semantic.model_client import infer, ModelUnavailable
from leasefit.semantic.schema import InvalidExtraction
from leasefit.semantic.queue import model_metadata
from leasefit.semantic.evaluation import save_evaluation
from leasefit.models import SemanticSample


class Command(BaseCommand):
    help = "Run actual local model on public specification cases and optionally independent manually reviewed whole ads."

    def add_arguments(self, parser):
        parser.add_argument("--report", required=True)
        parser.add_argument("--holdout", action="store_true")

    def handle(self, **options):
        report = {"model": model_metadata(), "kind": "public-specification-not-independent", "cases": []}
        for key, text, expected in CASES:
            try:
                actual = infer(text)
                row = {"id": key, "text": text, "actual": actual, **assess(text, expected, actual)}
            except (ModelUnavailable, InvalidExtraction) as exc:
                row = {"id": key, "passed": False, "error": str(exc)}
            report["cases"].append(row)
            Path(options["report"]).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            self.stdout.write(f"{key}: {'PASS' if row['passed'] else 'FAIL'}")
        report["passed"] = all(r["passed"] for r in report["cases"])
        if options["holdout"]:
            # Do not silently fill gold labels with the old extractor or with this model.
            model_results, baseline_results, failures = [], [], []
            from leasefit.semantic.baseline import baseline_facts
            for sample in SemanticSample.objects.filter(split="holdout", reviewed_at__isnull=False).order_by("key"):
                try:
                    prediction = infer(sample.text)
                except (ModelUnavailable, InvalidExtraction) as exc:
                    prediction = []
                    failures.append({"key": sample.key, "error": str(exc)})
                model_results.append((sample.gold, prediction))
                baseline_results.append((sample.gold, baseline_facts(sample.text)))
            mandatory = json.loads(json.dumps(report))
            result = save_evaluation(model_metadata()["key"], model_results, baseline_results, mandatory=mandatory, failures=failures)
            report["evaluation"] = {"id": str(result.pk), "eligible": result.eligible, **result.report}
        Path(options["report"]).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        self.stdout.write(f"Specification: {sum(r['passed'] for r in report['cases'])}/{len(CASES)}. Independent acceptance is separate.")
