"""Explicit, signed review of settings when the business format changes."""
from copy import copy
from django.core import signing
from .business_fit import defaults, settings_for, USE_NAMES
from .business import QUESTIONS
from .characteristics import BY_CODE

SALT = "leasefit.format-transition-v1"
META = {"selection", "selection_origins"}
LABELS = {"preferred": "Предпочтительные назначения", "conditional": "Условно допустимые назначения", "excluded": "Исключённые назначения",
          "customer_access": "Клиентский вход", "storage": "Зона хранения", "loading": "Разгрузка", "truck": "Грузовой транспорт",
          "engineering": "Инженерные условия", "source": "Источник настроек", "area_min": "Площадь от", "area_max": "Площадь до",
          "floor_min": "Этаж от", "floor_max": "Этаж до"}


def display(key, value):
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    if value in ("yes", "no"):
        return "Да" if value == "yes" else "Нет"
    if isinstance(value, list):
        return ", ".join(USE_NAMES.get(v, BY_CODE.get(v, {}).get("label", v)) for v in value) or "Не задано"
    return str(value) if value not in (None, "") else "Не задано"


def preview(req, code, requirements, answers=None):
    proposed = copy(req)
    proposed.business_format, proposed.business_answers = code, answers or {}
    old, new = settings_for(req), defaults(proposed)
    rows, choices = [], []
    for key in old:
        origin = req.business_answers.get("selection_origins", {}).get(key, "legacy" if key in req.business_answers.get("selection", {}) else "auto")
        rows.append({"key": key, "before": display(key, old[key]), "after": display(key, new.get(key)),
                     "origin": {"auto": "Предложено автоматически", "user": "Задано пользователем", "carried": "Перенесено с подтверждением", "legacy": "Прежнее значение: авторство требует подтверждения"}.get(origin, origin),
                     "conflict": old[key] != new.get(key)})
        choices.append(("selection:" + key, "Сохранить прежнее: " + LABELS.get(key, key) + " — " + display(key, old[key])))
    for key, value in req.business_answers.items():
        if key not in META:
            choices.append(("answer:" + key, "Перенести ответ: " + QUESTIONS.get(key, key) + " — " + display(key, value)))
    for r in requirements:
        if r.origin != "client" and r.priority == "desired":
            choices.append(("requirement:" + str(r.pk), "Перенести рекомендацию прежнего шаблона: " + str(r)))
    token = signing.dumps({"request": req.pk, "version": req.version, "format": code, "answers": answers or {}}, salt=SALT)
    return proposed, rows, choices, token


def load_preview(token, req, code):
    payload = signing.loads(token, salt=SALT, max_age=1800)
    if payload.get("request") != req.pk or payload.get("version") != req.version or payload.get("format") != code:
        raise signing.BadSignature("Профиль изменился. Повторите предварительный просмотр.")
    return payload
