"""One observation policy for technical checks, processes and data confidence."""
import json
from django.core.exceptions import ValidationError
from django.utils import timezone
from .operations import STRUCTURED, normalize_value, weekly_coverage


def verified(o):
    if o.source_type == "listing":
        return bool(current(o) and o.status in {"unverified", "confirmed"}
                    and (o.source.strip() or o.source_url) and o.unit == o.characteristic.unit
                    and observation_value(o) is not None)
    return bool(o.status == "confirmed" and o.source_type != "archive" and o.source.strip() and o.confirmation.strip())


def status_label(o):
    return "Подтверждено по объявлению" if o.source_type == "listing" and verified(o) else o.get_status_display()


def commercial_accepted(p):
    return p.commercial_status != "conflict" and (p.commercial_status == "confirmed" or p.commercial_source_type == "listing")


def current(o):
    from datetime import date
    observed_on = date.fromisoformat(o.observed_on) if isinstance(o.observed_on, str) else o.observed_on
    return bool(not o.superseded and o.scope == "premises" and o.source_type != "archive" and observed_on and observed_on <= timezone.localdate())


def observation_value(o):
    kind, code = o.characteristic.value_type, o.characteristic.code
    if code == "temperature_mode":
        from .characteristics import normalized
        return normalized(o.text) or None
    if kind in STRUCTURED:
        try:
            return normalize_value(kind, code, o.structured_value)
        except ValidationError:
            return None
    return o.value if kind == "number" else o.boolean if kind == "boolean" else o.text.strip().casefold() or None


def signature(o, value):
    if o.characteristic.value_type == "time_schedule":
        value = weekly_coverage(value)
    return json.dumps([value, o.unit], sort_keys=True, default=str)


def conflict_reason(resolution):
    fragments = [o.text for o, value in resolution["observations"] if o.status == "conflict" and value is None and o.text]
    if fragments:
        return "Неоднозначное значение: " + "; ".join(fragments) + ". Уточните текущее значение для помещения."
    return "Источники противоречат друг другу. Выберите актуальный источник и запишите основание."


def resolve(observations, *, preliminary=False):
    live = [(o, observation_value(o)) for o in observations if current(o) and o.status != "unknown"]
    live = [(o, value) for o, value in live if value is not None or o.status == "conflict"]
    confirmed = [(o, value) for o, value in live if value is not None and verified(o)]
    selected = live
    conflict = any(o.status == "conflict" for o, _ in selected) or len({signature(o, value) for o, value in selected}) > 1
    usable = [] if conflict else [(o, value) for o, value in selected if value is not None and verified(o)]
    return {"conflict": conflict, "observations": live, "usable": usable,
            "confirmed": bool(confirmed) and not conflict}
