"""Evidence stays local to the subject and clause which assert the fact."""
import re

BOUNDARY = re.compile(r"[;!\n]|\.(?=\s|$)|(?<!\d),|,(?!\d)|\s+(?:но|однако|при этом)\s+")
NEGATED = re.compile(r"\b(?:не (?:дае\w*|даем|дад\w*|сда\w*|предусмотр\w*|предостав\w*|возмещ\w*|компенсир\w*|оплач\w*|плат\w*|будет|будут)|отсутств\w*|исключен\w*|запрещен\w*)\b")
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


# Keep the full publication untouched. Only the analysis view loses search
# metadata. A new paragraph or a contrasting assertion can resume the offer.
MARKETING = re.compile(
    r"(?i)(?<!\w)(?:теги|тэги|хэштеги|ключевые слова|поисковые (?:слова|запросы)|"
    r"слова для поиска|для поиска|возможные виды (?:бизнеса|деятельности))\s*[:：][^\n]*"
    r"|(?:^|(?<=[.!?\n]))\s*(?:подойд[её]т для|подходит для|идеально для|под такие виды бизнеса)[^.;!?\n]*"
)
HISTORY = re.compile(r"\b(?:ранее|в прошлом|прежде|раньше|до этого|бывш\w*|было|сдавался|сдавалась|сдавали)\b")
FUTURE = re.compile(r"\b(?:в планах|освободится|освободятся|будет свобод\w*|подключим|подключат|в следующем (?:году|месяце)|через (?:\d+ )?(?:месяц\w*|год\w*|недел\w*)|в перспективе|планиру\w*|выделим|предполага\w*|"
                    r"буд(?:ет|ут|ем) (?:выдел\w*|подключ\w*|установ\w*|проведен\w*|доступ\w*)|"
                    r"после (?:подписания|заключения|согласования|замены|модернизации|подведения)|"
                    r"при (?:условии|необходимости|оплате|заключении|подписании)|по согласованию|по договоренности)\b")
UNAVAILABLE = re.compile(r"\b(?:сдан[аоы]?|занят[аоы]?|забронирован[аоы]?|недоступ\w*|уже арендован\w*)\b")
NEIGHBOUR = re.compile(r"\b(?:(?:соседн|друг)\w* (?:арендатор\w*|блок\w*|офис\w*|помещени\w*|кабинет\w*)|"
                       r"по соседству|у сосед\w*|другого арендатора)\b")
SERVICE_NOUN = re.compile(r"\b(?:парков\w*|паркинг\w*|стоянк\w*|интернет\w*|связь|клининг\w*|"
                          r"уборк\w*|охран\w*|разгрузк\w*|пропуск\w*|доступ\w*|услуг\w*|машино-?мест\w*)\b")
UNIT_NOUN = re.compile(r"\b(?:блок|кабинет|офис|помещение|склад|арендная плата|ставка аренды)\b")
CONTRAST = re.compile(r"\s+(?:но|однако|зато|а сейчас|а теперь|сейчас же)\s+")


def offer_text(text):
    return MARKETING.sub(" ",text or "")


def classify(subject, quote, *, scope="unit", unit=None, period=None):
    """Apply shared time, ownership and polarity before projecting a value."""
    normalized=quote.casefold().replace("ё","е")
    past=bool(HISTORY.search(normalized))
    future=bool(FUTURE.search(normalized))
    if subject=="area":
        # Without an effective date for the publication, a dated start
        # cannot by itself establish current availability.
        future |= bool(re.search(r"\b(?:с|после|не раньше|не ранее) (?:[а-я]+ )?(?:\d{1,2}[./-]\d{1,2}[./-])?20\d\d\b",normalized))
    negative=bool(NEGATED.search(normalized))
    if NEIGHBOUR.search(normalized):
        scope="neighbour"
    mode="negated" if negative else "past" if past else "future" if future else modality(normalized)
    return dict(evidence(subject,quote,scope=scope,mode=mode,period=period,
                         certainty="explicit" if mode=="actual" else "unknown"),
                source="description",unit=unit,negated=negative)


