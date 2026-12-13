"""Bind amounts to payment mentions, rather than to an entire sentence."""
import re
from decimal import Decimal
from .listing_keywords import normalized_description

NUMBER = r"(?:\d{1,3}(?:[ .\u00a0\u202f]\d{3})+(?:,\d{1,2})?|\d{1,7}(?:[.,]\d{1,2})?)"
LABEL = re.compile(
    r"(?P<utilities>коммунальн\w*(?:\s+(?:плат[её]ж\w*|услуг\w*|расход\w*))?|коммунал\w*)"
    r"|(?P<operating>эксплуатаци(?:я|ю|и)|эксплуатационн\w*(?:\s+(?:плат[её]ж\w*|расход\w*))?)"
    r"|(?P<deposit>обеспечительн\w*\s+плат[её]ж\w*|залог\w*|депозит\w*)"
    r"|(?P<commission>комисси\w*)"
    r"|(?P<rent>арендн\w*\s+плат\w*|стоимость\s+аренды|цена\s+аренды|аренда|ставка)\b", re.I)
MONEY = re.compile(
    rf"(?<![\d.,])(?P<number>{NUMBER})\s*(?P<scale>тыс\.?|тысяч\w*)?\s*"
    r"(?P<currency>₽|руб(?:лей|ля|ль)?\.?|р\.|rub\b|usd\b|eur\b|[$€])", re.I)
MONTHS = re.compile(
    r"(?P<count>\d+(?:[.,]\d+)?|один|одна|одну|два|две|двух|три|тр[её]х|четыре|пять|шесть|полтора|полторы)"
    r"\s*(?:месячн\w*\s+(?:став\w*|аренд\w*\s+плат\w*)|мес(?:яц\w*)?\b)", re.I)
WORDS = {"один": 1, "одна": 1, "одну": 1, "два": 2, "две": 2, "двух": 2,
         "три": 3, "трех": 3, "четыре": 4, "пять": 5, "шесть": 6,
         "полтора": "1.5", "полторы": "1.5"}


def decimal(raw):
    compact=re.sub(r"\s", "", raw)
    if "." in compact and ("," in compact or re.fullmatch(r"\d{1,3}(?:[ .\u00a0\u202f]\d{3})+",raw)):
        compact=compact.replace(".", "")
    return Decimal(compact.replace(",", "."))


