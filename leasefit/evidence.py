"""One observation policy for technical checks, processes and data confidence."""
import json
from django.core.exceptions import ValidationError
from django.utils import timezone
from .operations import STRUCTURED, normalize_value, weekly_coverage


def verified(o):
    return bool(o.status == "confirmed" and o.source_type not in {"listing", "archive"} and o.source.strip() and o.confirmation.strip())


def current(o):
    from datetime import date
    observed_on = date.fromisoformat(o.observed_on) if isinstance(o.observed_on, str) else o.observed_on
    return bool(not o.superseded and o.scope == "premises" and o.source_type != "archive" and observed_on and observed_on <= timezone.localdate())


def observation_value(o):
    kind, code = o.characteristic.value_type, o.characteristic.code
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


def resolve(observations, *, preliminary=False):
    live = [(o, observation_value(o)) for o in observations if current(o) and o.status != "unknown"]
    live = [(o, value) for o, value in live if value is not None or o.status == "conflict"]
    confirmed = [(o, value) for o, value in live if value is not None and verified(o)]
    selected = confirmed or live
    conflict = any(o.status == "conflict" for o, _ in selected) or len({signature(o, value) for o, value in selected}) > 1
    usable = [] if conflict else [(o, value) for o, value in selected if value is not None and (verified(o) or preliminary and o.source_type == "listing" and o.status == "unverified")]
    return {"conflict": conflict, "observations": live, "usable": usable,
            "confirmed": bool(confirmed) and not conflict}
