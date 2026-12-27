"""An inclusive total is an alternative to, never a sum with, its components."""
from decimal import Decimal
from .description_analysis import clauses
from .description_finance import payments

LABEL = "Коммунальные и эксплуатация вместе, ₽/мес."
COVERED = ("operating", "utilities")


def bundle_evidence(publications):
    result = []
    for pub in publications:
        pricing=pub.snapshot.get("pricing") or {}
        if "charges" in pricing:
            for term in pricing["charges"]:
                if term["key"]=="bundle":
                    result.append({**term,"fields":list(COVERED),"source":pub.source,"source_id":pub.source_id,
                                   "publication":pub.pk,"version":pub.version,"url":pub.snapshot.get("url"),
                                   "rule":"terms-2"})
            continue
        for fragment in clauses(pub.snapshot.get("description") or "", split_commas=False):
            if "эксплуатац" not in fragment.lower():
                continue
            for note in payments(fragment)[1]:
                if note["kind"] == "service_bundle":
                    result.append({**note, "source": pub.source, "source_id": pub.source_id,
                                   "publication": pub.pk, "version": pub.version,
                                   "url": pub.snapshot.get("url"), "rule": "bundle-1"})
    return result


def charges(p, request_obj=None):
    """Return display rows and outstanding questions; no queries during ranking."""
    evidence = p.bundle_sources
    parts = [getattr(p, k) for k in COVERED]
    total = p.service_bundle
    accepted = p.commercial_status == "confirmed"
    conflicts = set() if accepted else {r["key"] for r in p.listing_conflicts}
    issues = []
    if total is None and evidence and not accepted:
        amounts = set()
        from .charge_terms import cost
        from .business_fit import settings_for
        usage = None
        if request_obj and settings_for(request_obj).get("preferred")==["warehouse"]:
            usage = "warehouse"
        for row in evidence:
            if row.get("rule")=="terms-2":
                value=cost(row,p.area if p.area_scope!="division_unknown" else None,usage=usage)
                if value is not None:
                    amounts.add(value)
                elif row.get("condition") and usage!="warehouse":
                    issues.append("Ставка услуг зависит от назначения. Уточните условия для выбранного бизнеса")
                elif not row["period"]:
                    issues.append("Уточните период оплаты услуг")
                elif row["kind"]=="range":
                    issues.append(f'Диапазон услуг {row["value"]}–{row["high"]}. Уточните точную сумму')
                elif row["kind"]=="estimate":
                    issues.append(f'Услуги ориентировочно {row["value"]}. Уточните точную сумму')
                else:
                    issues.append("Уточните общий платёж за коммунальные услуги и эксплуатацию")
                continue
            value = Decimal(row["value"])
            if row["basis"] == "m2":
                if p.area is None or p.area_scope == "division_unknown":
                    issues.append("Неизвестна площадь блока для общей ставки услуг")
                    continue
                value *= p.area
            if row["period"] == "year":
                value /= 12
            amounts.add(value.quantize(Decimal(".01")))
        if len(amounts) == 1 and not issues:
            total = amounts.pop()
        elif len(amounts) > 1:
            issues.append("Конфликт общих платежей за коммунальные услуги и эксплуатацию")
    if total is not None or issues:
        if (conflicts.intersection(COVERED)
                or all(v is not None for v in parts) and sum(parts) != total
                or total is not None and any(v is not None and v > total for v in parts)):
            issues.append("Конфликт общей суммы и отдельных платежей за услуги")
        rows = [(LABEL, None if issues else total)]
    else:
        rows = []
        for field in COVERED:
            label = str(p._meta.get_field(field).verbose_name)
            value = getattr(p, field)
            if field in conflicts:
                issues.append("Конфликт источников — " + label)
                value = None
            elif value is None:
                rates = [] if accepted else [r for r in p.pricing.get("charges",[]) if r["key"]==field
                    and r["basis"]=="m2" and not r["period"] and r["kind"]=="exact" and r["currency"]=="RUB"]
                if rates:
                    for r in rates:
                        estimate=""
                        if p.area and p.area_scope!="division_unknown":
                            estimate=f' При месячном тарифе это {Decimal(r["value"])*p.area:.2f} ₽/мес.'
                        issues.append(f'Уточните период начисления по тарифу {r["value"]} ₽/м² ({label}).'+estimate)
                else:
                    issues.append(label)
            rows.append((label, value))
    label = str(p._meta.get_field("other_monthly").verbose_name)
    from .charge_terms import extras
    extra=extras(p,once=False)
    if extra and p.other_monthly:
        issues.append("Уточните состав прочих регулярных расходов во избежание повторного начисления")
    else:
        rows.extend(extra)
        issues.extend(name for name,v in extra if v is None)
    other=p.other_monthly
    if not accepted and any(r.get("all_recurring") for r in evidence):
        if other or any(v for _,v in extra):
            issues.append("Проверьте прочие платежи — в объявлении указана полная ставка")
        elif total==0 and not issues:
            label+=" (включены в ставку)"
            other=Decimal(0)
    if "other_monthly" in conflicts:
        issues.append("Конфликт источников — " + label)
        rows.append((label, None))
    elif other is not None:
        rows.append((label, other))
    return rows, list(dict.fromkeys(issues))
