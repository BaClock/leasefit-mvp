"""Payments own only their local amount. Retain the source clause for review."""
import re
from decimal import Decimal
from .offer_price import clean, NUMBER, money, number, period, BASIS, DIVISOR
from .description_finance import MONTHS, WORDS

NAMES = {
    "internet":"Интернет и связь", "snow":"Уборка снега", "grounds":"Уборка территории", "cleaning":"Клининг", "heat": "Отопление", "electricity": "Электричество", "water": "Водоснабжение",
    "security": "Охрана", "waste": "Вывоз мусора", "parking": "Парковка",
    "other": "Прочие обязательные платежи", "advance": "Аванс", "repair": "Первоначальный ремонт",
    "adaptation": "Адаптация помещения", "connection": "Подключение оборудования",
    "initial": "Другие разовые платежи",
}
CORE = {"utilities","operating","bundle"}
ONCE = {"deposit","commission","advance","repair","adaptation","connection","initial"}
UTIL = r"коммунальн\w*(?:\s+(?:платеж\w*|услуг\w*|расход\w*))?|коммуналк\w*|ку\b"
OPER = r"(?:[oо][pр][eе][xх]|эксплуатационн\w*(?:\s+(?:расход\w*|платеж\w*|услуг\w*))?|эксплуатаци[яию]|обслуживани[ея](?: здания)?)"
LABELS = {
    "bundle":rf"(?:{UTIL})\s*(?:и|/|\+)\s*(?:{OPER})|(?:{OPER})\s*(?:и|/|\+)\s*(?:{UTIL})",
    "utilities":UTIL, "operating":OPER, "services":r"услуги\b",
    "snow":r"(?:уборк[ауи]|вывоз[ау]?|чистк[ауи]) снега", "grounds":r"уборк[ауи] территории",
    "internet":r"интернет(?:а)?\b(?=\s*(?:за счет|[:=—–-]?\s*\d+\s*(?:₽|руб|р\.|\d)|оплачива|отдельно|по желанию|по договору|сверх))",
    "cleaning":r"клининг\w*|уборк[ауи] (?:здания|помещения)|уборк[ауи](?=\s+\d[\d ]*\s*(?:₽|руб))", "heat":r"отоплени[ея]", "electricity":r"электричеств[оа]|электроэнерги[яию]",
    "water":r"водоснабжени[ея]", "security":r"охран[ауы]", "waste":r"вывоз мусора",
    "parking":r"парковк[аиу]|парковочно[ео] место|машино-?место", "other":r"(?:иные|прочие|другие|дополнительные|дополнительных) (?:обязательные |ежемесячные )?(?:платежи|платежей|расходы)",
    "deposit":r"залог\w*|депозит\w*|обеспечительн\w* платеж\w*",
    "commission":r"комисси[яию]", "advance":r"аванс\w*|предоплат\w*",
    "repair":r"первоначальный ремонт", "adaptation":r"адаптация помещения",
    "connection":r"подключение оборудования", "initial":r"(?:прочие|другие) разовые (?:платежи|расходы)",
    "rent":r"ставка аренды|арендная плата|аренда\b|стоимость аренды",
}
LABEL = re.compile(r"(?<![а-я])(?:"+"|".join(f"(?P<{k}>{v})" for k,v in LABELS.items())+r")(?![а-я])")
AMOUNT = re.compile(rf"(?<![\d.,])(?P<value>{NUMBER})(?!\d)(?:\s*(?:до|[–—-])\s*(?P<high>{NUMBER}))?\s*(?P<scale>тыс\.?|млн\.?)?\s*(?P<currency>₽|руб\w*\.?|р\.?(?![а-я])|\$|€|%)?")
INCLUDED = re.compile(r"включен\w*|вход\w* в (?:аренд|стоимост|ставк)|не взима\w*|(?:^| )нет\b|отсутству\w*|оплачива\w* собственник(?:ом)?\b|собственник оплачива\w*|за счет собственника")
NOT_INCLUDED = re.compile(r"не (?:включ|вход)|отдельно|сверх|по счетчик|без учета|арендатор|частично|кроме")
TERMS = re.compile(r"включ|входят|нет\b|отсутств|взима|оплач|по счетчик|отдельно|сверх|за счет|договорн|обсужд|ежемесяч")
END = re.compile(r"(?<!руб)(?<!кв)(?<!тыс)(?<!млн)(?<!р)(?<!м)\.(?!\d)|[;!?]")


