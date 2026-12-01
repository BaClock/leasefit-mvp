"""Lossless adapter of what rule extractor v5 reports, for comparison ONLY."""
import re
from decimal import Decimal
from leasefit.characteristics import BY_CODE
from leasefit.description_analysis import extract, VERSION
from .schema import decimal_text


def baseline_facts(text):
    result = extract(text)
    facts = []
    def add(code, value, quote, *, scope="premises", state="current", period="unknown", basis="unknown", unit=""):
        match = re.search(re.escape(quote), text, flags=re.I) if quote else None
        if not match:
            return
        if code in BY_CODE and BY_CODE[code]["value_type"] == "number" or code in {"rent", "deposit", "commission", "utilities", "operating"}:
            if value is not None:
                value = decimal_text(Decimal(str(value)))
        facts.append({"code": code, "normalized_value": value, "normalized_unit": unit, "scope": scope,
            "state": state, "period": period, "basis": basis, "services": [],
            "quote": text[match.start():match.end()], "start": match.start(), "end": match.end(), "extractor": VERSION})
    for code, fact in result["facts"].items():
        readings = fact.get("extraction", {}).get("readings", [])
        for reading in readings:
            add(code, reading.get("value"), reading.get("quote", ""),
                scope=reading.get("scope", "premises"), state="conflict" if fact.get("conflicting") else "current",
                unit=BY_CODE.get(code, {}).get("unit", ""))
    for reading in result["notes"]:
        code = reading.get("kind")
        if code in BY_CODE and "value" in reading:
            add(code, reading["value"], reading.get("quote", ""), scope="premises" if reading.get("scope") == "potential" else reading.get("scope", "unknown"),
                state="possible" if reading.get("scope") == "potential" else "current" if reading.get("scope") == "building" else "unknown", unit=BY_CODE[code]["unit"])
    for code, reading in result["card"].items():
        # v5 card outputs are normalized monthly amounts. It does not expose a raw
        # annual payment relation, so it must not be credited with extracting one.
        add("rent" if code == "rate" else "deposit" if code == "deposit_months" else code,
            reading.get("value"), reading.get("quote", ""), state="conflict" if reading.get("conflicting") else "unknown" if reading.get("value") is None else "current",
            period="once" if code in {"deposit", "deposit_months", "commission"} else "month",
            basis="per_sqm" if code == "rate" else "rent_months" if code == "deposit_months" else "total",
            unit="месяц аренды" if code == "deposit_months" else "RUB")
    return facts
