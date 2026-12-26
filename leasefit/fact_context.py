"""Resolve list predicates before splitting the sentence into individual facts."""
import re
from .listing_keywords import FACILITIES, normalized_description

NOUNS = {code:re.compile(noun) for code,(noun,_) in FACILITIES.items()}
NOUNS["loading_access"] = re.compile(r"(?:возможност[ьи] )?(?:зон[аы] )?разгрузк[аи](?: товара)?")
# A plural object with a shared allocation says nothing about a particular unit.
SHARED = re.compile(
    r"\b(?:(?:на|для|между)\s+)?"
    r"(?:все[х]?|оба|обоих|два|двух|три|трех|четыре|четырех|пять|пяти|шесть|шести|семь|семи|"
    r"восемь|восьми|девять|девяти|десять|десяти|[а-я]+(?:надцать|надцати|дцать|дцати|десят|десяти)|"
    r"несколько|нескольких|[2-9]|\d{2,})\s+(?:(?:сдаваем|арендуем|офисн|торгов)\w*\s+)?(?:арендатор\w*|помещени[яй]|блок(?:а|и|ов)|секци(?:и|й)|офис(?:а|ы|ов))\b"
)
EACH = re.compile(r"\b(?:на |для |в )?кажд\w* (?:из )?(?:\w+ ){0,3}(?:помещени\w*|блок\w*|офис\w*)\b")


def shared_scope(q):
    return bool(SHARED.search(q) and not EACH.search(q))


OUTSIDE = re.compile(
    r"\b(?:на|для|в|у|мощность)\s+(?:весь |всего |всем |всю |всей |все )?"
    r"(?:торгов\w* (?:центр\w*|комплекс\w*)|(?:складск|логистическ|производственн)\w* комплекс\w*|бизнес[- ]центр\w*|"
    r"тц|бц|трц|комплекс[ае]?|здание|здания|здании|территори[ияю]|соседн\w* (?:блок\w*|помещени\w*|офис\w*|цех\w*|склад\w*|секци\w*))\b"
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
            negative = grouped_negative(segment)
            if negative:
                for code in negative:
                    add(code,"boolean",False,segment)
                continue
            for phrase in clauses(segment):
                q = normalized_description(phrase)
                shared = shared_scope(q) or re.search(r"\bна этаже\b", q)
                engineering = re.search(r"квт|вод[ауыо]|канализац|мокр|вентиляц|вытяж|отоплен|газ|вход|доступ|разгруз|потол|круглосуточ|24/7", q)
                if OUTSIDE.search(q) or (shared and engineering):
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
