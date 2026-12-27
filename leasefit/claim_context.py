"""Evidence stays local to the subject and clause which assert the fact."""
import re

BOUNDARY = re.compile(r"[;!\n]|\.(?=\s|$)|(?<!\d),|,(?!\d)|\s+(?:но|однако|при этом)\s+")
NEGATED = re.compile(r"\b(?:не (?:сда\w*|предусмотр\w*|предостав\w*|оплач\w*|плат\w*|будет|будут)|отсутств\w*|исключен\w*|запрещен\w*)\b")
CONDITIONAL = re.compile(r"\b(?:возможн\w*|обсужда\w*|по согласованию|при условии|по договоренности|по запросу|на усмотрение)\b")


def evidence(subject, quote, *, scope="unit", mode="actual", payer=None,
             mandatory=None, period=None, certainty="explicit", conflict=False):
    return dict(subject=subject, quote=quote.strip(), scope=scope, mode=mode, payer=payer,
                mandatory=mandatory, period=period, certainty=certainty, conflict=conflict)


def around(text, match, radius=88):
    before = BOUNDARY.split(text[max(0,match.start()-radius):match.start()])[-1]
    after = BOUNDARY.split(text[match.end():match.end()+radius],1)[0]
    return before, after


def modality(quote):
    if NEGATED.search(quote):
        return "negated"
    return "conditional" if CONDITIONAL.search(quote) else "actual"


SUBJECTS = {
    "shift": r"\b(?:по полмесяца|по сменам|посменно|через день|по четным дням|по нечетным дням|аренда по дням)\b",
    "shared": r"\b(?:совместн\w* (?:аренда|аренду|съем)|в совместную аренду|аренд\w* (?:вместе|совместно) с|подселение к)\b",
    "place": r"\b(?:(?:рабочее|торговое) место|место (?:в (?:офисе|кабинете|студии|салоне)|для (?:работы|мастера))|"
             r"сда\w* (?:в аренду )?(?:\d+ )?(?:рабочих |торговых )мест)\b",
    "partial": r"\b(?:сда\w* (?:в аренду )?|(?:в )?аренд[ау] |арендовать |предлагается |^)(?:только )?част[ьи] (?:офиса|кабинета|помещения|склада|зала)\b",
}
REASONS = {
    "shift":"Аренда по сменам или отдельным дням вместо постоянного доступа.",
    "shared":"Предложена совместная аренда.",
    "place":"Сдаётся место, самостоятельное помещение не предложено.",
    "partial":"Уточните изоляцию и размеры сдаваемой части помещения.",
    "conflict":"Источники расходятся в описании предмета аренды. Уточните, что сдаётся отдельно.",
}


def subject(text):
    for kind, pattern in SUBJECTS.items():
        for match in re.finditer(pattern,text):
            before, after = around(text,match)
            if (NEGATED.search(before+after) or re.search(r"(?:под|на|оборудован[оа]?|есть|предусмотрено|каждое|за|одно на)\s+$",before)
                    or re.search(r"(?:работа|работать|персонал|охран\w*|парков\w*)\s*$",before)
                    or kind=="partial" and re.search(r"(?:изолированн\w*|отдельн\w*) (?:часть|блок|помещение)",text)):
                continue
            if re.search(r"не просто|теги|ключевые слова|не (?:только|сдается|предлагается)|не является", before):
                continue
            if kind=="place" and re.search(
                    r"\b(?:переоборудовать|превратить|организовать|разместить|оборудовать|создать|обустроить)"
                    r"(?:\s+\w+){0,3}\s*$",before):
                continue
            if kind=="place" and not (re.search(r"сда\w*|субаренд\w*|аренд\w*|предлага\w*",before)
                                      or re.match(r"\s*(?:в |для )",after) or not before.strip(" —-:") and not after.strip()):
                continue
            uncertain = kind=="partial" or modality(before)=="conditional" or bool(re.search(r"или |также |можно ",before))
            return dict(evidence("lease",before+match[0]+after,scope=kind,
                                 certainty="unknown" if uncertain else "explicit"),
                        kind=kind,reason=REASONS["partial" if uncertain else kind])


SHORT = re.compile(r"\b(?:по\s+(?:часам|суткам|дням|неделям)|на\s+(?:(?:\d+|один|два|двое|три|несколько)\s+)?"
                   r"(?:час(?:а|ов)?|сутки|суток|день|дня|дней|неделю)|почасов\w*|посуточн\w*|понедельно|краткосрочн\w*)\b")
SERVICE = re.compile(r"\b(?:парко[вф]\w*|паркинг\w*|машино-?мест\w*|пропуск\w*|разгрузк\w*|уборк\w*|клининг\w*|"
                     r"доступ\w*|охран\w*|работ\w*|услуг\w*|стоянк\w*|арендатор\w* оплачи\w*)\b")
LONG = re.compile(r"\b(?:долгосрочн|долговременн|помесячн|длительный срок)")


def duration(text):
    facts, masked = [], text
    for m in SHORT.finditer(text):
        before, after = around(text,m)
        quote = before + m[0] + after
        service = bool(SERVICE.search(quote) and not re.search(r"аренда (?:офиса|помещения|кабинета)",quote))
        mode = modality(quote)
        if re.search(r"\b(?:без|кроме|снижена|скидка)\s*$", before) or re.match(r"\s*нет\b",after):
            mode="negated"
        facts.append(evidence("duration",quote,scope="service" if service else "unit",mode=mode,period="short"))
        if service or mode=="negated":
            a,b=m.start()-len(before),m.end()+len(after)
            masked=masked[:a]+" "*(b-a)+masked[b:]
    return masked, facts


def payment_context(name, left, right):
    """Identify the agent of payment, not merely a party mentioned nearby."""
    quote = (left+" "+right).strip()
    verb=r"(?:оплачива\w*|плат\w*|оплат\w*|несет расходы|за счет)"
    def pays(actor, instrument, genitive):
        # The owner issuing an invoice or setting a tariff is not the payer.
        # Require the agent in the nominative, an instrumental passive agent,
        # or an explicit "за счет" construction.
        return bool(re.search(
            rf"\b{actor} (?:\w+ ){{0,4}}{verb}\b|\b{verb} (?:\w+ ){{0,4}}{actor}\b"
            rf"|\bоплачива\w+ (?:\w+ ){{0,3}}{instrument}\b|\bза счет {genitive}\b",quote))
    landlord=pays(r"(?:собственник|арендодатель)",r"(?:собственником|арендодателем)",r"(?:собственника|арендодателя)")
    renter=pays("арендатор","арендатором","арендатора")
    mode="negated" if NEGATED.search(quote) else "actual"
    payer="owner" if landlord else "tenant" if renter else None
    return evidence(name,quote,payer=payer,mode=mode,conflict=landlord and renter)


def engineering(subject, quote, scope, *, denied=False, future=False, ambiguous=False):
    """Resolve the predicate before projecting a number or a list of facilities."""
    mode="negated" if denied else "conditional" if future else "actual"
    return evidence(subject,quote,scope=scope,mode=mode,
                    certainty="unknown" if ambiguous or mode!="actual" or scope!="premises" else "explicit")
