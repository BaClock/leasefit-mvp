"""Resolve list predicates before splitting the sentence into individual facts."""
import re
from .listing_keywords import FACILITIES, normalized_description

NOUNS = {code:re.compile(noun) for code,(noun,_) in FACILITIES.items()}
NOUNS["loading_access"] = re.compile(r"(?:возможност[ьи] )?(?:зон[аы] )?разгрузк[аи](?: товара)?")
OUTSIDE = re.compile(
    r"\b(?:на|для|в|у|мощность)\s+(?:весь |всего |всем |всю |всей |все )?"
    r"(?:торгов\w* (?:центр\w*|комплекс\w*)|производственн\w* комплекс\w*|бизнес[- ]центр\w*|"
    r"тц|бц|трц|здание|здания|здании|территори[ияю]|соседн\w* (?:блок\w*|помещени\w*|офис\w*|цех\w*|склад\w*|секци\w*))\b"
    r"|\b(?:мощность этажа|на весь этаж|для всего этажа|после реконструкции|после переоборудования)\b"
)


def grouped_negative(text):
    clause = normalized_description(text).strip(" :-")
    if OUTSIDE.search(clause):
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
    for line in clauses(description,split_commas=False):
        for segment in re.split(r",?\s+(?:но|зато|а также|однако|а)\s+",line,flags=re.I):
            negative = grouped_negative(segment)
            if negative:
                for code in negative:
                    add(code,"boolean",False,segment)
                continue
            for phrase in clauses(segment):
                q = normalized_description(phrase)
                if OUTSIDE.search(q) and not re.search(r"\b(?:первом|втором|третьем|\d+) этаже здания\b",q):
                    notes.append({"kind":"outside_offer","scope":"building","quote":phrase})
                    continue
                if re.search(r"собственник (?:готов|обязуется)|после согласования|за дополнительную плату можно|планируется установка",q):
                    notes.append({"kind":"future_condition","scope":"potential","quote":phrase})
                    if "вытяж" in q:
                        notes.append({"kind":"potential_exhaust","quote":phrase})
                    if "квт" not in q:
                        continue
                yield phrase