def payments(quote):
    """Return independently evidenced readings and unallocated source amounts."""
    text = normalized_description(quote).casefold().replace("ё", "е")
    labels = list(LABEL.finditer(text))
    amounts = list(MONEY.finditer(text))
    groups = []
    for label in labels:
        gap = text[groups[-1][-1].end():label.start()] if groups else ""
        if groups and re.fullmatch(r"\s*(?:и|/|\+|,|а\s+также)\s*", gap):
            groups[-1].append(label)
        else:
            groups.append([label])
    readings, notes, assigned = [], [], set()

    def emit(field, value, **extra):
        readings.append((field, {"value": value, "quote": quote, "currency": "RUB",
                                "basis": "premises", **extra}))

    for token in amounts:
        eligible = []
        for index, group in enumerate(groups):
            start, end = group[0].start(), group[-1].end()
            left, right = (end, token.start()) if end <= token.start() else (token.end(), start)
            if left > right:
                continue
            # A preceding price followed by '+ services' belongs to that price,
            # not to the subsequent service heading.
            if token.end() <= start and not re.fullmatch(r"\s*(?:(?:/\s*мес\.?|в\s+месяц)\s*)?[:–—-]?\s*", text[left:right]):
                continue
            if right-left > 100:
                continue
            # Another amount between a label and this amount owns that binding.
            if any(other is not token and other.start() >= left and other.end() <= right for other in amounts):
                continue
            if any(other is not group and other[0].start() >= left and other[-1].end() <= right for other in groups):
                continue
            eligible.append((right-left, index))
        if not eligible:
            notes.append({"kind": "unallocated_payment", "quote": quote,
                          "value": format(decimal(token['number']), '.2f'), "reason": "Не указан тип платежа"})
            continue
        _, index = min(eligible)
        group = groups[index]
        fields = list(dict.fromkeys(label.lastgroup for label in group))
        start = groups[index-1][-1].end() if index else 0
        end = groups[index+1][0].start() if index+1 < len(groups) else len(text)
        local = text[min(group[0].start(), token.start()):max(end, token.end())]
        value = decimal(token['number']) * (1000 if token['scale'] else 1)
        currency = token['currency'].upper()
        period = "year" if re.search(r"(?:в|/)\s*год|ежегод", local) else "month"
        basis = "m2" if re.search(r"(?:за|/)\s*(?:м[²2]|кв\.?\s*м\.?)", local) else "premises"
        uncertain = bool(re.search(r"(?:\bот|\bдо|около|примерно|не(?:\s+(?:менее|более))?)\s*$|\d\s*[-–—]\s*$", text[max(start, token.start()-30):token.start()]))
        uncertain = uncertain or bool(re.search(r"возмож\w*|может|обсужда\w*|ориентировоч\w*|планиру\w*", text[group[0].start():token.start()]))
        if (set(fields) == {"utilities", "operating"} and not uncertain
                and currency not in {"USD","EUR","$","€"}
                and not re.search(r"по\s+\d|кажд|сутк|день|недел|разов", local)):
            notes.append({"kind":"service_bundle", "fields":fields, "value":format(value, ".2f"),
                          "currency":"RUB", "period":period, "basis":basis, "quote":quote,
                          "reason":"Общий платёж за коммунальные услуги и эксплуатацию учитывается один раз."})
            for field in fields:
                emit(field, None, covered=True)
            assigned.add(index)
            continue
        if len(fields) > 1 or currency in {"USD", "EUR", "$", "€"}:
            reason = "Общая сумма нескольких платежей не распределена" if len(fields)>1 else "Сумма указана в другой валюте"
            notes.append({"kind": "unallocated_payment", "fields": fields, "value": format(value, '.2f'),
                          "currency": currency, "period": period, "basis": basis, "quote": quote, "reason": reason})
            for field in fields:
                emit(field, None, unknown=True, reason=reason)
                assigned.add(index)
            continue
        field = fields[0]
        if field == "rent" and basis == "m2":
            field = "rate"
        regular = field in {"rent", "rate", "utilities", "operating"}
        if regular and period == "year":
            value /= 12
        if regular and field != 'rate' and basis == 'm2':
            notes.append({'kind':'unallocated_payment', 'fields':[field], 'value':format(value,'.2f'),
                          'currency':'RUB','period':'month','basis':'m2','quote':quote,
                          'reason':'Указана ставка платежа за м², а не сумма за помещение. Уточните полную сумму.'})
            emit(field, None, unknown=True, period='month', basis='m2')
            assigned.add(index)
            continue
        if field == 'rent' and 'ставк' in group[0].group() and not re.search(r'(?:в|/)\s*(?:мес|год)', local):
            uncertain=True
        emit(field, None if uncertain else format(value, '.2f'),
             period="month" if regular else "once", source_period=period if regular else "once",
             basis=basis, conflicting=uncertain)
        assigned.add(index)

    for index, group in enumerate(groups):
        if index in assigned:
            continue
        fields = list(dict.fromkeys(label.lastgroup for label in group))
        start = group[0].start()
        end = groups[index+1][0].start() if index+1 < len(groups) else len(text)
        local = text[start:end]
        if index+1 < len(groups) and groups[index+1][0].lastgroup == "rent":
            local += groups[index+1][0].group()
        prefix = text[max(0, start-20):start]
        if fields == ["deposit"] and (months := MONTHS.search(local)):
            count = months['count'].replace('ё', 'е')
            value = Decimal(str(WORDS[count])) if count in WORDS else decimal(count)
            emit("deposit_months", format(value, '.2f'), period="once", basis="rent_months")
        elif re.search(r"\bбез\s*$", prefix) or re.match(r"\w+(?:\s+плат[её]ж\w*)?\s*[:=–—-]?\s*(?:нет|отсутствует)\b", local):
            for field in fields:
                emit(field, "0.00", period="once" if field in {"commission", "deposit"} else "month")
        elif re.search(r"не\s+(?:указан|включен|вход)|отдельно|сверх|%", local):
            for field in fields:
                emit(field, None, unknown=True, reason="Сумма в рублях требует уточнения")
        elif any(field in {"utilities", "operating"} for field in fields) and re.search(r"включен\w*\s+(?:в\s+)?(?:аренд|ставк|стоимост[ьи]\s+аренд)|вход\w*\s+в\s+аренд", local):
            for field in fields:
                if field in {"utilities", "operating"}:
                    emit(field, "0.00", period="month", reason="Включено в аренду; не начисляется повторно")
    return readings, notes