def belongs_to_service(left,right):
    """Associate a predicate with its head, not with an incidental amenity."""
    left=CONTRAST.split(left)[-1]
    right=CONTRAST.split(right,1)[0]
    # 'с парковкой' is an adjunct, 'с почасовой парковкой' is a service.
    right=re.sub(r"^\s*(?:предоставляется|доступна|доступен|предоставляем|дается)\s+", " ",right)
    if re.match(r"^\s*(?:(?:и )?(?:посуточн\w*|почасов\w*) )?(?:оплата )?(?:парковк|паркинг|стоянк|интернет|услуг)",right):
        return True
    if re.match(r"\s*(?:только )?(?:для пользователей |на |для |пользование |использование )?(?:интернет|связь|парковк|клининг)",right):
        return True
    services=list(SERVICE_NOUN.finditer(left))
    if not services:
        return False
    tail=left[services[-1].end():]
    if UNIT_NOUN.search(tail) or re.search(r"\b(?:сда\w*|сним\w*)\b",tail):
        return False
    if re.search(r"\bс (?:бесплатной |платной )?$",left[:services[-1].start()]) and re.search(r"аренда|на срок",tail):
        return False
    return True


SUBJECTS = {
    "equipment": r"\b(?:сда\w*|аренд[ау]|предлага\w*)\s+(?:в аренду )?(?:\w+ ){0,2}(?:кушетк[ауи]|(?:парикмахерское|маникюрное|массажное) кресло|маникюрный стол|рабочий стол)\b",
    "weekday": r"\b(?:(?:только|исключительно) )?по (?:понедельникам|вторникам|средам|четвергам|пятницам|субботам|воскресеньям|выходным)\b",
    "roommate": r"\b(?:(?:ищу|ищем|требуется|подселю|подселим) (?:себе )?(?:сосед[аку]\w*|коллег\w*|соарендатор\w*)|(?:в )?соаренд[ауые])\b",
    "seat": r"\b(?:места (?:в аренду (?:для )?мастер\w*|для мастер\w*)|(?:рабочих|торговых) мест(?:а)?|(?:рабочие|торговые) места)\b",
    "shift": r"\b(?:по полмесяца|по сменам|посменно|через день|по четным дням|по нечетным дням|аренда по дням)\b",
    "shared": r"\b(?:совместн\w* (?:аренд[аеуы]|съем[ауе]?|использовани\w* (?:помещени\w*|офиса)|использованием(?=\s*(?:[.,;!]|$)))|в совместную аренду|аренд\w* (?:вместе|совместно) с|подселение к)\b",
    "place": r"\b(?:(?:рабочее|торговое) место|место (?:в (?:офисе|кабинете|студии|салоне)|для (?:работы|мастера))|"
             r"сда\w* (?:в аренду )?(?:\d+ )?(?:рабочих |торговых )мест)\b",
    "partial": r"\b(?:стоимость|цена|ставка) за (?:1/2|половину|часть) (?:помещения|офиса|склада)\b|\b(?:сда\w* (?:в аренду )?|(?:в )?аренд[ау] |арендовать |предлагается |^)(?:только )?част[ьи] (?:офиса|кабинета|помещения|склада|зала)\b",
}
REASONS = {
    "equipment":"В аренду предлагается отдельное оборудование.",
    "weekday":"Доступна аренда только по отдельным дням.",
    "roommate":"Предлагается совместное пользование помещением.",
    "seat":"Сдаются отдельные места, а не помещение целиком.",
    "shift":"Аренда по сменам или отдельным дням вместо постоянного доступа.",
    "shared":"Предложена совместная аренда.",
    "place":"Сдаётся место, самостоятельное помещение не предложено.",
    "partial":"Уточните изоляцию и размеры сдаваемой части помещения.",
    "conflict":"Источники расходятся в описании предмета аренды. Уточните, что сдаётся отдельно.",
}


