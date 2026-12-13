"""First month's rent and the security deposit, separate from recurring costs."""

from decimal import Decimal
import re


def monthly_rent(p):
    if p.rent is not None:
        return p.rent
    if p.area_scope == "division_unknown" or p.area is None or p.rate is None:
        return None
    from .offer_price import calculate, money
    price = getattr(p, "pricing", {}) or {}
    if price.get("selected") and price.get("rate") == money(p.rate):
        return Decimal(money(calculate(price["selected"], p.area)))
    return Decimal(money(p.area * p.rate))


def effective_deposit(p):
    months = effective_deposit_months(p)
    if months is not None:
        base = monthly_rent(p)
        return (base * months).quantize(Decimal(".01")) if base is not None else None
    if p.deposit is None:
        from .charge_terms import proportion
        return proportion(p,"deposit",monthly_rent(p))
    return p.deposit


def effective_deposit_months(p):
    if p.deposit_months is not None:
        return p.deposit_months
    if p.deposit is not None or p.commercial_source_type != "listing" or p.commercial_status in {"confirmed", "conflict"} or not p.pk:
        return None
    if any(row["key"] in {"deposit", "deposit_months"} for row in p.listing_conflicts):
        return None
    projected = getattr(getattr(p, "listing", None), "projected", {})
    if any(projected.get(key) is not None for key in ("deposit", "deposit_months")):
        return None  # An employee cleared the previously imported value.
    publications = getattr(p, "fit_publications", None)
    if publications is None:
        publications = getattr(p, "_payment_publications", None)
    if publications is None:
        publications = list(p.publications.all())
        p._payment_publications = publications
    # Legacy imports retain their original terms in publication snapshots.
    # Parse unanimous month terms without rewriting historical cards or versions.
    counts = {
        Decimal(count) for pub in publications if pub.active
        if (count := deposit_month_count(pub.fit_deposit if hasattr(pub,"fit_deposit") else pub.snapshot.get("deposit_text"))) is not None
    }
    return next(iter(counts)) if len(counts) == 1 else None


def deposit_month_count(text):
    value = " ".join(str(text or "").casefold().replace("ё", "е").split())
    words = {"один": "1", "одного": "1", "одна": "1", "одной": "1", "два": "2", "двух": "2", "три": "3", "трех": "3"}
    pattern = r"(?:(?:залог|депозит|обеспечительный платеж)\s*[:=-]?\s*)?(?:за\s+|в размере\s+)?(\d+(?:[.,]\d{1,2})?|один|одного|одна|одной|два|двух|три|трех)\s*(?:мес(?:яц(?:а|ев)?)?\.?|месячн(?:ая|ой|ую)\s+арендн(?:ая|ой|ую)\s+плат[ауы])(?:\s+аренды)?"
    match = re.fullmatch(pattern, value)
    if not match:
        return None
    months = Decimal(words.get(match[1], match[1]).replace(",", "."))
    return format(months, ".2f") if 0 < months <= 120 else None
