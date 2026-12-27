"""Reconcile rental quotes before projecting a publication onto a property."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from html import unescape
import re
from .listing_keywords import normalized_description

CENT = Decimal(".01")
DIVISOR = {"month": 1, "quarter": 3, "year": 12}
NUMBER = r"(?:\d{1,3}(?:[ .]\d{3})+(?:,\d{1,2})?|\d{1,12}(?:[.,]\d{1,2})?)"
SQUARE = r"(?:м\s*\^?\s*[²2?]|кв\.?\s*м(?:етр\w*)?\.?|квадрат(?:н\w*\s+метр\w*|а)?|метр(?:а)?)"
BASIS = rf"(?:(?:/|за|с|на)\s*(?:1\s*)?{SQUARE})"
CURRENCY = r"(?:₽|руб(?:\.|лей|ля|ль)?|р\.?(?![а-я])|€|\$|usd|eur|rub)"
QUOTE = re.compile(
    rf"(?<![\d.,])(?P<number>{NUMBER})(?!\d)\s*(?P<scale>млн\.?|миллион\w*|тыс\.?|тысяч\w*|т\.?\s*(?=р(?:\.|\b))|[кk](?![а-яa-z0-9]))?\s*"
    rf"(?P<currency>{CURRENCY})?\s*(?P<unit>{BASIS})?"
)
PERIODS = {
    "hour":r"почасов|(?:за|в|/)\s*час\b",
    "day":r"посуточ|(?:за|в|/)\s*(?:сут|день)|ежедневн",
    "week":r"(?:за|в|/)\s*недел",
    "quarter":r"ежекварт|(?:за|в|/)\s*кварт",
    "year":r"ежегод|годов|(?:за|в|/)\s*год",
    "month":r"ежемес|помесяч|(?:за|в|/)\s*мес",
}
OWNER = re.compile(r"(?P<other>[oо][pр][eе][xх]|клининг\w*|уборк[ауи]|интернет|вывоз (?:снега|мусора)|коммун\w*|эксплуатац\w*|обслужив\w*|комисси\w*|депозит\w*|залог\w*|охран[ау]|электрич\w*|продаж\w*|парковк\w*|аванс\w*|обеспечительн\w*|услуг\w*|ремонт\w*|отоплен\w*)|(?P<rent>аренд(?!атор|одатель)\w*|ставк\w*|общая стоимость|сдается|сдаем)")


def clean(text):
    from .claim_context import offer_text
    text=offer_text(str(text or ""))
    text = re.sub(r"<[^>]{1,250}>", " ", unescape(str(text or "")))
    text = re.sub(r"(?<=[а-яё])(?=[А-ЯЁ][а-яё]{2})", ". ", text)
    text = re.sub("usd|eur|rub", lambda m: {"usd":"$","eur":"€","rub":"₽"}[m[0].lower()], text, flags=re.I)
    return " ".join(normalized_description(text).split())


def number(value):
    if value is None:
        return None
    s = str(value).strip().replace(" ", "")
    if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?", s):
        s = s.replace(".", "")
    try:
        v = Decimal(s.replace(",", "."))
        return v if v.is_finite() and 0 <= v < 10**12 else None
    except InvalidOperation:
        return None


def money(value):
    return format(Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP), "f") if value is not None else None


def period(text):
    return next((k for k, rx in PERIODS.items() if re.search(rx, text)), "")


def currency(token):
    return {"$":"USD", "€":"EUR"}.get(token, "RUB")


# Normalize only inside a price expression. A bare area is not a quotation.
RATE_PREFIX = re.compile(
    rf"(?P<lead>(?:за|на|стоимость|цена)\s*(?:1\s*|один\s+|одного\s+|каждый\s+)?{SQUARE}"
    rf"|(?:1|один)\s*{SQUARE}\s+стоит)"
    rf"(?:\.(?=\s*[:=—–-]))?\s*(?P<term>(?:в |за )(?:месяц|год|квартал)|ежемесячно|ежегодно)?\s*"
    rf"(?:составля\w*|стоит|равна|просят|платят|запрашивают)?\s*[:=—–-]?\s*"
    rf"(?P<price>(?:(?:от|до|около)\s+)?{NUMBER}(?:\s*(?:до|[-–—])\s*{NUMBER})?"
    rf"\s*(?:тыс\.?\s*)?(?:{CURRENCY})?)(?!\d|\s*(?:кв\.?\s*м|м[²2]|квт|этаж|лет|год[а-я]+))"
)


def quote_text(text):
    text = re.sub(r"(?<=\d)р(?=за\s*(?:кв|м[²2]))", "р ", clean(text))
    text = re.sub(r"(?<=м)(?:�|Â²|â²|&sup2;)", "²", text)
    # A damaged sign is currency only immediately before a square-metre basis.
    text = re.sub(r"(?<=\d)\s*[?�](?=\s*(?:/\s*(?:м[2²?�]|кв\.?\s*м)|(?:за|на)\s*(?:1\s*)?м[?�]|за\s+квадрат\b))", " ₽", text)
    # Some feeds replace both the currency sign and superscript with '?'.
    # Only repair a paired rate + total. Else '?' may terminate a clause,
    # for example before a separate maintenance charge.
    text = re.sub(
        rf"(?<=\d)\s*\?(\s*{BASIS}\s+в\s+месяц\s*[-–—=]\s*{NUMBER})\s*\?(?=\s*в\s+месяц)",
        r" ₽\1 ₽", text,
    )
    # Keep period information on either side while giving the amount one owner.
    def rewrite(m):
        head = m["lead"]
        if head.startswith(("за", "на")) and re.search(
            rf"(?:{CURRENCY}|\d)\s*$", text[max(0, m.start()-13):m.start()]
        ):
            return m[0]
        return " " + (m["term"] + " " if m["term"] else "") + m["price"].strip() + " за м² "
    text = RATE_PREFIX.sub(rewrite, text)
    text = re.sub(rf"({CURRENCY})\s*(/(?:мес|год|кварт)\.?)\s*({BASIS})", r"\1 \3 \2", text)
    return re.sub(rf"({CURRENCY})\s*(?:1\s*)?({SQUARE})(?![а-я0-9])", r"\1 за \2", text)


def mentions(text):
    text = quote_text(text)
    for m in QUOTE.finditer(text):
        left = re.split(r"[;!?]|\.(?:\s+|$)", text[max(0,m.start()-90):m.start()])[-1]
        right = text[m.end():m.end()+52]
        tail = re.split(r"[;,!?]|\.\s+|\d", right, maxsplit=1)[0]
        if re.match(r"\s*(?:(?:в|за|/)\s*(?:час|месяц|год|квартал)\s+)?за\s+(?:уборку|клининг|вывоз|охрану|интернет|парковку)\b", right):
            continue
        if re.search(r"\b(?:охран\w*|уборк\w*|клининг\w*|коммунальн\w*|интернет)\b[^;.!?]*не включен\w* в (?:аренду|ставку)[^;.!?]*за (?:нее|него|них)\s*$",left):
            continue
        owners = list(OWNER.finditer(left))
        label = owners[-1].lastgroup if owners else ""
        if re.search(r"(?:уборк[ауи]|интернет|вывоз мусора|охран[ау])[^,;.!?]{0,45}арендатор\w*\s+(?:платит|оплачивает)\s*$", left):
            continue
        if re.search(r"(?:уборк[ауи]|вывоз) снега[^;.!?]{0,35}арендатор не оплачивает\s*$",left):
            continue
        # A completed inclusion clause can precede a separate rental quote.
        if label == "other" and m["unit"] and re.search(
            r"включен[аоы]?\s+в\s+стоимость\s*,\s*$", left[owners[-1].end():]
        ):
            label = ""
        if re.search(r"(?:тариф управляющей компании|для собственника|расходы собственника)\s*(?:для собственника)?\s*[:—–-]?\s*$",left):
            continue
        if label == "other" or re.search(r"(?:налог|счетчик|интернет|вывоз|платеж за свет)\w*.{0,14}$", left):
            continue
        if not any(m[k] for k in ("currency","scale","unit")):
            if not (label == "rent" and period(tail)):
                continue
        unit = "m2" if m["unit"] or re.search(BASIS+r"\s*[:=—-]?\s*$",left) else "whole"
        if unit=="whole" and not label and not (re.search(r"\bна (день|сутки|час|месяц|неделю|год)\s*[:—–=-]?\s*$",left) or period(tail) or "за все помещение" in tail):
            continue
        if re.search(r"\d[,.]\d[,.]\d",left[-8:]+m["number"]):
            continue
        if re.match(r"(?:м[²2]|кв\.?\s*м|%|квт|этаж)",right):
            continue
        scale = (m["scale"] or "")[:1]
        value = number(m["number"])
        if value is None:
            continue
        if scale in ("к","k") and (label!="rent" or re.match(r"\s*(?:\.?\s*\d|вт|ва|м\b|омнат)",right)
                or m.start("scale")!=m.end("number") and not (m["currency"] or period(tail))):
            continue
        value *= {"м":1000000, "т":1000, "к":1000, "k":1000}.get(scale,1)
        shape = "exact"
        lower = re.search(rf"({NUMBER})\s*(?:[-–—]|до)\s*$",left)
        if lower:
            shape = "range"
        elif re.search(r"\bот\s*$",left):
            shape = "from"
        elif re.search(r"\bдо\s*$",left):
            shape = "to"
        elif re.search(r"(?:около|примерно|ориентир\w*|~)\s*$",left):
            shape = "estimate"
        # In parallel quotes the prefix closest to this amount wins.
        # Do not borrow the term from a preceding amount across a comma.
        head = re.split(r"(?<!\d),|,(?!\d)",left)[-1]
        local_period = re.search(r"\bна (день|сутки|час|месяц|неделю|год)\s*[:—–=-]?\s*$",head)
        term = period(tail) or ({"день":"day","сутки":"day","час":"hour","месяц":"month",
                                "неделю":"week","год":"year"}[local_period[1]] if local_period else period(head[-34:]))
        yield dict(source="description", value=money(value), currency=currency(m["currency"]),
                   unit=unit, period=term, kind=shape, low=money(number(lower[1])) if lower else None,
                   quote=text[max(0,m.start()-24):m.end()+len(tail)].strip())


def calculate(row, area):
    divisor = DIVISOR.get(row["period"])
    if not divisor or row["currency"] != "RUB" or row["kind"] != "exact":
        return None
    multiplier = number(area) if row["unit"] == "m2" else Decimal(1)
    if not multiplier or row["unit"] not in ("m2","whole"):
        return None
    return Decimal(row["value"]) * multiplier / divisor


PARTIAL_PERIOD = re.compile(
    r"(?:\b(?:цена|стоимость|ставка|аренда|плата)\s+(?:(?:указан[ао]?|приведен[ао]?|рассчитан[ао]?)\s+)?"
    rf"|(?<![\d.,]){NUMBER}\s*{CURRENCY}\s*)"
    r"за\s+(?:полмесяца|половину месяца|(?:две|2) недели|(?:[1-9]|1\d|2[0-7]) (?:день|дня|дней|суток|сутки))\b"
    r"(?!\s+до\b)")
FULL_PERIOD = re.compile(
    rf"\b(?:(?:за|на)\s+(?:(?:весь|полный|целый)\s+)?|(?:полный|весь|целый)\s+)месяц\s*(?:будет|стоит|составит|обойдется в)?"
    rf"\s*[:—–=-]?\s*({NUMBER})\s*(тыс\w*)?")


def partial_month(text,raw,rows):
    partial=PARTIAL_PERIOD.search(text)
    if not partial:
        return None
    from .claim_context import around, belongs_to_service
    if belongs_to_service(*around(text,partial)):
        return None
    quotes=[m for m in FULL_PERIOD.finditer(text) if not belongs_to_service(*around(text,m))]
    # A currency-bearing short quote can also be matched by mentions().
    rows[:]=[r for r in rows if not (r["unit"]=="whole" and not r["period"] and
             number(r["value"])==raw and number(re.split(CURRENCY,partial[0],1)[0])==raw)]
    detail=dict(quote=partial[0],price=money(raw),source="description")
    if quotes:
        detail["full_month"]=True
    for match in quotes:
        value=money(number(match[1])*(1000 if match[2] else 1))
        rows.append(dict(source="description",period="month",kind="exact",unit="whole",
                         currency="RUB",value=value,quote=match[0]))
    return detail


def resolve(snapshot):
    """Missing API units are weak evidence. Never take the cheapest quote."""
    raw = number(snapshot.get("price"))
    area = number(snapshot.get("area"))
    from .rent_schedule import read
    residual, schedule = read(clean(snapshot.get("description")),raw,area)
    stages = schedule.get("schedule",[])
    from .claim_context import subject, duration, LONG
    offer = subject(residual)
    rent_text, durations = duration(residual)
    # Do not let an amenity on the preceding line own a new currency rate.
    source=snapshot.get("description") or ""
    if not (durations or schedule):
        if re.search(r"\n\s*\d",source):
            # Keep a heading such as "аренда в месяц —" bound to the rate,
            # but separate a preceding amenity or house number.
            def boundary(m):
                lead=normalized_description(source[:m.start()].split("\n")[-1]).strip()
                if re.search(r"(?:аренд\w*|ставк\w*|оплат\w*|цена|стоимость|тариф|коммунальн\w*|эксплуатац\w*)[^.!?]{0,22}$",lead):
                    return " "
                return "; "
            source=re.sub(rf"\n\s*(?={NUMBER}\s*(?:{CURRENCY}|p)\s*{BASIS})",boundary,source,flags=re.I)
    rows = list(mentions(rent_text if durations or schedule else source))
    short = any(f["scope"]=="unit" and f["mode"] not in ("negated","past") for f in durations)
    short_rows = [r for r in rows if r["period"] in ("hour","day","week")]
    monthly = [r for r in rows if r["period"]=="month" and "мес" in r["quote"]]
    mixed = bool((short or short_rows) and (monthly or LONG.search(rent_text)
                 or any(f["mode"]=="conditional" and f["scope"]=="unit" for f in durations)))
    if mixed:
        rows = [r for r in rows if r not in short_rows]
        if monthly and any(number(r["value"])==raw for r in short_rows):
            raw = None  # API advertises the short booking, not the long lease.
    api_unit = clean(snapshot.get("price_unit"))
    api_period = clean(snapshot.get("price_period"))
    api_currency = str(snapshot.get("price_currency") or "RUB").upper()
    if api_currency in ("РУБ","РУБ.","₽","RUR"):
        api_currency = "RUB"
    term = period(api_period) or period(clean(snapshot.get("details",{}).get("rent_period")))
    fraction=partial_month(rent_text,raw,rows)
    from .claim_context import prohibited_uses
    restrictions=prohibited_uses(snapshot.get("description"))
    if fraction and not term and not api_period:
        raw=None
    if api_period and not term:
        term = "other"
    matched = [r for r in rows if number(r["value"]) == raw]
    explicit = next((r for r in matched if r["unit"]=="m2"), None)
    if api_unit:
        unit = "m2" if re.search(SQUARE,api_unit) else "whole" if re.search("помещ|объект|целиком",api_unit) else "other"
    else:
        unit = "m2" if explicit else "whole"
    if not term and matched:
        term = next((r["period"] for r in matched if r["period"]), "")
    if not term and unit=="whole":
        term = "month"
    # An explicit monthly total can establish the period of a matching bare rate.
    if unit=="m2" and not term and raw is not None and area:
        matched_periods = {r["period"] for r in rows if r["unit"]=="whole" and r["period"] in DIVISOR
                           and number(r["value"])==raw*area and r["kind"]=="exact"}
        if len(matched_periods)==1:
            term=matched_periods.pop()
    if raw is not None:
        rows.insert(0,dict(source="api",value=money(raw),unit=unit,period=term,currency=api_currency,kind="exact"))
    secondary = number(snapshot.get("src_price_sqm"))
    if secondary is not None:
        rows.append(dict(source="api_sqm",value=money(secondary),unit="m2",
                         period=period(clean(snapshot.get("src_price_sqm_period"))),currency=api_currency,kind="exact"))
    # Linked alternatives describe the same lease period. An isolated rate
    # without a period still requires clarification.
    alternatives = (len(rows) == 2 and raw is None and {r["unit"] for r in rows} == {"whole","m2"}
                    and re.search(r"\d\s*(?:₽|руб\w*\.?)\s+или\s+\d", clean(snapshot.get("description"))))
    for row in rows:
        if not row["period"] and row["source"]=="description":
            if row["unit"]=="whole" or (term in DIVISOR and (api_period or row in matched)):
                row["period"] = term or "month"
            elif alternatives:
                row["period"] = next(r["period"] or term for r in rows if r["unit"]=="whole")
            elif area and raw is not None and number(row["value"])*area==raw and unit=="whole":
                row["period"] = term
        row["monthly"] = money(calculate(row,area))
    result = dict(state="missing", evidence=rows, area=money(area), rent=None, rate=None, monthly=None)
    result.update(schedule)
    if restrictions:
        result["restrictions"]=restrictions
    if fraction:
        result["partial_period"]=fraction
        if not fraction.get("full_month"):
            return dict(result,state="review",reason="Указана цена за часть месяца. Уточните ставку за полный месяц.")
    if offer:
        result["subject"]=offer
    if durations:
        result["durations"]=durations
    if mixed and short_rows:
        result["short_quotes"]=short_rows
    if not rows and not stages:
        return result
    reasons = []
    if stages and (raw is None or money(raw) not in {s["value"] for s in stages}
                   or unit!="whole" or term!="month" or api_currency!="RUB"):
        reasons.append("Уточните ставку и единицу расчёта по графику аренды")
    for m in re.finditer(rf"({NUMBER})\s*{CURRENCY}\s*(?:за|/)\s*(?:одно |рабочее |паллето-?)?место\b",clean(snapshot.get("description"))):
        if raw is None or number(m[1])==raw:
            reasons.append("Цена за одно место. Уточните стоимость помещения целиком")
            break
    if mixed and not monthly and not api_period:
        reasons.append("Уточните ставку именно для долгосрочной аренды")
    if (short and not mixed) or any(r["period"] in ("day","hour","week") for r in rows):
        reasons.append("Краткосрочная аренда. Нужны условия долгосрочной аренды")
        result["short_term"] = True
    if any(r["currency"]!="RUB" for r in rows):
        reasons.append("Валюта отличается от рубля")
    if any(r["kind"]!="exact" for r in rows):
        reasons.append("Указана граница, диапазон или ориентировочная цена")
    if any(r["unit"]=="other" or r["period"]=="other" for r in rows):
        reasons.append("Неизвестны единица или период аренды")
    # Compare the independent platform total with every explicit meter
    # quote. A missing billing period is never assumed to be monthly.
    if raw and area and unit=="whole" and term=="month" and api_currency=="RUB":
        for row in rows:
            if (row["source"]!="description" or row["unit"]!="m2" or row["kind"]!="exact"
                    or row["currency"]!="RUB" or row["period"] not in ("",*DIVISOR)):
                continue
            net=number(row["value"])*area/DIVISOR.get(row["period"],1)
            if abs(net-raw)<=CENT:
                continue
            from .tax_terms import combine, evidence
            vat=combine(list(evidence(snapshot.get("description"),"description"))).get("rent",{})
            if (len(rows)==2 and vat.get("mode")=="excluded" and vat.get("rate") and
                    money(net*(1+number(vat["rate"])/100))==money(raw)):
                # Platform quotes the gross total. Charge VAT only on the net base.
                rows[0].update(net=money(net), monthly=money(net))
                row.update(period=row["period"] or "month",monthly=money(net))
                break
            row["monthly_candidate"]=money(net)
            result["state"]="conflict"
            suffix=" при месячной ставке" if not row["period"] else ""
            reasons.append(f'Площадка указывает {money(raw)} ₽. По описанию {row["value"]} ₽/м² '
                           f'на {area} м² дают {money(net)} ₽ в месяц{suffix}. Уточните цену и период')
    totals = {Decimal(r["monthly"]) for r in rows if r["monthly"] is not None}
    if len(totals)>1 and max(totals)-min(totals)>CENT:
        result["state"]="conflict"
        reasons.append("Размеры месячной аренды в источниках расходятся")
    possible = [r for r in rows if r["period"] in DIVISOR and r["unit"]!="other"]
    if not possible or any(not r.get("monthly_candidate") and not r["period"] and r["source"]!="api_sqm" for r in rows):
        reasons.append("Уточните период ставки аренды")
    # A low implied unit rate triggers clarification only when the unit is
    # inferred. Keep explicit total quotes and the original source for review.
    if (raw and area and raw / area < 100 and not api_unit
            and unit == "whole" and not any(
                r["unit"] == "whole" and r["kind"] == "exact" and r["period"] == "month"
                and re.search(r"в месяц|/мес|ежемес|за все помещение|за весь объект", r["quote"])
                for r in matched)):
        reasons.append("Подозрительно низкая сумма. Уточните, указана цена за объект или за м²")
        result["unit_uncertain"] = True
    if reasons:
        result.update(state="conflict" if result["state"]=="conflict" else "review", reason=". ".join(reasons))
        return result
    choice = possible[0]
    value = Decimal(choice.get("net",choice["value"]))
    divisor = DIVISOR[choice["period"]]
    if value >= 10**12 or any(x >= Decimal("999999999999.995") for x in totals):
        return dict(result,state="review",reason="Стоимость выше предела расчёта")
    key = "rate" if choice["unit"]=="m2" else "rent"
    result[key]=money(value/divisor)
    result.update(state="exact" if choice["monthly"] else "review",monthly=choice["monthly"],
                  formula=f"{value}" + (f" × {area}" if key=="rate" else "") + f" / {divisor}",
                  selected=choice)
    if not choice["monthly"]:
        result["reason"]="Неизвестна площадь сдаваемого блока"
    return result


def apply(snapshot):
    from .offer_area import apply_area, attach_options
    areas = apply_area(snapshot)
    layouts = set(re.findall(r"\b(свободная|открытая|кабинетная) планировка\b",clean(snapshot.get("description"))))
    if len(layouts)==1 and not snapshot.get("commercial_layout"):
        snapshot["commercial_layout"]=layouts.pop()
    data = resolve(snapshot)
    rounding=areas.get("rounding")
    if rounding and data.get("state")=="conflict":
        for row in data.get("evidence",[]):
            if row.get("monthly_candidate"):
                alt=number(rounding["description"])*number(row["value"])/DIVISOR.get(row["period"],1)
                data["reason"]=data["reason"].rstrip(".")+f'. По площади из описания {rounding["description"]} м² возможно {money(alt)} ₽/мес.'
    attach_options(areas, data)
    from .charge_terms import project
    project(snapshot,data)
    from .tax_terms import project as project_tax
    project_tax(snapshot, data)
    snapshot["pricing"] = data
    if data["state"]=="missing":
        return snapshot
    if data["state"]=="conflict":
        # Preserve the source amount in history. Projection is blocked by listing_conflicts.
        return snapshot
    for field in ("rent","rate"):
        snapshot[field]=data[field]
        snapshot["description_analysis"]["card"].pop(field,None)
    return snapshot