INCLUSION_LIST = re.compile(
    rf"\b(?:не\s+)?(?:в том числе|включая|включены|включено|включает(?: в себя)?)\s*[:(]?\s*"
    rf"(?:все\s+)?(?:(?:клининг|охрана|интернет|уборка|электроэнергия|отопление|{UTIL}|{OPER})"
    rf"(?:\s*,\s*|\s+и\s+)){{0,6}}(?:все\s+)?$"
)


PERSONAL = re.compile(r"по желанию|необязательн|по запросу|согласу\w* индивидуально|индивидуально соглас|по индивидуальн\w* (?:договоренности|согласованию)")


def required(row):
    # Also applies to projections saved before p0-5.2.
    return row["mandatory"] and row["key"] != "internet" and not PERSONAL.search(row.get("quote", ""))


def payment_text(description):
    """Preserve paragraph ownership and propagate an explicit inclusive list."""
    raw = re.sub(r"#[^\s]+", "", str(description or ""))
    text = clean(raw)
    # Interpret only lists anchored to a price, ending at the next predicate.
    header = re.compile(r"\b(?:цена|стоимость|ставка|арендная плата)[^;:!?]{0,52}?(?<!не )включает(?: в себя)?\s*:")
    for m in reversed(list(header.finditer(text))):
        end=m.end()
        body=re.split(r"\b(?:отдельно|сверх|дополнительно|кроме|не включ|оплачива|исключая)|[;!?]",text[end:end+650],1)[0]
        tail=text[end+len(body):]
        body=re.sub(r"(?:^\s*|,\s*)[—–•-]\s*(?:стоимость |ежедневная )?(?=(?:"+UTIL+"|"+OPER+r"|уборка|отопление|электроэнергия|водоснабжение))",
                    "; включены ",body)
        text=text[:end]+body+tail
    return text


