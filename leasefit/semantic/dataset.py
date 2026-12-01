"""Whole-ad corpus, conservative object grouping and human-only gold labels."""
import hashlib
import json
import re
from collections import defaultdict
from difflib import SequenceMatcher

from django.db import transaction
from leasefit.description_analysis import extract
from leasefit.description_reparse import digest
from leasefit.models import SemanticSample


def grouped_records(records):
    parents = list(range(len(records)))
    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i
    def join(a, b):
        parents[root(b)] = root(a)
    aliases, near = {}, defaultdict(list)
    for i, record in enumerate(records):
        keys = ["property:" + record["reference"]]
        if record.get("property_group"):
            keys.append("address-area:" + record["property_group"])
        keys.extend("provider:" + str(g) for g in record.get("provider_groups", []) if g not in (None, "", "0"))
        for item in record["items"]:
            text = re.sub(r"\s+", " ", item.get("description", "").casefold()).strip()
            if not text:
                continue
            keys.extend(["text:" + digest(text), "source:" + item["source"] + ":" + item["source_id"]])
            # Candidate blocking by offered area; whitespace/number-only changes do not defeat dedup.
            area = str(item.get("area") or record.get("overrides", {}).get("area") or "")
            if area:
                simplified = re.sub(r"\d+(?:[.,]\d+)?", "#", text)
                keys.append("template-area:" + area + ":" + digest(simplified))
                near[area].append((i, text))
        for key in keys:
            if key in aliases:
                join(i, aliases[key])
            aliases[key] = i
    for candidates in near.values():
        for pos, (i, text) in enumerate(candidates):
            for j, other in candidates[:pos]:
                if i != j and root(i) != root(j) and len(text) > 80 and min(len(text), len(other)) / max(len(text), len(other)) >= .9:
                    if SequenceMatcher(None, text, other, autojunk=False).ratio() >= .94:
                        join(i, j)
    members = defaultdict(list)
    for i, record in enumerate(records):
        members[root(i)].append(record["reference"])
    groups = {r: digest(sorted(refs)) for r, refs in members.items()}
    return [groups[root(i)] for i in range(len(records))]


@transaction.atomic
def import_payload(payload):
    if payload.get("schema") != "leasefit-real-corpus-v1":
        raise ValueError("Unsupported corpus schema")
    records = payload["records"]
    if not 2 <= len(records) <= 5000:
        raise ValueError("Invalid corpus size")
    groups = grouped_records(records)
    ordered = sorted(set(groups), key=lambda group: digest("split-v1/" + group))
    holdout = set(ordered[:max(1, (len(ordered) + 3) // 4)])
    count = 0
    # All aliases of a source/description have been grouped before assigning ANY split.
    for record, group in zip(records, groups):
        split = "holdout" if group in holdout else "train"
        for item in record["items"]:
            text = item.get("description") or ""
            if not text.strip():
                continue
            key = digest({"source": item["source"], "id": item["source_id"], "text": text})
            reference = {"property": record["reference"], "source": item["source"], "source_id": item["source_id"],
                "publication_id": item.get("publication_id"), "version": item.get("source_version"), "url": item.get("url", "")}
            sample, made = SemanticSample.objects.get_or_create(key=key, defaults={
                "group": group, "split": split, "text": text, "references": [reference],
                "draft": extract(text), "gold": None})
            if not made:
                if sample.group != group or sample.split != split or sample.text != text:
                    raise ValueError("Corpus regrouping would change a frozen split; use a fresh isolated database")
                if reference not in sample.references:
                    sample.references.append(reference)
                    sample.save(update_fields=["references"])
            count += int(made)
    return {"created": count, "samples": SemanticSample.objects.count(),
        "train": SemanticSample.objects.filter(split="train").count(),
        "holdout": SemanticSample.objects.filter(split="holdout").count(),
        "groups": len(ordered), "reviewed": SemanticSample.objects.filter(reviewed_at__isnull=False).count()}


@transaction.atomic
def record_review(key, raw, actor, expected_version, *, method="ui", reference=""):
    from django.utils import timezone
    from leasefit.models import SemanticAnnotation
    from .schema import validate, InvalidExtraction
    if not actor.is_active or not actor.is_staff:
        raise PermissionError("Разметка доступна назначенному сотруднику лаборатории")
    if method not in {"ui", "user-chat"} or method == "user-chat" and not reference.strip():
        raise InvalidExtraction("Нужна ссылка на явное подтверждение пользователя")
    sample = SemanticSample.objects.select_for_update().get(pk=key)
    if sample.label_version != expected_version:
        raise InvalidExtraction("Разметка изменена другим сотрудником; откройте актуальную версию")
    facts = validate(raw, sample.text)
    at = timezone.now()
    review = {"method": method, "reference": reference[:500], "at": at.isoformat()}
    sample.gold = [{**fact, "human_review": review} for fact in facts]
    sample.reviewed_by, sample.reviewed_at = actor, at
    sample.label_version += 1
    sample.save(update_fields=["gold", "reviewed_by", "reviewed_at", "label_version"])
    SemanticAnnotation.objects.create(sample=sample, version=sample.label_version, gold=sample.gold, reviewer=actor)
    return sample
