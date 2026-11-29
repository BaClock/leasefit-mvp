"""First month's rent and the security deposit, separate from recurring costs."""

from decimal import Decimal
import re


def monthly_rent(p):
    if p.rent is not None:
        return p.rent
    if p.area_scope == "division_unknown" or p.area is None or p.rate is None:
        return None
    return p.area * p.rate


def effective_deposit(p):
    if p.deposit_months is not None:
        base = monthly_rent(p)
        return (base * p.deposit_months).quantize(Decimal(".01")) if base is not None else None
    return p.deposit


def deposit_month_count(text):
    value = " ".join(str(text or "").casefold().replace("ё", "е").split())
    words = {"один": "1", "одного": "1", "одна": "1", "одной": "1", "два": "2", "двух": "2", "три": "3", "трех": "3"}
    pattern = r"(?:(?:залог|депозит|обеспечительный платеж)\s*[:=-]?\s*)?(?:за\s+|в размере\s+)?(\d+(?:[.,]\d{1,2})?|один|одного|одна|одной|два|двух|три|трех)\s*(?:мес(?:яц(?:а|ев)?)?\.?|месячн(?:ая|ой|ую)\s+арендн(?:ая|ой|ую)\s+плат[ауы])(?:\s+аренды)?"
    match = re.fullmatch(pattern, value)
    if not match:
        return None
    months = Decimal(words.get(match[1], match[1]).replace(",", "."))
    return format(months, ".2f") if 0 < months <= 120 else None