USES = {
    "services.hair":r"парикмахерск\w*|барбершоп\w*",
    "services.beauty":r"салон\w* красоты|косметическ\w* салон\w*|косметологи\w*",
    "pickup":r"пвз|пункт\w* выдачи",
    "food":r"общепит\w*|общественн\w* питани\w*",
    "food.bakery":r"пекарн\w*",
    "office":r"офис\w*",
    "retail.grocery":r"продуктов\w* магазин\w*",
}


def prohibited_uses(text):
    """Bind a refusal to its list of uses, never to the entire catalogue."""
    result=[]
    from .listing_keywords import normalized_description
    # Preserve boundaries between permitted uses and an unrelated refusal.
    text=normalized_description(offer_text(text or ""))
    text=re.sub(r"[ \t]+"," ",text)
    text=re.sub(r"\bи т\.\s*[дп]\.",lambda m:m[0].replace(".","․"),text)
    # A comma can separate activities in a shared list or two independent
    # predicates. Only a completed predicate closes the preceding list.
    text=re.sub(r"\b(сда(?:ем|ю|м|ется|дим)|разрешен[аоы]?|допускается|запрещен[аоы]?|исключен[аоы]?)\s*,\s*(?:а )?",r"\1; ",text)
    for clause in re.split(r"[.;!?\n]|\s+(?:но|зато|однако)\s+",text):
        ban=re.search(r"\b(?:не сда(?:ем|ю|м|ется|дим)|не рассматриваем|запрещен[аоы]?|исключен[аоы]?|не допускается)\b",clause)
        if not ban or HISTORY.search(clause) or re.search(r"не запрещен|отказ от|не запрещается|законом",clause):
            continue
        left,right=clause[:ban.start()],clause[ban.end():]
        if re.search(r"\b(?:по частям|частями|в субаренду|субаренд\w*|деление|дробление|перепланировк\w*|прием посетителей)\b",clause):
            continue
        if "исключен" in ban[0] and not re.search(r"\b(?:сдач\w*|под|для|аренд\w*|использовани\w*)\b",clause):
            continue
        target=re.search(r"(?:^|\s)(?:под|для) (.+)$",left)
        if target:
            uses=target[1]
        elif right.strip(" ,:-") and not re.match(r"^\s*(?:т|и др)\b",right):
            uses=re.sub(r"^.*?\b(?:под|для)\s+","",right)
        elif re.search(r"вход|проход|посещени|парков|разгруз|курени|пропуск|режим|субаренд|отказ|перепланировк",left):
            continue
        else:
            uses=left
        for code,pattern in USES.items():
            if re.search(r"\b(?:"+pattern+r")\b",uses):
                result.append(dict(format=code,quote=clause.strip().replace("․","."),source="description"))
    return result


def subject(text):
    for kind, pattern in SUBJECTS.items():
        for match in re.finditer(pattern,text):
            before, after = around(text,match)
            quote=before+match[0]+after
            context=classify("lease",quote,scope=kind)
            if context["mode"]=="past" or context["scope"]=="neighbour":
                continue
            per_seat=bool(re.search(r"(?:цена|оплата|стоимость|ставка|руб\w*|₽)\s*(?:указана )?за (?:одно |1 )?$",before))
            if kind=="shared" and "использован" in match[0] and not re.search(r"половин|часть|сда|аренд",before):
                continue
            if kind=="equipment" and re.search(r"(?:кабинет|офис|помещение|салон)\w* (?:с |вместе с )",match[0]):
                continue
            if kind=="weekday" and not re.search(r"сда|аренд",before):
                continue
            if kind in ("seat","place"):
                if re.search(r"входит|включен|включает|предоставляется бесплатно|вместимость|рассчитан",quote):
                    continue
                if not per_seat and re.search(r"(?:на|под|для) (?:\d+|\w+) $",before):
                    continue
                if kind=="seat" and not re.search(r"сда\w*|предлага\w*|аренда (?:двух|трех|\d+)",before):
                    continue
            if (NEGATED.search(before+after) or not per_seat and re.search(r"(?:под|на|оборудован[оа]?|есть|предусмотрено|каждое|за|одно на)\s+$",before)
                    or re.search(r"(?:работа|работать|персонал|охран\w*|парков\w*)\s*$",before)
                    or kind=="partial" and re.search(r"(?:изолированн\w*|отдельн\w*) (?:часть|блок|помещение)",text)):
                continue
            if re.search(r"не просто|теги|ключевые слова|не (?:только|сдается|предлагается)|не является", before):
                continue
            if kind=="place" and re.search(
                    r"\b(?:переоборудовать|превратить|организовать|разместить|оборудовать|создать|обустроить)"
                    r"(?:\s+\w+){0,3}\s*$",before):
                continue
            if kind=="place" and not per_seat and not (re.search(r"сда\w*|субаренд\w*|аренд\w*|предлага\w*",before)
                                      or re.search(r"только\s*$",before) or re.match(r"\s*(?:в |для )",after) or not before.strip(" —-:") and not after.strip()):
                continue
            uncertain = kind=="partial" or modality(before)=="conditional" or bool(re.search(r"или |также |можно ",before))
            return dict(context,certainty="unknown" if uncertain else "explicit",
                        kind=kind,reason=REASONS["partial" if uncertain else kind])