def extract_terms(snapshot):
    text = payment_text(snapshot.get("description"))
    text = re.sub(r"\b(?:орех|opex)\b", "эксплуатация", text)
    text = re.sub(r"(\d\s*(?:руб\.?|₽|р\.))\s*(?=(?:кв\.?\s*м|м[²2?]))",r"\1 за ", text)
    text = re.sub(r"\bв т\.\s*ч\.", "в том числе ", text)
    text = re.sub(r"входит в (?:указанную |ежемесячную )?(?:цену|ставку)", "входит в ставку", text)
    text = re.sub(r"оплачивается собственником", "оплачивает собственник", text)
    text = re.sub(r"коммунальные включены,? кроме электричества", "коммунальные включены; электричество отдельно", text)
    text = re.sub(r"арендатор дополнительно оплачивает только (электричество|электроэнергию)",r"коммунальные и эксплуатация включены; \1 отдельно",text)
    text = re.sub(r"(?<!не )\b(?:все дополнительные расходы включены|без дополнительных платежей|дополнительных платежей нет)\b",
                  "в ставку включены все платежи",text)
    if text.strip(" .!")=="все включено":
        text="в ставку включены все платежи"
    # A list headed by "not included" does not establish reimbursement.
    # Record the unresolved payer independently of a landlord's contract.
    excluded_guard=re.search(r"не включен[аоы]?\s*(?::|в (?:стоимость|аренду|ставку))[^.!?;]{0,80}\bохран[ау]\b(?: здания)?",text)
    matches=list(LABEL.finditer(text))
    rows=[]
    for i, match in enumerate(matches):
        name=match.lastgroup
        if name=="rent":
            continue
        before=text[max(0,match.start()-36):match.start()]
        end=matches[i+1].start() if i+1<len(matches) else len(text)
        phrase=END.split(text[match.end():min(end,match.end()+160)],1)[0].strip(" ,:=-")
        # A price can precede its service. Accept only a currency-bearing
        # amount explicitly linked by "за", never the preceding rent.
        lead=END.split(text[max(matches[i-1].end() if i else 0,match.start()-92):match.start()])[-1]
        pre_amount=re.search(rf"({NUMBER}\s*(?:₽|руб\w*\.?)(?:\s*(?:в|за|/)\s*(?:час|месяц|год|квартал))?)\s+за\s*$",lead)
        if pre_amount and name in NAMES:
            phrase=(pre_amount[1]+" "+phrase).strip()
        prefix=re.search(r"(?:без учета|без|включены|включено|не включены|кроме|оплачивает собственник|собственник оплачивает)\s*$",before)
        if name in CORE or name in NAMES and name not in ONCE:
            # Keep negation attached to the whole predicate. Only propagate
            # through named services, never an arbitrary intervening clause.
            inclusion = INCLUSION_LIST.search(text[max(0, match.start()-160):match.start()])
            if inclusion:
                prefix = inclusion
        if name in NAMES and name not in ONCE and not prefix:
            prefix = re.search(r"(?:дополнительно|отдельно|сверх ставки)\s*$", before)
        if name in NAMES and name not in ONCE:
            payer = re.search(r"(?:(?:арендатор|собственник|арендодатель) )?(?:(?:отдельно|дополнительно) )?(?:оплачивает|оплачивается|платит за|доплата за|оплата за)\s*$", before)
            prefix = prefix or payer
        if name in NAMES and name not in ONCE:
            qualifier = re.search(
                r"(?:по желанию(?: арендатора)?|необязательн\w*|по запросу|разов\w*|единовременн\w*|"
                r"(?:арендатор )?не (?:оплачивает|платит за)|(?:собственник|арендодатель) оплачивает)"
                r"(?:\s*[,—:-]?\s*(?:предусмотрена|оплачивается|проводится))?\s*[,—:-]?\s*$",
                text[max(0,match.start()-65):match.start()])
            prefix = qualifier or prefix
        local=((prefix[0] if prefix else "")+" "+phrase).strip()
        context=None
        if name in NAMES and name not in ONCE:
            from .claim_context import payment_context
            start=max(matches[i-1].end() if i else 0,match.start()-92)
            lead=END.split(text[start:match.start()])[-1].split(",")[-1]
            context=payment_context(name,lead+match[0],phrase if not pre_amount else phrase[len(pre_amount[1]):])
            if re.search(r"обязател\w* для арендатора",context["quote"]):
                context.update(payer="tenant")
            if context["payer"] or PERSONAL.search(lead) or re.search(r"раз в год|ежегодно|ежеквартально",lead):
                local=context["quote"]
        if name in ("grounds", "snow") and not prefix and not re.search(
                r"взима|оплачива|платит|за счет|включ|входит|отдельно|сверх|доплат|руб|₽|тариф", local):
            continue
        if (rows and not NOT_INCLUDED.search(local) and name in CORE and rows[-1]["key"] in CORE and rows[-1]["kind"]=="included"
                and re.search(r"(?:\d\s*(?:₽|руб\.?|рублей)?|включены)\s*,?\s*и\s*$",before)):
            local = "включены "+local
        token=AMOUNT.search(phrase)
        if token and (re.search(r"ндс|индексаци|срок аренд|минимальный срок|каникул|видеонаблюден",phrase[:token.start()])
                      or re.match(r"\s*/\s*7\b",phrase[token.end():])):
            token=None
        if token and (token.start()>54 or re.search(r'[а-я]{14,}',phrase[:token.start()]) or
                      re.match(r"\s*(?:м[²2]|квт|мест|этаж|час|машин)",phrase[token.end():])):
            token=None
        if token and token["currency"]=="%" and name not in ("commission","deposit"):
            token=None
        if token and not token["currency"] and not token["scale"]:
            lead=phrase[:token.start()].strip(" :=—-")
            if (not re.fullmatch(r"(?:(?:вместе|в сумме|всего|размер\w*|примерно|около|порядка|в размере|по|от|до|составля\w*|оплачива\w*|отдельно|ежемесячно|~|платеж\w*)\s*)*",lead)
                    or re.match(r"(?:месяц|мес\.|год|г\.|дн|лет|час|квт|мест|этаж|машин)",phrase[token.end():])):
                token=None
        if name in ("parking","water","heat","electricity"):
            # Amenity descriptions are not financial terms. Keep payment
            # predicates local, including exceptions to bundled utilities.
            head=re.split(r"[,;]|\.\s+|(?:установлен|смонтирован|расположен|находится|водоотведение)\w*",phrase,1)[0]
            # "для арендаторов" names beneficiaries, not a debtor. Capacity
            # and equipment lists cannot supply a tariff or a payment verb.
            predicate = re.search(
                r"\b(?:включ\w*|входит в (?:ставку|аренду|стоимость)|входят в|не взима\w*|"
                r"оплач\w*|платит|возмещ\w*|компенсир\w*|за счет|отдельно|сверх|"
                r"по (?:счетчик\w*|приборам|факту)|стоит|платн\w*|оплата|тариф\w*|обязател\w*)\b",head)
            attached = token and not re.search(
                r"расположен|офис|автомобил|машин|рядом|водоотведение|установлен|условия аренды",
                phrase[:token.start()])
            if not (prefix or context["payer"] or predicate or attached):
                continue
        if name=="operating" and re.search(r"(?:ввод|сдач|введ\w*)\s+в\s*$",before):
            continue
        applicable = "warehouse" if re.search(r"(?:при условии|для|под|в качестве|при использовании).{0,70}склад",local) else ""
        if not applicable and re.search(r"при условии|в зависимости от|при использовании",local):
            applicable="conditional"
        if name in ("snow", "grounds", "cleaning") and re.search(r"зимой|зимн\w* период|сезон", before.split(".")[-1] + local):
            applicable = "seasonal"
        if name=="services":
            if not token or re.search("оказани|торговл|бытовы",before):
                continue
            name="bundle"
        monthly=name not in ONCE
        if name in NAMES and re.search(r"\b(?:разов\w*|единоразов\w*|единовременн\w*)\b",local):
            monthly=False
        term=period(phrase) if monthly else "once"
        if context and monthly and not term:
            term=period(local)
        if monthly and re.search(r"(?:за|/)\s*(?:кажд\w* |один |одну )?(?:\d+ )?(?:смен[уы]|выезд\w*|уборку|рейс|услугу|раз)\b",phrase):
            term="event"
        if monthly and re.search(r"(?:за|/)\s*(?:кажд\w*\s+)?(?:(?:\d+|один|два|три)\s*)?час(?:а|ов)?\b",phrase):
            term="hour"
        basis="m2" if re.search(BASIS,phrase) else "whole"
        if not term and not applicable and basis!="m2":
            term="month"
        kind="missing"
        value=upper=None
        cur="RUB"
        included=bool(INCLUDED.search(local) or re.match(r"в том числе|включая|включает",local)) and not NOT_INCLUDED.search(local)
        if name in NAMES and name not in ONCE and re.search(r"за счет (?:собственника|арендодателя)|арендодатель оплачивает|оплачивает арендодатель|не оплачива|без доплат", local):
            included = True
        if context and context["payer"]=="owner":
            included=context["mode"]!="negated"
        if included and name in NAMES and not token and re.search(r"\bнет\b|отсутству",local) and not re.search(r"плат|расход", local):
            continue
        if prefix and prefix[0].strip()=="без" and (name in ONCE or name == "other"):
            included=True
        if included:
            kind="included"
            value="0.00"
        elif not monthly and name=="deposit" and (months:=MONTHS.search(phrase)):
            kind="exact"
            basis="months"
            value=money(number(WORDS.get(months["count"],months["count"])))
        elif token:
            if not token["currency"] and name not in CORE|{"deposit","commission"} and not term=="once" and not TERMS.search(local):
                continue
            cur={"$":"USD","€":"EUR"}.get(token["currency"],"RUB")
            kind="range" if token["high"] else "estimate" if re.search(r"примерн|около|ориентир|~|\bот\b|\bдо\b",phrase[:token.start()]) else "exact"
            scale=1000 if (token["scale"] or "").startswith("тыс") else 1000000 if token["scale"] else 1
            value=money(number(token["value"])*scale)
            upper=money(number(token["high"])*scale) if token["high"] else None
            if token["currency"]=="%":
                basis="percent"
        elif not (TERMS.search(local) or NOT_INCLUDED.search(local) or prefix or re.search("по прибор|по факту", local)):
            continue
        optional=bool(context and context["payer"]=="tenant" and context["mode"]=="negated") or name=="internet" or bool(PERSONAL.search(local)) or bool(
            re.search(r"\bне (?:оплачива\w*|платит)\b", local) and not re.search(r"собственник|арендодатель",local))
        if re.search("рассрочк|обсужда|договорн|частично",local):
            kind="conditional"
        if (name=="parking" and not optional and not included and not context["payer"]
                and not re.search(r"обязател\w*|взимается|доплата|отдельно оплачивается|оплачивается отдельно",local)):
            applicable="obligation"
        if name=="advance" and not re.search("сверх|дополнительно",local):
            kind="credit"
        row=dict(key=name,kind=kind,value=value,high=upper,period=term,basis=basis,currency=cur,
                 mandatory=not optional,condition=applicable,source="description",
                 quote=((prefix[0] if prefix else "")+match[0]+" "+phrase).strip())
        if context and (context["payer"] or PERSONAL.search(local) or term in ("year","quarter","hour","event")):
            if context["conflict"] or context["payer"]=="owner" and context["mode"]=="negated":
                row.update(kind="conditional",value=None)
            # Keep the included zero line in the reconciliation ledger.
            obligation=row["mandatory"] and not included
            row.update(quote=context["quote"], context=dict(context,mandatory=obligation,period=term))
        if included and token and token["currency"]!="%":
            row["included_amount"]=money(number(token["value"]))
        if monthly and kind=="exact" and token:
            season=re.search(r"(?:в отопительный сезон|в отопительный период|зимой|в зимний период)\s*[:—-]?\s*"+AMOUNT.pattern,phrase[token.end():])
            if season:
                winter=money(number(season["value"])*(1000 if season["scale"] else 1))
                row.update(kind="range",ordinary=value,winter=winter,
                           value=money(min(Decimal(value),Decimal(winter))),high=money(max(Decimal(value),Decimal(winter))))
        if name=="bundle" and re.search(r"\bпо\s*\d|кажд",phrase):
            rows.extend(dict(row,key=k) for k in ("utilities","operating"))
        else:
            rows.append(row)
        if "кроме электричества" in text[match.end():match.end()+80] and name in CORE:
            rows.append(dict(row,key="electricity",kind="missing",value=None))
    # A connection or a tap alone is not a bill. Keep explicit exceptions
    # to inclusive rent when a list uses colloquial service names.
    def additional(key, quote):
        if not any(row["key"] == key and row["kind"] != "included" for row in rows):
            amount = None
            if key == "internet":
                price = re.search(
                    rf"\bинтернет(?: оплачивается отдельно)?\s*[:=—–-]?\s*({NUMBER})\s*(?:₽|руб\.?|рублей)(?: в месяц|/мес)?\s*$",
                    quote,
                )
                if price:
                    amount = money(number(price[1]))
            rows.append(dict(key=key, kind="exact" if amount is not None else "missing",
                             value=amount, high=None, period="month",
                             basis="whole", currency="RUB", mandatory=key!="internet", condition="",
                             source="description", quote=quote))

    for item in re.split(r"[;!?\n]|\.(?!\d)", text):
        if re.search(r"по желанию|необязательн|по запросу|собственник оплачива|не оплачива|не требуется|по договоренности", item):
            continue
        if (re.search(r"\b(?:обязательная|ежемесячная) доплата за интернет\b", item)
                and not re.search(r"включен|входит в|не обязательн|разов|не нужна|без доплат", item)):
            additional("internet", item.strip())
        if re.search(r"\b(?:дополнительно|отдельно) оплачива\w*(?:\s*:)?\s+[^.;]{0,80}\bинтернет\b"
                     r"|\bинтернет оплачива\w* (?:отдельно|дополнительно)", item):
            additional("internet", item.strip())
        if re.search(r"\b(?:свет|электричество|электроэнергия)\s*(?:и|[/\\,+])\s*вода\s+по счетчик", item):
            additional("electricity", item.strip())
            additional("water", item.strip())
    # Only an unqualified rental total covers all recurring charges. VAT remains separate.
    inclusive=re.search(r'(?:ставка|арендная плата|стоимость аренды|цена за месяц|₽/мес|руб/мес)[\s:(«"—-]*(?:в т\.ч\. ндс и все расходы|все включено)\b|в (?:ставку|аренду|стоимость аренды) включены все (?:расходы|платежи)\b',text)
    budget_text = re.sub(r"[^;.!?]*\bинтернет\b[^;.!?]*", lambda m: m[0] if re.search(r"электр|вод[ау]|коммун|эксплуатац|уборк|охран",m[0]) else "", text)
    if (inclusive and not re.search(r"кроме|исключая|исключением|отдельно|сверх|не включ|доплач|по счетчик|за место|за рабочее место|\+\s*(?:ку|коммун|электр)",budget_text)
            and not any(required(r) and r["key"] not in ONCE and r.get("period")!="once" and r["kind"]!="included" for r in rows)):
        rows.append(dict(key="bundle",kind="included",value="0.00",high=None,period="month",
                         basis="whole",currency="RUB",mandatory=True,condition="",source="description",
                         quote=inclusive[0],all_recurring=True))
    for key in ("deposit","commission"):
        raw=clean(snapshot.get(key+"_text"))
        percent=re.fullmatch(r"(?:комиссия|залог)?\s*(\d+(?:[.,]\d+)?)\s*%",raw)
        if percent:
            rows.append(dict(key=key,kind="exact",value=money(number(percent[1])),high=None,
                             period="once",basis="percent",currency="RUB",mandatory=True,
                             condition="",source="api",quote=raw))
    if excluded_guard and not any(r["key"]=="security" and r.get("context",{}).get("payer") for r in rows):
        rows=[r for r in rows if r["key"]!="security"]
        rows.append(dict(key="security",kind="conditional",value=None,high=None,period="unknown",
                         basis="whole",currency="RUB",mandatory=True,condition="reimbursement",
                         source="description",quote=excluded_guard[0]))
    return rows


