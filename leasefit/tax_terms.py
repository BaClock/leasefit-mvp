"""Interpret only tax terms actually quoted by the source."""
from decimal import Decimal
import re
from .offer_price import clean, money

BASE = re.compile(
    r"(?P<other>продаж\w*|комисси\w*|залог\w*|депозит\w*)|"
    r"(?P<total>общая стоимость|вся сумма|итого|все платежи)|"
    r"(?P<operating>эксплуатац\w*|[oо][pр][eе][xх])|"
    r"(?P<utilities>коммун\w*|\bку\b)|(?P<security>охран\w*)|"
    r"(?P<services>услуг\w*|дополнительн\w* платеж\w*)|"
    r"(?P<rent>аренд\w*|ставк\w*|цена|стоимость)")
RATE = re.compile(r"^\s*(?:по ставке|в размере|ставка)?\s*[:=—–-]?\s*(\d{1,3}(?:[.,]\d{1,2})?)\s*%")
TITLES = {"operating":"эксплуатацию","utilities":"коммунальные платежи",
          "security":"охрану","services":"услуги","total":"общую сумму","rent":"аренду"}


def evidence(raw, source):
    text = clean(re.sub(r"#[^\s]+","",str(raw or "")))
    for m in re.finditer(r"(?<![а-я])ндс(?![а-я])",text):
        left = re.split(r"[;!?]|\.(?:\s+|$)(?!ч\.|ч\b)|ндс",text[max(0,m.start()-110):m.start()]
                        .replace("т.ч.","тч").replace("т. ч.","тч").replace("руб.","руб"))[-1]
        right = re.split(r"[;!?]|\.\s+|ндс",text[m.end():m.end()+86])[0]
        scope = list(BASE.finditer(left))
        key = scope[-1].lastgroup if scope else "rent"
        if key=="other":
            continue
        rate = RATE.match(right)
        trailing = re.match(r"^\s*(?:сверх\w*|оплачивается отдельно|дополнительно|включен)\s*[:—-]?\s*(\d{1,3}(?:[.,]\d{1,2})?)\s*%", right)
        prefix_rate = re.search(r"(?:\+|плюс|включая|в том числе|кроме того)\s*(\d{1,3}(?:[.,]\d{1,2})?)\s*%\s*$",left)
        original=left
        if prefix_rate:
            left=left[:prefix_rate.start(1)]
        percent = rate or trailing or prefix_rate
        value = Decimal(percent[1].replace(",",".")) if percent else None
        if value is not None and value > 100:
            value = None
        tail = right[rate.end() if rate else 0:].strip(" ,:-—()")
        target = re.search(r"^(?:(?:начисляется|включен|входит)\s+)?(?:на |в )(?:сумму |стоимость )?(.+)",tail)
        if target and (basis:=BASE.match(target[1])):
            key = basis.lastgroup
        if key == "other":
            continue
        mode = "unknown"
        # A verb between the adverb and НДС does not change the tax base.
        # Keep restrictions and optional terms out of the mandatory projection.
        if re.search(r"\bне (?:начисляется|взимается|уплачивается)(?: дополнительно| отдельно)?\s*$",left):
            mode = "exempt"
        elif (re.search(r"(?:не облагается|не облагаются|не платит|освобожден\w* от|работает без|не является плательщиком)\s*$",left)
                or re.match(r"не (?:облагается|применяется|начисляется|предусмотрен|взимается)|отсутствует|нет\b",tail)):
            mode = "exempt"
        elif (re.match(r"(?:оплачива\w* |начисля\w* |плюс )?(?:сверх|дополнительно|отдельно)|не (?:включен|входит)",tail)
              or re.search(r"(?:кроме того|сверх (?:ставки|аренды)(?: начисляется)?|плюс|\+|дополнительно(?: оплачивается)?|не включая|сверх|не включен)\s*$",left)
              or (key!="services" and re.search(r"\b(?:дополнительно|отдельно)\s+(?:начисляется|оплачивается|уплачивается|взимается|платится)\s*$",left)
                  and not re.search(r"(?:\bне|возможн\w*|по согласованию)\s+(?:дополнительно|отдельно)",left))
              or re.match("рассчитывается дополнительно",tail)):
            mode = "excluded"
        elif re.search(r"(?:без(?: учета)?|за исключением)\s*$",left):
            mode = "unknown"
        elif (re.search(r"(?:включая|включен\w*|включает(?: в себя)?|(?<!не )входит|в том числе|в тч|с учетом|с учётом)\s*$",left)
              or re.match(r"включен|входит|учтен",tail)
              or re.search(r"\bс\s*$",left) and (scope or re.search(r"\d\s*(?:₽|руб\w*)\s+с\s*$",left))):
            mode = "included"
        yield dict(key=key,mode=mode,rate=money(value),source=source,
                   quote=(original[-55:]+"ндс"+right[:45]).strip())


