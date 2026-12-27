"""Financial evidence for display and eligibility. Unknown is never an invoice."""
import re
from decimal import Decimal
from .charge_terms import cost, NAMES, required
from .service_charges import COVERED, LABEL

STATES = {
    "review": "Требует уточнения", "known": "Известно", "included": "Включено", "absent": "Отсутствует",
    "unmentioned": "Не упоминается", "separate": "Оплачивается отдельно",
    "metered": "По фактическому потреблению", "estimate": "Ориентировочно",
    "range": "Диапазон", "conditional": "Условно", "conflict": "Противоречие",
}


def state_for(amount, terms, conflict=False):
    if conflict:
        return "conflict"
    if amount is not None:
        if amount:
            return "known"
        return "included" if any(t["kind"] == "included" and not re.search(
            r"\bнет\b|отсутств|не взима|без дополнительных", t["quote"]
        ) for t in terms) else "absent"
    if not terms:
        return "unmentioned"
    if any(t["condition"] or t["kind"] == "conditional" for t in terms):
        return "conditional"
    if any(re.search(r"счетчик|прибор\w* учета|потреблен|по факту", t["quote"]) for t in terms):
        return "metered"
    kinds = {t["kind"] for t in terms}
    if len(kinds) > 1:
        return "conflict"
    if kinds <= {"range", "estimate"}:
        return next(iter(kinds))
    return "separate"


def component(key, label, amount, terms, area, conflict=False):
    state = state_for(amount, terms, conflict)
    low = high = amount
    estimate = None
    if len(terms)==1 and terms[0].get("condition")=="seasonal" and state=="conditional":
        high=cost(dict(terms[0],condition=""),area)
        low=Decimal(0)
    if state in ("range", "estimate"):
        bounds = {(cost(dict(t, kind="exact", value=t["value"]), area),
                   cost(dict(t, kind="exact", value=t["high"]), area) if t.get("high") else None)
                  for t in terms if t.get("value") is not None}
        if len(bounds) == 1:
            first, last = next(iter(bounds))
            if state == "estimate":
                estimate = first
            elif first is not None and last is not None and first <= last:
                low, high = first, last
        elif len(bounds) > 1:
            state = "conflict"
    return dict(key=key, label=label, state=state, status=STATES[state], amount=amount,
                minimum=low, maximum=high, estimate=estimate,
                evidence=list(dict.fromkeys(t["quote"] for t in terms)),
                included_amounts=list(dict.fromkeys(t["included_amount"] for t in terms if t.get("included_amount"))),
                seasonal=any(t.get("winter") or t.get("condition") == "seasonal" for t in terms))


def breakdown(p, monthly, once, budget, missing, conflict):
    manual = p.commercial_status == "confirmed"
    area = p.area if p.area_scope != "division_unknown" else None
    terms = {}
    if not manual:
        for t in (p.pricing or {}).get("charges", []):
            if required(t):
                terms.setdefault(t["key"], []).append(t)
        if p.bundle_sources:
            terms["bundle"] = [t for t in p.bundle_sources if t.get("rule") == "terms-2"]
    names = {str(p._meta.get_field(k).verbose_name): k for k in (*COVERED, "other_monthly", "deposit", "commission")}
    names.update({v: k for k,v in NAMES.items()})
    names[LABEL] = "bundle"
    names["Базовая аренда"] = "rent"
    names["НДС сверх базы"] = "vat_mode"
    conflicts = set() if manual else {r["key"] for r in p.listing_conflicts}
    def make(label, value):
        key = names.get(str(label).split(" — ")[0].removesuffix(" (включены в ставку)"), str(label))
        bad = key in conflicts or "конфликт" in label.lower()
        if key == "vat_mode" and not manual:
            bad |= any("Конфликт сведений об НДС" in message for message in missing)
        if key == "rent":
            bad = conflict or p.commercial_status == "conflict"
        if key == "bundle" and value is None:
            bad |= any("Конфликт" in msg for msg in missing)
        line = component(key, str(label), value, terms.get(key, []), area, bad)
        if (key == "rent" and value is None and not manual and p.pricing.get("state") == "review"
                and p.commercial_status != "conflict" and p.pricing.get("reason")
                and all(r.get("key") == "rent" and r.get("label") == p.pricing["reason"]
                        for r in p.listing_conflicts if r.get("key") in {"area", "area_sqm", "rent", "rate"})):
            line.update(state="review", status=STATES["review"], evidence=[p.pricing["reason"]])
        if key == "other_monthly" and "(включены в ставку)" in label:
            line.update(state="included", status=STATES["included"])
        if key == "vat_mode" and p.vat_mode in ("included","excluded") and not bad:
            state = "included" if p.vat_mode == "included" else "known" if value is not None else "separate"
            line.update(state=state,status=STATES[state])
        return line

    lines = [make(*row) for row in monthly]
    start = [make(*row) for row in once]
    if "other_monthly" not in {line["key"] for line in lines}:
        lines.append(component("other_monthly","Прочие регулярные расходы",None,[],area))
    # VAT exemption alone supplies no evidence of any rent or service amount.
    counted = lines[:len(monthly)]
    def total(field):
        values = [x[field] for x in counted if x[field] is not None and
                  (x["key"] != "vat_mode" or x[field])]
        return sum(values,Decimal(0)).quantize(Decimal(".01")) if values and (counted[0][field] is not None or any(values)) else None
    known = total("amount")
    minimum = total("minimum")
    maximum = total("maximum") if all(x["maximum"] is not None for x in counted) else None
    approximate = total("estimate")
    estimate = (known or 0) + approximate if approximate is not None else None
    reserve = budget-known if known is not None and budget is not None else None
    positive = any(x["state"] == "separate" and x["evidence"] and any(
        re.search(r"отдельно|сверх|дополнительно|доплат|арендатор (?:оплачивает|платит)|оплачива\w* арендатор\w*|за счет арендатора", q) for q in x["evidence"]
    ) for x in counted)
    return dict(expenses=lines, initial_expenses=start, known_monthly=known,
                minimum_monthly=minimum, maximum_monthly=maximum, estimated_monthly=estimate,
                full_monthly=known if not missing else None, budget_reserve=reserve,
                extra_required=positive,
                budget_risk=bool(budget and minimum is not None and minimum <= budget and (
                    maximum is not None and maximum > budget or
                    maximum is None and minimum >= budget * Decimal(".9"))))
