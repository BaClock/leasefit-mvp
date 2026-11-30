"""Score manually labelled snippets without deriving labels from the extractor."""
import json
from collections import defaultdict
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from leasefit.description_analysis import extract, VERSION


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("--dataset", default=str(settings.BASE_DIR / "tests/description_benchmark.json"))
        parser.add_argument("--report")

    def handle(self, **options):
        cases = json.loads(Path(options["dataset"]).read_text(encoding="utf-8"))
        scores, failures = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0}), []
        for case in cases:
            result = extract(case["text"])
            actual = {}
            for code, fact in result["facts"].items():
                if fact.get("conflicting"):
                    actual[code] = "?"
                else:
                    actual[code] = next((fact[k] for k in ("value", "boolean", "structured_value", "text") if k in fact), None)
            expected = dict(case["expected"])
            for key, value in case.get("card", {}).items():
                expected["card:" + key] = value
            for key, fact in result["card"].items():
                if fact.get("conflicting") or fact.get("value") is not None:
                    actual["card:" + key] = "?" if fact.get("conflicting") else fact.get("value")
            for key in set(actual) | set(expected) | set(case.get("unknown", [])) | {"card:" + k for k in case.get("unknown_card", [])}:
                score = scores[key]
                if key in expected and actual.get(key) == expected[key]:
                    score["tp"] += 1
                else:
                    if key in actual:
                        score["fp"] += 1
                    if key in expected:
                        score["fn"] += 1
                    if key in actual or key in expected:
                        failures.append({"case": case["id"], "field": key, "expected": expected.get(key), "actual": actual.get(key)})
        for score in scores.values():
            score["precision"] = score["tp"] / (score["tp"] + score["fp"]) if score["tp"] + score["fp"] else 1
            score["recall"] = score["tp"] / (score["tp"] + score["fn"]) if score["tp"] + score["fn"] else 1
        result = {"version": VERSION, "cases": len(cases), "scores": dict(sorted(scores.items())), "failures": failures}
        if options.get("report"):
            Path(options["report"]).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2))
        if any(s["precision"] < .98 or s["recall"] < .90 for s in scores.values()):
            raise CommandError("Не достигнуты пороги точности/полноты; массовое применение запрещено")