def cost(row,area,base=None,usage=None):
    if row["kind"]=="included" or not required(row):
        return Decimal(0)
    if row["condition"] and (row["condition"]!="warehouse" or usage!="warehouse"):
        return None
    if row["kind"]!="exact" or row["currency"]!="RUB":
        return None
    value=Decimal(row["value"])
    if row["basis"]=="m2":
        if not area:
            return None
        value*=Decimal(str(area))
    if row["basis"] in ("percent","months"):
        if base is None or row["key"] not in ("deposit","commission"):
            return None
        value*=base/(100 if row["basis"]=="percent" else 1)
    if row["period"]!="once":
        if row["period"] not in DIVISOR:
            return None
        value/=DIVISOR[row["period"]]
    return Decimal(money(value))


def project(snapshot,price):
    terms=extract_terms(snapshot)
    price["charges"]=terms
    card=snapshot["description_analysis"]["card"]
    for field in ("operating","utilities","deposit","commission"):
        rows=[r for r in terms if r["key"]==field]
        if not rows or snapshot.get(field+"_text") or snapshot.get("structured_commercial",{}).get(field) is not None:
            continue
        values={cost(r,snapshot.get("area")) for r in rows}
        if field in ("deposit","commission") and any(r["basis"] in ("months","percent") for r in rows):
            continue
        value=money(next(iter(values))) if len(values)==1 else None
        snapshot[field]=value
        card[field]=dict(value=value,quote=rows[0]["quote"],conflicting=len(values)>1)