def combine(rows):
    by_key = {}
    for row in rows:
        by_key.setdefault(row["key"], []).append(row)
    result = {}
    for key, items in by_key.items():
        modes = {x["mode"] for x in items if x["mode"]!="unknown"}
        rates = {x["rate"] for x in items if x["rate"] is not None and x["mode"]!="unknown"}
        if len(modes)>1 or len(rates)>1:
            mode = "conflict"
        else:
            mode = next(iter(modes),"unknown")
        result[key] = dict(mode=mode,rate=next(iter(rates)) if len(rates)==1 else None)
    return result


def project(snapshot, price):
    raw = snapshot.get("tax_form") or (snapshot.get("details") or {}).get("tax_form")
    rows = list(evidence(raw,"api")) + list(evidence(snapshot.get("description"),"description"))
    if not raw and not (snapshot.get("pricing") or {}).get("tax") and snapshot.get("vat_mode") in ("included","excluded"):
        rows.append(dict(key="rent",mode=snapshot["vat_mode"],rate=money(snapshot.get("vat_rate")),
                         source="api",quote="Условия источника"))
    elif not raw:
        rows.extend(x for x in (snapshot.get("pricing") or {}).get("tax",[]) if x["source"]=="api")
    if not rows:
        return
    price["tax"] = rows
    summary = combine(rows)
    rent = summary.get("rent",summary.get("total",{}))
    mode = rent.get("mode","unknown")
    snapshot["vat_mode"] = "included" if mode=="exempt" else "unknown" if mode=="conflict" else mode
    snapshot["vat_rate"] = rent.get("rate") if mode=="excluded" and "rent" in summary else None


def amounts(p, base, services, missing):
    manual = p.commercial_status=="confirmed" or p.commercial_source_type!="listing"
    rows = [] if manual else p.pricing.get("tax",[])
    modes = combine(rows)
    # Rebuild projects base tax to the shared fields. A later staff edit to
    # those fields takes precedence over that projection, never over a conflict.
    if ("rent" in modes and modes["rent"]["mode"]!="conflict"
            and any(r.get("publication") for r in rows)):
        modes["rent"] = dict(mode=p.vat_mode,rate=p.vat_rate)
    if not manual and any(x["key"] in ("vat_mode","vat_rate") for x in p.listing_conflicts):
        modes["rent"] = dict(mode="conflict")
    if not modes or "rent" not in modes and "total" not in modes:
        modes["rent"] = dict(mode=p.vat_mode,rate=p.vat_rate)
    if "total" in modes and len(modes)>1:
        missing.append("Уточните базу НДС, общая сумма и отдельные статьи указаны вместе")
        return None, modes
    result = []
    for key, rule in modes.items():
        mode = rule["mode"]
        if mode in ("exempt","included"):
            result.append(Decimal(0))
            continue
        if mode=="conflict":
            question="Конфликт сведений об НДС на "+TITLES[key]
            if key=="rent":
                variants=[r for r in rows if r["key"]==key and r["mode"]!="unknown"]
                question+=". "+" / ".join(dict.fromkeys(("Поле площадки" if r["source"]=="api" else "Описание")+" «"+r["quote"]+"»" for r in variants))
                if base is not None and rule.get("rate") and any(r["mode"]=="excluded" for r in variants):
                    possible=Decimal(money(base*Decimal(rule["rate"])/100))
                    question+=f". Если НДС сверх ставки, дополнительно {possible} ₽, аренда с налогом {base+possible} ₽"
                    rule["potential_extra"]=str(possible)
            missing.append(question)
        elif mode=="excluded":
            amount = base if key=="rent" else None
            if key=="total" and base is not None and all(v is not None for _,v in services):
                amount = base+sum(v for _,v in services)
            if key in ("utilities","operating","security"):
                label = "Охрана" if key=="security" else str(p._meta.get_field(key).verbose_name)
                amount = dict(services).get(label)
            if rule.get("rate") is not None and amount is not None:
                result.append(Decimal(money(amount*Decimal(rule["rate"])/100)))
            else:
                missing.append("НДС на "+TITLES[key]+" — уточните ставку и базу")
        else:
            missing.append("Условия НДС" if key=="rent" else "Условия НДС на "+TITLES[key])
    return sum(result) if result and (any(result) or len(result)==len(modes)) else None, modes