SHORT = re.compile(r"\b(?:по\s+(?:часам|суткам|дням|неделям)|(?:на|по|срок(?: аренды)?[: ]+)\s*(?:(?:\d+|один|два|двое|три|несколько|две|одну)\s+)?"
                   r"(?:час(?:а|ов)?|сутки|суток|день|дня|дней|полдня|недел[юи])|почасов\w*|посуточн\w*|понедельно|краткосрочн\w*)\b")
LONG = re.compile(r"\b(?:долгосрочн|долговременн|помесячн|длительный срок)")


def duration(text):
    facts, masked = [], text
    for m in SHORT.finditer(text):
        before, after = around(text,m)
        quote = before + m[0] + after
        service = belongs_to_service(before,after)
        claim=classify("duration",quote,scope="service" if service else "unit",period="short")
        mode=claim["mode"]
        if re.search(r"\b(?:без|кроме|снижена|скидка)\s*$", before) or re.match(r"\s*нет\b",after):
            mode="negated"
        facts.append(dict(claim,mode=mode,negated=mode=="negated"))
        if service or mode in ("negated","past"):
            a,b=m.start()-len(before),m.end()+len(after)
            masked=masked[:a]+" "*(b-a)+masked[b:]
    return masked, facts


def payment_context(name, left, right):
    """Identify the agent of payment, not merely a party mentioned nearby."""
    quote = (left+" "+right).strip()
    verb=r"(?:оплачива\w*|плат\w*|оплат\w*|возмеща\w*|компенсиру\w*|несет расходы|за счет)"
    def pays(actor, instrument, genitive):
        # The owner issuing an invoice or setting a tariff is not the payer.
        # Require the agent in the nominative, an instrumental passive agent,
        # or an explicit "за счет" construction.
        return bool(re.search(
            rf"\b{actor} (?:\w+ ){{0,4}}{verb}\b|\b{verb} (?:\w+ ){{0,4}}{actor}\b"
            rf"|\bоплачива\w+ (?:\w+ ){{0,3}}{instrument}\b|\bза счет {genitive}\b",quote))
    landlord=pays(r"(?:собственник|арендодатель)",r"(?:собственником|арендодателем)",r"(?:собственника|арендодателя)")
    renter=pays("арендатор","арендатором","арендатора")
    if re.search(r"обязательн\w* (?:платеж|доплата|расход\w*) арендатора",quote):
        renter=True
    mode="negated" if NEGATED.search(quote) or re.search(r"не обязан\w* (?:платить|оплачивать|компенсировать|возмещать)",quote) else "actual"
    payer="owner" if landlord else "tenant" if renter else None
    return evidence(name,quote,payer=payer,mode=mode,conflict=landlord and renter)


def engineering(subject, quote, scope, *, denied=False, future=False, ambiguous=False):
    """Resolve the predicate before projecting a number or a list of facilities."""
    mode="negated" if denied else "conditional" if future else "actual"
    return evidence(subject,quote,scope=scope,mode=mode,
                    certainty="unknown" if ambiguous or mode!="actual" or scope!="premises" else "explicit")