def extras(p, *, once):
    if p.commercial_status=="confirmed":
        return []
    grouped={}
    for row in p.pricing.get("charges",[]):
        key=row["key"]
        if key not in NAMES or (key in ONCE or row.get("period")=="once")!=once or not required(row):
            continue
        if row["kind"]=="credit":
            continue
        grouped.setdefault(key,set()).add(cost(row,p.area if p.area_scope!="division_unknown" else None))
    result=[]
    for key,amounts in grouped.items():
        value=next(iter(amounts)) if len(amounts)==1 else None
        label=NAMES[key] if len(amounts)==1 else NAMES[key]+" — конфликт сумм"
        for r in p.pricing["charges"]:
            if r["key"]==key and r.get("condition")=="obligation":
                price=f' ({r["value"]} ₽)' if r.get("value") else ""
                label+=f" — уточните обязательность оплаты{price}"
                break
        if any(r["key"]==key and r.get("condition")=="reimbursement" for r in p.pricing["charges"]):
            label+=" — уточните, обязан ли арендатор возмещать охрану здания, сумму и период оплаты"
        if value and not once and (p.utilities or p.service_bundle or p.bundle_sources):
            if not any(r["key"]==key and re.search("отдельно|сверх|дополнительно|оплачивает|арендатор|доплата",r["quote"])
                       for r in p.pricing["charges"]):
                value=None
                label+=" — проверьте включение в коммунальные платежи"
        if any(r["key"]==key and r["period"]=="event" for r in p.pricing["charges"]):
            label += " — уточните число выездов или услуг в месяц (в том числе смен)"
        if any(r["key"]==key and r["period"]=="hour" and required(r) for r in p.pricing["charges"]):
            label += " — уточните число оплачиваемых часов в месяц"
        result.append((label,value))
    return result


