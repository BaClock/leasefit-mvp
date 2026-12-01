"""Independent, per-group scoring. Unreviewed extractor drafts cannot certify a model."""
from collections import Counter, defaultdict
from django.utils import timezone
from leasefit.description_reparse import digest
from leasefit.models import SemanticEvaluation, SemanticSample

CRITICAL = {"power_kw", "area_sqm", "floor", "ceiling_height_m", "rent", "deposit", "commission", "utilities", "operating", "combined_payment"}
DIMENSIONS = ("normalized_value", "scope", "state", "payment", "quote")
REQUIRED_GROUPS = {"code:power_kw", "code:area_sqm", "code:floor", "code:rent", "code:deposit",
    "code:utilities", "code:operating", "code:combined_payment", "state:possible", "state:negated", "scope:building"}


def signature(fact):
    value = {key: fact.get(key) for key in ("code", "normalized_value", "normalized_unit", "scope", "state", "period", "basis")}
    services = fact.get("services") or ([fact["code"]] if fact["code"] in {"utilities", "operating"} else [])
    return digest({**value, "services": sorted(set(services))})


def payment_signature(fact):
    services = fact.get("services") or ([fact["code"]] if fact["code"] in {"utilities", "operating"} else [])
    return fact["period"], fact["basis"], tuple(sorted(set(services)))


def same_quote(a, b):
    # Human may select a wider context; both quotes must refer to the SAME source span.
    return max(a["start"], b["start"]) < min(a["end"], b["end"])


def groups(fact):
    return ["code:" + fact["code"], "state:" + fact["state"], "scope:" + fact["scope"]]


def compare(gold, predicted):
    stats, dimensions = defaultdict(Counter), {key: Counter() for key in DIMENSIONS}
    unmatched = set(range(len(gold)))
    for prediction in predicted:
        exact = next((i for i in sorted(unmatched) if signature(gold[i]) == signature(prediction)
            and same_quote(gold[i], prediction)), None)
        if exact is not None:
            unmatched.remove(exact)
            for group in groups(prediction):
                stats[group]["tp"] += 1
            for key in DIMENSIONS:
                dimensions[key]["correct"] += 1
            continue
        for group in groups(prediction):
            stats[group]["fp"] += 1
        # Diagnostic alignment is separate from exact precision/recall.
        candidate = next((f for f in gold if f["code"] == prediction["code"] and same_quote(f, prediction)), None)
        for key in DIMENSIONS:
            if candidate is None:
                correct = False
            elif key == "payment":
                correct = payment_signature(candidate) == payment_signature(prediction)
            elif key == "quote":
                correct = same_quote(candidate, prediction)
            else:
                correct = candidate.get(key) == prediction.get(key)
            dimensions[key]["correct" if correct else "incorrect"] += 1
    for i in unmatched:
        for group in groups(gold[i]):
            stats[group]["fn"] += 1
        for key in DIMENSIONS:
            dimensions[key]["missed"] += 1
    return stats, dimensions


def reviewed_hash():
    return digest(list(SemanticSample.objects.filter(reviewed_at__isnull=False).order_by("key").values(
        "key", "group", "split", "gold", "label_version")))


def summarize(results):
    totals, dimensions = defaultdict(Counter), {key: Counter() for key in DIMENSIONS}
    for gold, predicted in results:
        stats, axes = compare(gold, predicted)
        for group, values in stats.items():
            totals[group].update(values)
        for key, values in axes.items():
            dimensions[key].update(values)
    rows = {}
    for group, counts in sorted(totals.items()):
        tp, fp, fn = (counts[k] for k in ("tp", "fp", "fn"))
        precision = tp / (tp + fp) if tp + fp else 0
        recall = tp / (tp + fn) if tp + fn else 0
        threshold = .99 if group.removeprefix("code:") in CRITICAL or not group.startswith("code:") else .98
        rows[group] = {"tp": tp, "fp": fp, "fn": fn, "precision": precision, "recall": recall,
            "gold_count": tp + fn, "passed": precision >= threshold and recall >= .9 and tp + fn >= 10}
    return {"groups": rows, "dimensions": dimensions,
        "passed": REQUIRED_GROUPS <= rows.keys() and all(row["passed"] for row in rows.values())}


def save_evaluation(model_key, model_results, baseline_results, *, mandatory, failures=None):
    reviewed = SemanticSample.objects.filter(reviewed_at__isnull=False)
    holdout = reviewed.filter(split="holdout")
    report = {"model": summarize(model_results), "baseline": summarize(baseline_results), "mandatory": mandatory,
        "reviewed_total": reviewed.count(), "reviewed_holdout": holdout.count(),
        "holdout_groups": holdout.values("group").distinct().count(), "failures": failures or []}
    eligible = (report["reviewed_total"] >= 1000 and report["reviewed_holdout"] >= 200
        and report["holdout_groups"] >= 200 and len(model_results) == holdout.count()
        and report["model"]["passed"] and mandatory.get("passed") is True and not failures)
    return SemanticEvaluation.objects.create(model_key=model_key, dataset_hash=reviewed_hash(), report=report, eligible=eligible)


def current_approval(model_key):
    approval = SemanticEvaluation.objects.filter(model_key=model_key, eligible=True,
        approved_at__isnull=False, approved_by__isnull=False).order_by("-created_at").first()
    return approval if approval and approval.dataset_hash == reviewed_hash() else None
