"""Deterministic, source-local extraction; never treat a capability as a fact."""
import re
from decimal import Decimal

from .listing_keywords import boolean_evidence, extra_evidence, operational_facts, normalized_description
from .characteristics import BY_CODE

VERSION = "5"
N = r"(?:\d{1,3}(?:[ \u00a0]\d{3})+|\d{1,7})(?:[.,]\d{1,2})?"
AREA_UNIT = r"(?:м[²2]|кв\.?\s*м\.?|квадратных\s+метров)"


class CardReadings(dict):
    def __setitem__(self, key, reading):
        prior = self.get(key)
        if prior and (prior.get("conflicting") or prior.get("value") != reading.get("value")):
            reading = {"value": None, "conflicting": True,
                "quote": "; ".join(dict.fromkeys([prior["quote"], reading["quote"]]))}
        super().__setitem__(key, reading)


def clauses(text):
    # Keep offsets and the original quote, including punctuation in abbreviations.
    protected = list(text)
    for m in re.finditer(r"(?:\b(?:эл|кв|к|с|т|д|руб|тыс)\.|\bкв\.?\s*м\.)", text, re.I):
        for pos in range(m.start(), m.end()):
            if protected[pos] == ".":
                protected[pos] = "\u2024"
    masked = "".join(protected)
    start = 0
    for m in re.finditer(r"[\n;!?]+|[.,](?!\d)", masked):
        if text[start:m.start()].strip():
            yield text[start:m.start()].strip()
        start = m.end()
    if text[start:].strip():
        yield text[start:].strip()


def amount(raw):
    return format(Decimal(re.sub(r"\s", "", raw).replace(",", ".")), ".2f")