def calendar(p):
    if p.commercial_status=="confirmed":
        return []
    result=[]
    for row in p.pricing.get("charges",[]):
        if not required(row) or row["period"] not in ("year","quarter") or row["key"] not in NAMES:
            continue
        average=cost(row,p.area if p.area_scope!="division_unknown" else None)
        if not average:
            continue
        unit="год" if row["period"]=="year" else "квартал"
        payment=f'{Decimal(row["value"]):,.2f}'.replace(",", " ").replace(".", ",").removesuffix(",00")
        basis=" за м²" if row["basis"]=="m2" else ""
        result.append(f'{NAMES[row["key"]]} — {payment} ₽{basis} за {unit}, в среднем {average} ₽ в месяц.')
    return list(dict.fromkeys(result))


def indicative(p,total):
    """Show an interval only for an unambiguous single optional estimate."""
    if p.commercial_status=="confirmed" or p.service_bundle is not None:
        return ""
    options=set()
    for r in p.pricing.get("charges",[]):
        if r["kind"] not in ("estimate","range") or r["key"] not in CORE or r["condition"]:
            continue
        if r["key"]=="bundle" and (p.utilities is not None or p.operating is not None):
            continue
        if r["key"]!="bundle" and getattr(p,r["key"]) is not None:
            continue
        prices=[cost(dict(r,kind="exact",value=x),p.area) for x in (r["value"],r["high"]) if x]
        if prices and None not in prices:
            options.add("–".join(format(total+x,",.2f").replace(","," ").replace(".",",") for x in prices))
    if len(options)==1:
        return "Ориентир с учётом известных расходов и предварительной суммы услуг — "+options.pop()+" ₽/мес."
    return ""


def proportion(p,key,base):
    if p.commercial_status in ("confirmed","conflict") or any(c["key"]==key for c in p.listing_conflicts):
        return None
    values={cost(row,p.area,base) for row in p.pricing.get("charges",[])
            if row["key"]==key and row["basis"]=="percent"}
    return next(iter(values)) if len(values)==1 else None


def commission(p):
    if p.commission is not None:
        return p.commission
    from .rental_payments import monthly_rent
    return proportion(p,"commission",monthly_rent(p))


def initial_extras(p,context):
    results=[]
    for label,value in extras(p,once=True):
        if context and (context.other_once or label in ("Адаптация помещения","Первоначальный ремонт") and context.adaptation):
            results.append((label+" — уточните состав разовых затрат",None))
        else:
            results.append((label,value))
    return results
