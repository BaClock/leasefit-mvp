"""Explicit ruble rent by contract month, separate from deposits and service charges."""
import re
from decimal import Decimal
from .offer_price import NUMBER, BASIS, money, number

MONTH = r"мес(?:яц(?:а|ев)?)?\.?"
COUNT = r"(?:\d{1,3}|один|два|три|четыре|пять|шесть)"
WORDS = dict(zip("один два три четыре пять шесть".split(),range(1,7)))
ORDINALS = "перв втор треть четверт пят шест седьм восьм девят десят одиннадцат двенадцат".split()
ORD = r"(?:\d{1,3}(?:-?(?:й|ый|ой|го|ого))?|(?:" + "|".join(ORDINALS) + r")(?:ый|ой|ий|его|ого))"


def ordinal(word):
    digit = re.match(r"\d+",word)
    if digit:
        return int(digit[0])
    return next(i for i,stem in enumerate(ORDINALS,1) if word.startswith(stem))


STAGE = re.compile(
    rf"(?<!\d)(?:(?P<lo>\d{{1,3}})\s*[-–—]\s*(?P<hi>\d{{1,3}})\s*{MONTH}"
    rf"|со?\s+(?P<start>{ORD})\s*{MONTH}|(?P<ordinal>(?!\d+\s){ORD})\s+{MONTH}"
    rf"|перв(?:ый|ые|ых)\s+(?:(?P<count>{COUNT})\s+)?{MONTH}|(?P<next>затем|далее|потом))"
    rf"\s*(?:\([^)]{{1,60}}\)\s*)?[:—–=-]*\s*(?:(?:аренд(?:а|ная плата)|по ставке)\s*[:—–=-]*\s*)?"
    rf"(?:по\s+)?(?P<amount>{NUMBER})\s*(?P<thousand>тыс\.?\s*)?(?:₽|руб\w*(?:\.(?=\s*/))?|\?(?=\s*/мес))"
    rf"(?![а-я]|\.?\s*{BASIS}|\s*/\s*м\b)(?:\s*(?:в|/|за)\s*(?P<period>{MONTH}|квартал|год))?"
)
HOLIDAY = re.compile(rf"арендные каникулы\s*[:—–-]?\s*(?:на )?({COUNT})\s*{MONTH}|"
                     rf"(?:первый|1-?й) {MONTH}(?: аренды)?\s*[-—:]?\s*(?:бесплатно|без оплаты|в подарок|каникулы)")
PROMO = re.compile(rf"(?:скидка\s+(\d{{1,2}})\s*%\s+на первые\s+({COUNT})\s*{MONTH})")


def count(word):
    return WORDS.get(word) or int(word or 1)


# The duration, common basis and a corroborating total must all be present.
PAIR = re.compile(
    rf"(?<![\d.,])(?P<first>{NUMBER})\s*(?:₽|\?|руб\.?)\s*(?P<unit>{BASIS})?"
    rf"\s*(?:в месяц|/мес\.?)?\s+на перв(?:ые|ый)\s+(?:(?P<n>{COUNT})\s+)?{MONTH}"
    rf"[,;. ]+(?:далее|затем|потом)\s*[:—–=-]*\s*(?:по\s+)?(?P<next>{NUMBER})"
    rf"\s*(?:₽|\?|руб\.?)\s*(?P<next_unit>{BASIS})?(?:\s*(?:в|/|за)\s*(?P<period>{MONTH}|квартал|год))?"
)


def monthly_stage(start,end,value,match):
    stage=dict(start=start,end=end,value=money(value),quote=match[0])
    if match["period"] in ("год","квартал"):
        divisor=12 if match["period"]=="год" else 3
        stage.update(payment=money(value),period=match["period"],value=money(value/divisor))
    return stage


