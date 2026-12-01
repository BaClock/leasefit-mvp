"""Append-only supplementary evidence, kept separate from description gold.

These are user-supplied excerpts or stored API snapshots, not an authenticated
website fetch or a decision to overwrite a property card. No account data belongs here.
"""
from copy import deepcopy
from decimal import Decimal, InvalidOperation
import re
import math
from urllib.parse import urlsplit, urlunsplit

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from leasefit.characteristics import BY_CODE
from leasefit.description_reparse import digest
from leasefit.models import SemanticSample

KIND = "user-structured-source"
FIELD_KEYS = {"code", "label", "value", "unit", "scope", "raw", "note"}


@transaction.atomic
def attach_source_note(key, fields, source_url, actor, reference, *, origin="user-chat", observed_at=None):
    if not actor.is_active or not actor.is_staff:
        raise PermissionError("Дополнение доступно сотруднику лаборатории")
    if origin not in {"user-chat", "api-snapshot"} or origin == "api-snapshot" and not observed_at:
        raise ValueError("Укажите тип источника и исходную дату снимка API")
    if observed_at:
        parsed = parse_datetime(observed_at)
        if parsed is None or timezone.is_naive(parsed):
            raise ValueError("Нужна исходная дата источника с часовым поясом")
    url = urlsplit(source_url)
    if url.scheme != "https" or not url.netloc or url.username or url.password or not reference:
        raise ValueError("Укажите публичную ссылку и происхождение сведений")
    source_url = urlunsplit((url.scheme, url.netloc, url.path, "", ""))
    if not isinstance(fields, list) or not 1 <= len(fields) <= 100:
        raise ValueError("Нужен список характеристик")
    for field in fields:
        if not isinstance(field, dict) or set(field) != FIELD_KEYS:
            raise ValueError("Неизвестный формат характеристики")
        if not isinstance(field["code"], str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,59}", field["code"]) or re.search(r"password|login|email|secret|credential|token|cookie", field["code"]):
            raise ValueError("Учётные данные не являются характеристиками объявления")
        if not isinstance(field["scope"], str) or field["scope"] not in {"premises", "building", "unknown"}:
            raise ValueError("Укажите область действия")
        if any(not isinstance(field[k], str) or len(field[k]) > 2000 for k in ("label", "unit", "raw", "note")):
            raise ValueError("Некорректное описание характеристики")
        if type(field["value"]) not in (str, int, float, bool, type(None)):
            raise ValueError("Значение должно быть скалярным")
        if type(field["value"]) is float and not math.isfinite(field["value"]):
            raise ValueError("Значение должно быть конечным")
    identity = digest({"kind": KIND, "url": source_url, "fields": fields, "origin": origin, "observed_at": observed_at})
    row = SemanticSample.objects.select_for_update().get(pk=key)
    for old in row.references:
        if old.get("kind") == KIND and (old.get("id") == identity or (
                old.get("url") == source_url and old.get("origin", "user-chat") == origin
                and old.get("source_observed_at") == observed_at and digest(old.get("fields")) == digest(fields))):
            return old
    entry = {"kind": KIND, "id": identity, "url": source_url, "fields": deepcopy(fields),
        "received_at": timezone.now().isoformat(), "reference": reference, "origin": origin,
        "source_observed_at": observed_at,
        "provenance": ("Передано пользователем из карточки после входа; независимая загрузка не выполнена"
            if origin == "user-chat" else "Сохранённый снимок Metrapi; сайт повторно не загружался")}
    row.references = [*row.references, entry]
    row.save(update_fields=["references"])
    return entry


def canonical(value):
    if type(value) is bool:
        return ("boolean", value)
    try:
        return ("number", Decimal(str(value)).normalize())
    except InvalidOperation:
        return ("text", str(value).strip().casefold())


def display_notes(sample):
    notes = []
    for source in sample.references:
        if source.get("kind") != KIND:
            continue
        note = deepcopy(source)
        observed = parse_datetime(source["source_observed_at"]) if source.get("source_observed_at") else None
        note["observed_label"] = timezone.localtime(observed).strftime("%d.%m.%Y %H:%M") if observed and timezone.is_aware(observed) else "Дата проверки источника не указана"
        note["conflicts"] = []
        for field in note["fields"]:
            kind = BY_CODE.get(field["code"], {}).get("value_type")
            if kind not in {"number", "boolean"} and field["code"] != "floor":
                continue  # More specific text can complement a general description.
            for fact in sample.gold or []:
                if (fact["code"] == field["code"] and fact["scope"] == field["scope"]
                        and fact["state"] == "current" and field["value"] is not None
                        and fact.get("normalized_value") is not None
                        and not isinstance(fact["normalized_value"], dict)
                        and (field["code"] == "floor" or fact.get("normalized_unit", "") == field["unit"])
                        and canonical(fact["normalized_value"]) != canonical(field["value"])):
                    note["conflicts"].append({"label": field["label"], "description": fact["normalized_value"],
                        "structured": field["value"], "quote": fact["quote"]})
        notes.append(note)
    return notes
