"""Convert validated facts into the EXISTING evidence/reparse contract.

No eligibility or rating decisions belong here. Non-scalar/non-current/nonlocal
facts remain visible notes; the calculator must not consume them as measurements.
"""
from collections import defaultdict
from copy import deepcopy
from decimal import Decimal

from leasefit.characteristics import BY_CODE
from leasefit.description_analysis import merge
from leasefit.description_reparse import analyze

MONEY = {"rent", "deposit", "commission", "utilities", "operating", "combined_payment"}


def project(snapshot, facts, metadata):
    base = analyze(snapshot)  # reconstruct the API-only layer using existing compatibility rules
    result = deepcopy(snapshot)
    structured = base["structured_facts"]
    commercial = base["structured_commercial"]
    analysis = {"version": metadata["key"], "facts": {}, "notes": [], "card": {}, "model": metadata}
    grouped, payments = defaultdict(list), defaultdict(list)
    for fact in facts:
        code = fact["code"]
        local = fact["scope"] in {"premises", "block"}
        if code in MONEY:
            if local and fact["state"] in {"current", "unknown", "conflict"}:
                payments[code].append(fact)
            else:
                analysis["notes"].append(fact)
            continue
        definition = BY_CODE.get(code)
        boolean_absence = definition and definition["value_type"] == "boolean" and fact["state"] == "negated" and fact["value"] is False
        if definition and local and (fact["state"] in {"current", "conflict"} or boolean_absence):
            grouped[code].append(fact)
        else:
            analysis["notes"].append(fact)
    for code, readings in grouped.items():
        field = {"number": "value", "boolean": "boolean", "text": "text"}.get(BY_CODE[code]["value_type"])
        if not field:
            analysis["notes"].extend(readings)
            continue
        values = [str(r["normalized_value"]) if field == "text" else r["normalized_value"] for r in readings]
        ambiguous = any(r["state"] == "conflict" or r["value"] is None or isinstance(r["value"], dict) for r in readings)
        conflict = ambiguous or len({repr(v) for v in values}) > 1
        entry = {"locator": "Описание объявления", "extraction": {**metadata,
            "version": metadata["key"], "scope": "premises", "unit": BY_CODE[code]["unit"],
            "fragments": list(dict.fromkeys(r["quote"] for r in readings)), "readings": readings}}
        if conflict:
            entry.update(conflicting=True, text="; ".join(entry["extraction"]["fragments"])[:500])
        else:
            entry[field] = values[0]
        analysis["facts"][code] = entry
    for code, readings in payments.items():
        if code == "combined_payment":
            # Keep one charge with its service allocation unresolved. Never clone it.
            analysis["notes"].extend(readings)
            for service in {s for r in readings for s in r["services"]} & {"utilities", "operating"}:
                analysis["card"][service] = {"value": None, "conflicting": True,
                    "quote": "; ".join(r["quote"] for r in readings), "reason": "Единый платёж за несколько услуг; не распределён"}
            continue
        for reading in readings:
            field = code
            value = reading["normalized_value"]
            if code == "deposit" and reading["basis"] == "rent_months":
                field = "deposit_months"
            elif reading["basis"] == "per_sqm":
                if code != "rent":
                    value = None  # unsupported allocation is not guessed
                else:
                    field = "rate"
            if isinstance(value, dict) or reading["state"] != "current":
                value = None
            if code not in {"deposit", "commission"} and value not in (None, "0", "0.00"):
                if reading["period"] == "year":
                    value = format(Decimal(value) / 12, ".2f")
                elif reading["period"] != "month":
                    value = None
            if reading["basis"] == "unknown" and value not in (None, "0", "0.00"):
                value = None
            old = analysis["card"].get(field)
            conflict = old is not None and (old.get("value") != value or old.get("conflicting"))
            analysis["card"][field] = {"value": None if conflict else value,
                "quote": ((old["quote"] + "; ") if old else "") + reading["quote"],
                "conflicting": conflict or reading["state"] == "conflict", "readings": readings}
    result.update(structured_facts=structured, structured_commercial=commercial, description_analysis=analysis)
    result["facts"] = merge(structured, analysis)
    for field in ("rent", "rate", "deposit", "deposit_months", "commission", "utilities", "operating"):
        result[field] = commercial.get(field)
        if result[field] is None and field in analysis["card"]:
            result[field] = analysis["card"][field]["value"]
    for code, key, field, default in (("area_sqm", "area", "value", None), ("floor", "floor", "text", "")):
        fact = result["facts"].get(code)
        if fact:
            result[key] = default if fact.get("conflicting") else fact.get(field, default)
        elif snapshot.get("facts", {}).get(code, {}).get("extraction"):
            result[key] = default
    return result