def read(text, raw, area=None):
    from .claim_context import around, classify, belongs_to_service
    stages, spans = [], []
    pair=PAIR.search(text)
    if pair and bool(pair["unit"])==bool(pair["next_unit"]):
        factor=area if pair["unit"] else Decimal(1)
        first, later = number(pair["first"]), number(pair["next"])
        if factor and first and later and max(first,later)*factor<10**12 and first*factor==raw:
            n=count(pair["n"])
            stages=[dict(start=1,end=n,value=money(first*factor),quote=pair[0]),
                    monthly_stage(n+1,None,later*factor,pair)]
            return text[:pair.start()]+" ; "+text[pair.end():],dict(schedule=stages,schedule_question="",promotion="")
        return text,dict(schedule_question="Уточните суммы и площадь для каждой ставки по графику.")
    holiday, discount = HOLIDAY.search(text), PROMO.search(text)
    context={}
    if holiday:
        left,right=around(text,holiday)
        quote=left+holiday[0]+right
        service=belongs_to_service(left,right)
        claim=classify("holiday",quote,scope="service" if service else "unit",period="month")
        if service or claim["mode"]!="actual":
            context["holiday_context"]=claim
            if not service and claim["mode"] in ("conditional","future"):
                context["schedule_question"]="Уточните условия оплаты и право на бесплатный период. В объявлении «"+quote.strip()+"»."
            holiday=None
    end = 0
    if holiday:
        end = count(holiday[1])
        stages.append(dict(start=1,end=end,value="0.00",quote=holiday[0]))
        spans.append(holiday.span())
    for m in STAGE.finditer(text):
        left,right=around(text,m)
        if belongs_to_service(left,right):
            continue
        if m["next"] and not stages:
            continue
        if re.search(r"(?:залог|депозит|комиссия|ремонт|коммунальные|эксплуатация)\s*(?:за|на)?\s*$",
                     text[max(0,m.start()-32):m.start()]):
            continue
        start = ordinal(m["start"] or m["ordinal"]) if m["start"] or m["ordinal"] else int(m["lo"] or (end or 0)+1)
        if m["start"] and stages and stages[-1]["end"] is None and stages[-1]["start"] < start:
            stages[-1]["end"]=start-1
        end = int(m["hi"]) if m["hi"] else start if m["ordinal"] else count(m["count"]) if m[0].startswith("перв") else None
        amount = number(m["amount"])
        if amount is None or amount*(1000 if m["thousand"] else 1) >= 10**12:
            continue
        stages.append(monthly_stage(start,end,amount*(1000 if m["thousand"] else 1),m))
        spans.append(m.span())
    uncertain = re.search(r"с \d{1,3}(?:-?(?:го|ого))? мес\w*\.?\s*(?:[:—-]|по ставке|ставка|арендная плата|\d|повыш|увелич)",text)
    if not stages and (uncertain or re.search(r"(?:первые (?:полгода|\d+ мес)|первый месяц).{0,80}(?:далее|со второго месяца|затем)",text)):
        return text,dict(schedule_question="Уточните ставку, единицу и период после повышения аренды.")
    if not stages and not discount:
        return text, context
    if len(stages)==1 and not holiday and stages[0]["end"] is None and stages[0]["start"]>1 and raw is not None:
        stages.insert(0,dict(start=1,end=stages[0]["start"]-1,value=money(raw),quote="Цена объявления"))
    if holiday and len(stages)==1 and raw:
        stages.append(dict(start=end+1,end=None,value=money(raw),quote="Цена объявления после каникул"))
    warning=context.pop("schedule_question","")
    if discount:
        warning="Уточните, учтена ли временная скидка в цене объявления."
    for i,s in enumerate(stages):
        previous=stages[i-1]["end"] if i else 0
        if previous is None or s["start"]!=previous+1 or (s["end"] is not None and s["end"]<s["start"]):
            warning="Уточните границы периодов аренды. Есть пересечение или пропуск месяцев."
    if holiday and len(stages)==2 and not any(s["quote"].startswith("Цена объявления") for s in stages):
        if stages[1]["start"] != stages[0]["end"]+1:
            warning="Уточните длительность арендных каникул и первый платный месяц."
    if stages and stages[-1]["end"] is not None:
        warning="Уточните постоянную арендную плату после льготного периода."
    for a,b in reversed(sorted(spans)):
        text=text[:a]+" ; "+text[b:]
    return text,dict(context,schedule=stages,schedule_question=warning,
                     promotion=(discount or holiday)[0] if discount or holiday else "")


def budget_terms(p, base):
    if p.commercial_status=="confirmed" or base is None:
        return base, "", ""
    data=p.pricing or {}
    stages=data.get("schedule",[])
    labels=[]
    for s in stages:
        period=f'{s["start"]}–{s["end"]} мес.' if s["end"] else f'с {s["start"]} мес.'
        cost = f'{Decimal(s["value"]):,.2f}'.replace(",", " ").replace(".", ",").removesuffix(",00")
        interval = f' в среднем за месяц ({s["payment"]} ₽ за {s["period"]})' if s.get("payment") else ""
        labels.append(f"{period} — {cost} ₽{interval}")
    if data.get("promotion"):
        labels.insert(0,data["promotion"])
    peak=max([base]+[Decimal(s["value"]) for s in stages])
    if stages:
        labels.append("Бюджет проверен по максимальной ставке за весь указанный срок.")
    return peak, ". ".join(labels), data.get("schedule_question","")


def combine_schedules(terms, publications):
    """Missing periods on one site must not erase a schedule on another."""
    sources=[pub.snapshot.get("pricing") or {} for pub in publications]
    subjects=[s["subject"] for s in sources if s.get("subject")]
    if subjects:
        terms=dict(terms, subject=subjects[0])
        if len({s["kind"] for s in subjects})>1:
            from .claim_context import REASONS
            terms["subject"]=dict(subjects[0],kind="conflict",certainty="unknown",conflict=True,
                                  reason=REASONS["conflict"],quote=" / ".join(s["quote"] for s in subjects))
    schedules=[s for s in sources if s.get("schedule")]
    issues=[s["schedule_question"] for s in sources if s.get("schedule_question")]
    if schedules:
        table=lambda s: tuple((v["start"],v["end"],v["value"]) for v in s["schedule"])
        if len({table(s) for s in schedules})>1:
            return dict(terms,schedule=[],promotion="",
                        schedule_question="Уточните график аренды. Публикации указывают разные ставки по периодам.")
        terms=dict(terms,schedule=schedules[0]["schedule"],promotion=schedules[0].get("promotion",""))
    if issues:
        terms=dict(terms,schedule_question=" ".join(dict.fromkeys(issues)))
    return terms
