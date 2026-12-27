"""Resolve list predicates before splitting the sentence into individual facts."""
import re
from .claim_context import engineering, classify
from .listing_keywords import FACILITIES, normalized_description

NOUNS = {code:re.compile(noun) for code,(noun,_) in FACILITIES.items()}
NOUNS["loading_access"] = re.compile(r"(?:возможност[ьи] )?(?:зон[аы] )?разгрузк[аи](?: товара)?")
# A plural object with a shared allocation says nothing about a particular unit.
SHARED = re.compile(
    r"\b(?:(?:на|для|между)\s+)?"
    r"(?:все[х]?|оба|обоих|два|двух|три|трех|четыре|четырех|пять|пяти|шесть|шести|семь|семи|"
    r"восемь|восьми|девять|девяти|десять|десяти|[а-я]+(?:надцать|надцати|дцать|дцати|десят|десяти)|"
    r"несколько|нескольких|[2-9]|\d{2,})\s+(?:(?:сдаваем|арендуем|офисн|торгов)\w*\s+)?(?:арендатор\w*|помещени[яй]|блок(?:а|и|ов)|секци(?:и|й)|павильон(?:а|ы|ов)|склад(?:а|ы|ов)|этаж(?:а|ах|ей)|кабинет(?:а|ы|ов)|офис(?:а|ы|ов))\b"
)
EACH = re.compile(r"\b(?:на |для |в )?кажд\w* (?:из )?(?:\w+ ){0,3}(?:помещени\w*|блок\w*|склад\w*|павильон\w*|кабинет\w*|офис\w*)\b")


def shared_scope(q):
    return bool(SHARED.search(q) and not EACH.search(q))


OUTSIDE = re.compile(
    r"\b(?:на|для|в|у|мощность)\s+(?:весь |всего |всем |всю |всей |все )?"
    r"(?:торгов\w* (?:центр\w*|комплекс\w*)|(?:складск|логистическ|производственн)\w* комплекс\w*|бизнес[- ]центр\w*|"
    r"тц|бц|трц|комплекс[ае]?|здание|здания|здании|территори[ияю]|(?:соседн|друг)\w* (?:арендатор\w*|кабинет\w*|блок\w*|помещени\w*|офис\w*|цех\w*|склад\w*|секци\w*))\b"
    r"|\b(?:у соседей|у оборудования|на соседнем этаже)\b"
    r"|\b(?:мощность этажа|на весь этаж|для всего этажа|после реконструкции|после переоборудования)\b"
)


def grouped_negative(text):
    clause = normalized_description(text).strip(" :-")
    if OUTSIDE.search(clause) or shared_scope(clause):
        return []
    clause = re.sub(r"^в (?:сдаваемом )?(?:блоке|помещении) ","",clause)
    start = re.match(r"^(нет|без|отсутствуют|не предусмотрены)\s+",clause)
    end = re.search(r"\s+(?:нет|отсутствуют|не предусмотрены|не подключены|не имеется)$",clause)
    if not start and not end:
        return []
    items = re.split(r"\s*,\s*|\s+(?:и|или)\s+",clause[start.end() if start else 0:end.start() if end else None])
    if len(items)<2:
        return []
    codes = []
    for item in items:
        item = item.removeprefix("ни ")
        matched = [code for code, noun in NOUNS.items() if noun.fullmatch(item)]
        if not matched:
            return []
        codes.extend(matched)
    return codes