def extract(description):
    candidates, notes, card = {}, [], CardReadings()
    division = bool(re.search(r"(?:делени|делится|частями|нарезк)", normalized_description(description)))

    def add(code, field, value, quote, scope="premises", ambiguous=False):
        if field == "text" and isinstance(value, str):
            value = " ".join(normalized_description(value).split())
        candidates.setdefault(code, []).append({"field": field, "value": value,
            "quote": quote, "scope": scope, "ambiguous": ambiguous})

    for quote in clauses(description):
        q = re.sub(r"^[^\w-]+", "", normalized_description(quote)).strip(" :")
        q = re.sub(r"^[-–—]\s+", "", q)
        if re.search(r"\b(?:требуется|требуемая|необходимо|необходимая|нужно|ищем)\b", q) and q != "требуется ремонт":
            notes.append({"kind": "requirement_not_fact", "quote": quote})
            continue
        building = bool(re.search(r"(?:площад[ьи]|мощност[ьи])\s+(?:всего\s+)?здания|на\s+(?:все|всё|целое)\s+здание|всего\s+(?:объекта|склада)|у\s+соседей|соседн\w+\s+(?:здани|помещени)", q))
        capability = bool(re.search(r"(?:возмож|можно|увелич|дооснаст|подключить|организовать|планиру|предполага|при\s+необходимости)", q))
        # Whole-object measurements cannot establish a rentable block's size.
        area_pattern = rf"(?:площад[ьи](?:\s+(?:помещения|блока|склада|объекта|здания))?|площадью|арендуемый\s+блок|блок|склад)\s*[:=–—-]?\s*(?:составляет\s+)?(?P<range>от\s+)?(?P<n>{N})(?P<end>\s*[-–—]\s*{N}|\s+до\s+{N})?\s*{AREA_UNIT}"
        for m in re.finditer(area_pattern, q):
            divided = division or bool(re.search(r"(?:часть)", q))
            explicit_block = bool(re.search(r"(?:площад[ьи]\s+(?:сдаваемого\s+)?блока|арендуемый\s+блок|сдается\s+блок)", q))
            scope = "building" if building else "premises"
            ambiguous = bool(m["range"] or m["end"] or re.match(r"\s*(?:[-–—]|до|или)\s*\d", q[m.end():]) or (divided and not explicit_block) or capability)
            add("area_sqm", "value", amount(m["n"]), quote, scope, ambiguous)
        # An exact current value before a separate increase clause remains current.
        power_pattern = rf"(?:эл\.?\s*мощност[ьи]|электрическ\w*\s+мощност[ьи]|электромощност[ьи]|мощност[ьи](?:\s+электросети)?|электричество|электроснабжение|выделено(?:\s+на\s+помещение)?)\s*[:=–—-]?\s*(?:составляет\s+)?(?P<range>от\s+)?(?P<n>{N})(?P<end>\s*[-–—]\s*{N}|\s+до\s+{N})?\s*(?:квт|кw)\b"
        for m in re.finditer(power_pattern, q):
            before = q[:m.start()]
            measured = q[m.start():m.end()]
            possible_before = bool(re.search(r"(?:увелич|возмож|можно|до)\w*\s*(?:до\s*)?$", before))
            # 'Мощность можно увеличить до ...' has no exact current reading.
            add("power_kw", "value", amount(m["n"]), quote,
                "building" if building or re.search(r"\bв\s+здании\b", q) else "premises", bool(m["range"] or m["end"] or re.match(r"\s*(?:[-–—]|до|или)\s*\d", q[m.end():]) or possible_before))
        upgrade = re.search(rf"(?:увелич\w*|нараст\w*)[^;.!?]*?(?:до\s*)?({N})\s*(?:квт|кw)\b", q)
        if upgrade:
            add("power_upgrade", "boolean", True, quote)
            notes.append({"kind": "potential_power_kw", "value": amount(upgrade[1]), "scope": "premises", "quote": quote})
        if re.search(r"мощност[ьи]\s+(?:можно|возможно).*?увелич", q) and not upgrade:
            add("power_upgrade", "boolean", True, quote)
        height = re.search(rf"(?:высота\s+(?:потолк(?:а|ов)|помещения)|потолки(?:\s+высотой)?)\s*(?:[:=–—-]\s*|составляет\s+)?(?P<range>от\s+)?(?P<n>{N})(?P<end>\s*[-–—]\s*{N}|\s+до\s+{N})?\s*(?P<unit>см|метр(?:а|ов)?|м)\b", q)
        if height:
            value = Decimal(height["n"].replace(",", ".")) / (100 if height["unit"] == "см" else 1)
            add("ceiling_height_m", "value", format(value, ".2f"), quote,
                "building" if building else "premises", bool(height["range"] or height["end"] or re.match(r"\s*(?:[-–—]|до|или)\s*\d", q[height.end():]) or capability))
        floor = None
        if re.search(r"\b(?:цокол\w*|цокольный\s+этаж)\b", q):
            floor = "цоколь"
        elif re.search(r"\bподвал\w*\b", q):
            floor = "подвал"
        else:
            words = {"первом": "1", "первый": "1", "втором": "2", "второй": "2", "третьем": "3", "третий": "3"}
            m = re.search(r"\b(первом|первый|втором|второй|третьем|третий)\s+этаж", q)
            number = re.search(r"\bэтаж\s*[:=]?\s*(-?\d{1,2})(?![\d/])\b|(?<!\d)(-?\d{1,2})(?:\s*[-–]?\s*[йм])?\s+этаж", q)
            floor = words[m[1]] if m else str(int(number[1] or number[2])) if number else None
        if floor is not None and not re.search(r"\bне\s+(?:перв|втор|трет|\d)", q):
            add("floor", "text", floor, quote, "building" if building else "premises", capability)
        # Boolean rules are deliberately full-clause: mentions are not assertions.
        if not building:
            for code, readings in boolean_evidence(quote).items():
                if capability and code not in {"power_upgrade", "redevelopment", "signage"}:
                    continue
                for value in readings:
                    add(code, "boolean", value, quote)
            if not capability and re.fullmatch(r"(?:помещение\s+)?с\s+отдельным\s+входом(?:\s+с\s+улицы)?|вход\s*[:=–—-]?\s*отдельный(?:\s+с\s+улицы)?", q):
                add("separate_entrance", "boolean", True, quote)
            if not capability and re.fullmatch(r"отдельный\s+вход\s+(?:со\s+двора|с\s+торца)|(?:входы\s*[:=]?\s*)?(?:два|2)\s+отдельных\s+входа", q):
                add("separate_entrance", "boolean", True, quote)
            if not capability and not re.search(r"\b(?:подойдет|подходит|нет|без)\b", q) and re.search(r"\b(?:есть\s+отдельный\s+вход|с\s+двумя\s+отдельными\s+входами)\b", q):
                add("separate_entrance", "boolean", True, quote)
            if not capability and re.fullmatch(r"отдельная\s+вытяжная\s+система\s+до\s+крыши", q):
                add("separate_exhaust", "boolean", True, quote)
            if re.fullmatch(r"водоотведение\s*[:=–—-]?\s*центральное|канализация\s*[:=–—-]?\s*центральное", q):
                add("sewerage", "boolean", True, quote)
            if not capability and re.fullmatch(r"(?:помещение\s+)?с\s+санузлом", q):
                add("restroom", "boolean", True, quote)
            if re.fullmatch(r"(?:доступ|доступность)\s*[:=]?\s*24\s*[/.,]\s*7|круглосуточный\s+доступ", q):
                add("access_24h", "boolean", True, quote)
            hours = re.fullmatch(r"(?:доступ|график\s+доступа)\s*[:=]?\s*с\s*(\d{1,2})(?::([0-5]\d))?\s+до\s*(\d{1,2})(?::([0-5]\d))?", q)
            if hours and int(hours[1]) < 24 and int(hours[3]) < 24:
                add("listing_access_hours", "text", quote, quote)
            for code, (field, readings) in extra_evidence(quote).items():
                for value in readings:
                    add(code, field, value, quote)
        # No inference from an access schedule to legal operating hours.
        for code, fact in operational_facts(quote).items():
            if code == "operating_schedule":
                code = "listing_access_hours"
                add(code, "text", quote, quote)
            else:
                add(code, "structured_value", fact.get("structured_value"), quote, ambiguous=fact.get("conflicting", False))
                if code == "unloading_methods" and fact.get("structured_value") is not None:
                    add("loading_access", "boolean", fact["structured_value"] != ["none"], quote)
        allowed = re.fullmatch(r"(?:разрешена\s+работа|разрешенный\s+режим\s+работы)\s+ежедневно\s+с\s+([0-2]?\d):([0-5]\d)\s+до\s+([0-2]?\d):([0-5]\d)", q)
        if allowed and int(allowed[1]) < 24 and int(allowed[3]) < 24:
            start, end = int(allowed[1])*60 + int(allowed[2]), int(allowed[3])*60 + int(allowed[4])
            if start != end:
                add("operating_schedule", "structured_value", {"mode": "weekly", "intervals": [[d, start, end] for d in range(7)]}, quote)
        # Explicit monetary facts only. These are card inputs, not new formulas.
        for field, noun in (("utilities", r"коммунальн\w*\s+(?:платеж\w*|услуг\w*)|коммунал\w*"),
                            ("operating", r"эксплуатационн\w*\s+(?:платеж\w*|расход\w*)")):
            if re.search(noun, q) and not capability:
                m = re.search(rf"({N})\s*(?:₽|руб(?:лей|ля|ль)?\.?)\s*(?:в\s+месяц|/\s*мес)", q)
                if m and not re.search(r"\bот\s+\d|\d\s*[-–—]\s*\d", q):
                    card[field] = {"value": amount(m[1]), "quote": quote}
                elif re.search(r"не\s+включен|оплачива\w*\s+отдельно|сверх", q):
                    card[field] = {"value": None, "quote": quote, "unknown": True}
                    notes.append({"kind": field, "quote": quote, "unknown": True})
                elif re.search(r"включен\w*\s+(?:в\s+)?(?:аренд|ставк)|вход\w*\s+в\s+аренд", q):
                    card[field] = {"value": "0.00", "quote": quote, "reason": "Включено в аренду; не начисляется повторно"}
        if not capability and not building:
            money = re.search(r"(\d[\d\s]*(?:[.,]\d{1,2})?)\s*(тыс\.?\s*)?(?:₽|руб(?:лей|ля|ль)?\.?)", q)
            if money:
                value = Decimal(re.sub(r"\s", "", money[1]).replace(",", ".")) * (1000 if money[2] else 1)
                ambiguous_money = bool(re.search(r"\b(?:от|до|около|примерно)\s+\d|\d\s*[-–—]\s*\d|\d\s*(?:₽|руб\w*\.?)\s*[-–—]\s*\d", q))
                if re.search(r"\b(?:аренд\w*|ставка)\b", q) and not re.search(r"(?:комисси|залог|эксплуатац|коммуналь)", q):
                    per_area = bool(re.search(r"(?:за|/)\s*" + AREA_UNIT, q))
                    annual = bool(re.search(r"(?:в|/)\s*год", q))
                    monthly = bool(re.search(r"(?:в|/)\s*мес(?:яц)?", q))
                    if monthly or annual:
                        card["rate" if per_area else "rent"] = {"value": None if ambiguous_money else format(value / (12 if annual else 1), ".2f"), "quote": quote, "conflicting": ambiguous_money}
                elif re.search(r"\bзалог\b", q):
                    card["deposit"] = {"value": None if ambiguous_money else format(value, ".2f"), "quote": quote, "conflicting": ambiguous_money}
                elif re.search(r"\bкомиссия\b", q):
                    card["commission"] = {"value": None if ambiguous_money else format(value, ".2f"), "quote": quote, "conflicting": ambiguous_money}
            if re.fullmatch(r"без\s+залога|залог\s*[:=]?\s*нет", q):
                card["deposit"] = {"value": "0.00", "quote": quote}
            if re.fullmatch(r"без\s+комиссии|комиссия\s*[:=]?\s*нет", q):
                card["commission"] = {"value": "0.00", "quote": quote}
            months = re.fullmatch(r"залог\s*(?:[:=]|за|в\s+размере)?\s*(\d+(?:[.,]\d+)?)\s*мес(?:яц(?:а|ев)?)?", q)
            if months:
                card["deposit_months"] = {"value": amount(months[1]), "quote": quote}
    facts = {}
    for code, readings in candidates.items():
        local = [r for r in readings if r["scope"] == "premises"]
        nonlocal_readings = [r for r in readings if r["scope"] != "premises"]
        notes.extend({"kind": code, **r} for r in nonlocal_readings)
        if not local:
            continue
        distinct = {repr((r["field"], r["value"])) for r in local}
        conflict = len(distinct) > 1 or any(r["ambiguous"] for r in local)
        fact = {"locator": "Описание объявления", "extraction": {"version": VERSION,
            "scope": "premises", "unit": BY_CODE.get(code, {}).get("unit", ""), "fragments": list(dict.fromkeys(r["quote"] for r in local)),
            "readings": local}}
        if conflict:
            fact.update(conflicting=True, text="; ".join(fact["extraction"]["fragments"])[:500])
        else:
            fact[local[0]["field"]] = local[0]["value"]
        if code == "power_upgrade":
            fact["text"] = "; ".join(fact["extraction"]["fragments"])[:500]
        facts[code] = fact
    return {"version": VERSION, "facts": facts, "notes": notes, "card": card}


def merge(structured, analysis):
    """Keep both readings on a conflict, with no preferred favorable value."""
    facts = {code: dict(fact) for code, fact in structured.items()}
    for code, reading in analysis["facts"].items():
        if code not in facts:
            facts[code] = dict(reading)
            continue
        base = facts[code]
        field = next((key for key in ("value", "boolean", "text", "structured_value") if key in base), None)
        equal = field is not None and base.get(field) == reading.get(field)
        if field == "value" and reading.get(field) is not None:
            equal = Decimal(str(base[field])) == Decimal(str(reading[field]))
        if field == "text" and code == "floor":
            from .services import normalized_text
            equal = normalized_text(code, base[field]) == normalized_text(code, reading.get(field, ""))
        base["extraction"] = reading["extraction"]
        if reading.get("conflicting") or not equal:
            base["conflicting"] = True
    return facts