def statements(description, clauses, add, notes):
    building_list = False
    for line in clauses(description,split_commas=False):
        heading = normalized_description(line).strip()
        if re.match(r"^(?:все )?здание (?:оснащено|оборудовано)\b", heading):
            building_list = heading.endswith(":")
            notes.append({"kind":"outside_offer","scope":"building","quote":line})
            continue
        if building_list:
            if heading.startswith(("-", "•", "—")):
                notes.append({"kind":"outside_offer","scope":"building","quote":line})
                continue
            building_list = False
        for segment in re.split(r",?\s+(?:но|зато|а также|однако|а)\s+",line,flags=re.I):
            q=normalized_description(segment).strip(" :-")
            # Resolve a single predicate for the whole list before commas
            # detach its second and third subjects from the source.
            if re.search(r"вод[аы]|водоснабж|канализац|отоплен",q):
                # Attach a trailing predicate to the list before splitting on commas.
                scope="building" if OUTSIDE.search(q) or shared_scope(q) else "premises"
                context=classify("facilities",segment,scope=scope)
                group=re.split(r"\s+(?:в соседн|у сосед|в здании|на этаже|после |будут |при условии|на территории)",q,1)
                if len(group)==2:
                    nouns=re.split(r"\s*,\s*|\s+и\s+",group[0])
                    if len(nouns)>1 and all(re.search(r"вод[ауы]|водоснабж|канализац|отоплен|вытяж|вентиляц|газоснабж|мокр",n) for n in nouns):
                        notes.append(dict(context,kind="outside_offer" if scope=="building" else "future_condition",
                                          scope=scope,certainty="unknown"))
                        continue
                # Keep qualifiers attached to every item, including after a comma.
                future=re.match(r"^(?:можно|возможн\w*|планиру\w*|после согласования)",q)
                claim=engineering("facilities",segment,scope,future=bool(future))
                if "," in q and claim["certainty"]=="unknown" and re.match(
                        r"^(?:в здании |на этаже |возможн\w* |планиру\w* |можно |на территории )"
                        r"(?:провест\w* |проведен\w* |заведен\w* |есть |подключ\w* )?"
                        r"(?:вода|воду|водоснабжение|канализация|отопление)",q) and not re.search(r"квт|в помещении|в блоке",q):
                    notes.append(dict(claim,kind="outside_offer" if scope=="building" else "future_condition"))
                    continue
                items=re.sub(r"^в (?:сдаваемое |сдаваемом )?(?:помещение|помещении|блоке|блок) ","",q)
                items=re.sub(r"^(?:проведен[аоы]|заведен[аоы]|подведен[аоы]|подключен[аоы])\s*:? *","",items)
                items=re.sub(r" (?:в (?:помещении|блоке)|проведены|заведены|подключены)$","",items)
                if re.match(r"^(?:помещение|офис|блок|кабинет) (?:оборудован|оснащен)",items):
                    items=re.sub(r"^\w+ (?:оборудован|оснащен)[оа]? +","",items)
                    for stem,ending in (("водоснабжени","ем"),("отоплени","ем"),("газоснабжени","ем"),
                                        ("канализаци","ей"),("вентиляци","ей")):
                        items=items.replace(stem+ending,stem+("е" if ending=="ем" else "я"))
                present=re.fullmatch(r"(.+?) (?:в (?:помещении|блоке) )?есть",items)
                lead_present=re.fullmatch(r"есть (.+)",items)
                if present or lead_present:
                    items=(present or lead_present)[1]
                parts=re.split(r"\s*,\s*|\s+и\s+",items)
                if (len(parts)>1 or present or lead_present and "в помещении" in q) and claim["certainty"]=="explicit" and (items!=q or len(parts)>=3 and " и " in q):
                    codes=[next((c for c,noun in NOUNS.items() if noun.fullmatch(part)),None) for part in parts]
                    if all(codes):
                        for code in codes:
                            add(code,"boolean",True,segment)
                        continue
            negative = grouped_negative(segment)
            if negative:
                for code in negative:
                    add(code,"boolean",False,segment)
                continue
            if re.search(r"квт\s*,\s*(?:подключение|выделение|ввод|присоединение)",q) and classify("power_kw",q)["mode"]=="future":
                notes.append(dict(kind="excluded_power_kw",scope="potential",quote=segment,exclusion="future"))
                continue
            for phrase in clauses(segment):
                q = normalized_description(phrase)
                shared = shared_scope(q) or re.search(r"\bна этаже\b", q)
                technical = re.search(r"квт|вод[ауыо]|канализац|мокр|вентиляц|вытяж|отоплен|газ|вход|доступ|разгруз|потол|круглосуточ|24/7", q)
                if OUTSIDE.search(q) or (shared and technical):
                    if shared and not OUTSIDE.search(q):
                        for m in re.finditer(r"\b(\d+) этаж\b", q):
                            add("floor","text",m[1],phrase,ambiguous=True)
                    notes.append({"kind":"outside_offer","scope":"building","quote":phrase})
                    continue
                if re.search(r"собственник (?:готов|обязуется)|после согласования|за дополнительную плату можно|планируется установка",q):
                    notes.append({"kind":"future_condition","scope":"potential","quote":phrase})
                    if "вытяж" in q:
                        notes.append({"kind":"potential_exhaust","quote":phrase})
                    if "квт" not in q:
                        continue
                yield phrase
