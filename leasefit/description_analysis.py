"""Deterministic, source-local extraction; never treat a capability as a fact."""
import re
from decimal import Decimal

from .listing_keywords import boolean_evidence, extra_evidence, operational_facts, normalized_description
from .characteristics import BY_CODE

VERSION = "8.0"
N = r"(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d{1,7})(?:[.,]\d{1,2})?"
AREA_UNIT = r"(?:м[²2]|кв\.?\s*м\.?|квадратных\s+метров)"


class CardReadings(dict):
    def __setitem__(self, key, reading):
        prior = self.get(key)
        if prior and (prior.get("conflicting") or prior.get("value") != reading.get("value")):
            reading = {"value": None, "conflicting": True,
                "quote": "; ".join(dict.fromkeys([prior["quote"], reading["quote"]]))}
        super().__setitem__(key, reading)


def clauses(text, *, split_commas=True):
    # Keep offsets and the original quote, including punctuation in abbreviations.
    protected = list(text)
    for m in re.finditer(r"(?:\b(?:эл|кв|к|с|т|д|р|руб|тыс|мес)\.|\bкв\.?\s*м\.)", text, re.I):
        for pos in range(m.start(), m.end()):
            if protected[pos] == ".":
                protected[pos] = "\u2024"
    masked = "".join(protected)
    start = 0
    for m in re.finditer(r"[\n;!?]+|" + (r"[.,](?!\d)" if split_commas else r"[.](?!\d)"), masked):
        if text[start:m.start()].strip():
            yield text[start:m.start()].strip()
        start = m.end()
    if text[start:].strip():
        yield text[start:].strip()


def amount(raw):
    return format(Decimal(re.sub(r"\s", "", raw).replace(",", ".")), ".2f")


def power_mentions(q, quote, building, add, notes):
    from .fact_context import shared_scope
    from .claim_context import engineering, classify
    pattern = rf"(?<![\d.,])(?P<lower>не\s+менее\s+|от\s+)?(?P<n>{N})(?P<end>\s*[-–—]\s*{N}|\s+до\s+{N})?\s*(?:квт|кw)\b"
    previous_end = 0
    for m in re.finditer(pattern, q):
        prefix = q[previous_end:m.start()]
        suffix = q[m.end():]
        previous_end = m.end()
        negated = bool(re.search(r"(?:\bнет|\bбез|отсутств\w*)\s+(?:(?:выделенн\w*|электрическ\w*)\s+)?мощност\w*\s*[:=–—-]?\s*$|\bне\s*(?:(?:выдел|подключ|предостав|доступ)\w*\s*)?$", prefix)
            or re.match(r"\s*(?:(?:пока|сейчас|здесь)\s+)?(?:нет|отсутств\w*|не\s+(?:будут|будет|выдел\w*|подключ\w*|предостав\w*|доступ\w*))\b", suffix))
        if re.match(r'\s*нет\s+(?:возможност|отдельн|вод|канализ|вент|вход|увелич)', suffix):
            negated = False
        negated |= bool(re.search(r"\b(?:нет|отсутствует|не подведен[аоы]?|не подключен[аоы]?)\s*$",prefix)
                        or re.match(r"\s*(?:к (?:этому |данному )?(?:помещению|офису|блоку) )?не (?:относятся|относится|подведены|подключены|принадлежат)",suffix))
        scope_owner = re.search(r"\bв резерве (?:у )?(?:собственника|арендодателя)\b",prefix+" "+suffix)
        possible = bool(re.search(r"(?:заявк\w*|запрошен\w*|в перспективе|ожидается|после согласования|после заключения договора|будут|будет|готов|планируется|вопрос о выделении|на согласовании|после модернизации|возмож\w*|можно|увелич\w*|нараст\w*|подключени\w*|подключить|планиру\w*|обсужда\w*|неподтвержден\w*|предполож\w*|ориентировоч\w*)[^;.!?]*$", prefix)
            or re.match(r"\s*(?:возмож\w*|обсужда\w*|планиру\w*|решается|на согласовании|в перспективе|по заявке|ожидается|после (?:согласования|модернизации|заключения договора|реконструкции)|будут|будет|запрошен\w*)\b", suffix))
        scope = 'building' if building or re.search(r"\bв\s+здании\b|генератор", q) else 'premises'
        if re.search(r'(?:мощност\w*\s+(?:печ\w*|оборудован\w*|станк\w*|бойлер\w*)|(?:печь|станок|бойлер|кондиционер)\s*[:=–—-]?\s*$)', prefix):
            scope = 'equipment'
        if re.search(r"общая мощность(?! (?:помещения|блока))", prefix) or shared_scope(q):
            scope = "shared"
        if scope_owner:
            scope="owner"
        value = amount(m['n'])
        context=classify("power_kw",prefix+m[0]+suffix,scope=scope,unit="кВт")
        if context["mode"]=="past" or context["scope"]=="neighbour":
            notes.append(dict(context,kind="excluded_power_kw",value=value,quote=quote,
                              reason="Мощность относится к прежним условиям или другому объекту"))
            continue
        possible=possible or context["mode"]=="future"
        claim=engineering("power_kw",quote,scope,denied=negated,future=possible)
        if claim["mode"]=="conditional" and re.search("будут|будет|после заключения договора|после согласования|после модернизации|заявк|в перспективе|запрошен|ожидается",prefix+" "+suffix):
            notes.append({"kind":"potential_power_kw","value":value,"scope":scope,"quote":quote})
        if claim["mode"]!="actual":
            notes.append({'kind':'excluded_power_kw', 'value':value, 'scope':claim["scope"], 'quote':claim["quote"],
                          'reason':'Значение отрицается; текущая мощность не установлена' if negated else 'Возможное подключение не является текущей мощностью',
                          'exclusion':claim["mode"]})
            continue
        pending = re.match(r"\s*(?:уже )?(?:в процессе оформления|на оформлении|оформляется)",suffix)
        lower = bool(m['lower'])
        upper = re.search(r'\b(до|менее|меньше|не\s+более|не\s+выше|максимум)\s*$', prefix)
        if upper:
            notes.append(dict(kind="power_upper_bound",maximum=value,quote=quote,
                              exclusive=upper[1] in ("менее","меньше"),
                              reason="Известна только верхняя граница мощности"))
        add('power_kw', 'value', value, quote, scope,
            bool(pending or lower or upper or m['end'] or re.match(r"\s*(?:[-–—]|до|или)\s*\d", suffix)))
        if lower:
            notes.append({'kind':'power_lower_bound', 'minimum':value, 'quote':quote,
                          'reason':'Указана нижняя граница, точное текущее значение неизвестно'})
    # Units can be omitted from an increase following a current kW reading.
    upgrade = re.search(rf"(?:увелич\w*|нараст\w*)[^;.!?]*?(?:до\s*)?({N})(?:\s*(?:квт|кw)\b)?", q)
    if upgrade and not re.search(r"невозмож|нельзя|не\s+мож", q[:upgrade.start()+40]):
        add('power_upgrade', 'boolean', True, quote)
        notes.append({'kind':'potential_power_kw','value':amount(upgrade[1]),'scope':'premises','quote':quote})
    elif re.search(r"мощност[ьи]\s+(?:можно|возможно).*?увелич", q):
        add('power_upgrade', 'boolean', True, quote)


def extract(description):
    from .claim_context import offer_text
    description=offer_text(description)
    candidates, notes, card = {}, [], CardReadings()
    division = bool(re.search(r"(?:делени|делится|частями|нарезк)", normalized_description(description)))

    def add(code, field, value, quote, scope="premises", ambiguous=False):
        if field == "text" and isinstance(value, str):
            value = " ".join(normalized_description(value).split())
        candidates.setdefault(code, []).append({"field": field, "value": value,
            "quote": quote, "scope": scope, "ambiguous": ambiguous})

    from .fact_context import statements
    for quote in statements(description, clauses, add, notes):
        q = re.sub(r"^[^\w-]+", "", normalized_description(quote)).strip(" :")
        q = re.sub(r"^[-–—]\s+", "", q)
        if re.search(r"\b(?:требуется|требуемая|необходимо|необходимая|нужно|ищем)\b", q) and q != "требуется ремонт":
            notes.append({"kind": "requirement_not_fact", "quote": quote})
            continue
        building = bool(re.search(r"(?:площад[ьи]|мощност[ьи])\s+(?:всего\s+)?здания|на\s+(?:все|всё|целое)\s+здание|всего\s+(?:объекта|склада)|у\s+соседей|соседн\w+\s+(?:здани|помещени)", q))
        capability = bool(re.search(r"(?:возмож|можно|увелич|дооснаст|подключить|организовать|планиру|предполага|при\s+необходимости)", q))
        if re.search(r"\b(?:в соседн\w* (?:блок|офис)|в здании|на (?:весь )?участ\w*|для всего этажа|на весь комплекс|после переоборудования|на территории участка)",q):
            notes.append({"kind":"outside_offer","scope":"other","quote":quote})
            continue
        if re.search(r"(?:провести|подключить|подвести|проведение)\s+(?:воду|воды|водоснабжение)", q) and capability:
            notes.append({"kind":"potential_water","quote":quote})
        if capability and re.search(r"вытяжк",q):
            notes.append({"kind":"potential_exhaust","quote":quote})
        if re.search(r"разгрузк\w*.*(?:только|ночью|по графику|с \d+)", q):
            notes.append({"kind":"restricted_unloading","quote":quote})
            add("unloading_methods","text",quote,quote,ambiguous=True)
            continue
        if not building and not capability:
            if re.fullmatch(r"(?:размещение )?вывеск[аи](?: на фасаде)? (?:разрешен[оа]|запрещен[оа])",q):
                add("signage","boolean","разрешен" in q,quote)
            q=re.sub(r"^в (?:сдаваемом |арендуемом )?(?:блоке|помещении)\s+","",q)
        # Whole-object measurements cannot establish a rentable block's size.
        area_pattern = rf"(?:площад[ьи](?:\s+(?:помещения|блока|склада|объекта|здания))?|площадью|арендуемый\s+блок|блок|склад)\s*[:=–—-]?\s*(?:составляет\s+)?(?P<range>от\s+)?(?P<n>{N})(?P<end>\s*[-–—]\s*{N}|\s+до\s+{N})?\s*{AREA_UNIT}"
        for m in re.finditer(area_pattern, q):
            divided = division or bool(re.search(r"(?:часть)", q))
            explicit_block = bool(re.search(r"(?:площад[ьи]\s+(?:сдаваемого\s+)?блока|арендуемый\s+блок|сдается\s+блок)", q))
            scope = "building" if building else "premises"
            ambiguous = bool(m["range"] or m["end"] or re.match(r"\s*(?:[-–—]|до|или)\s*\d", q[m.end():]) or (divided and not explicit_block) or capability)
            add("area_sqm", "value", amount(m["n"]), quote, scope, ambiguous)
        # Classify each numeric mention using its own subject and immediate suffix.
        start = len(notes)
        power_mentions(q, quote, building, add, notes)
        if re.search(r"увелич\w*(?: еще)? на\s*\d", q):
            present = {x["value"] for x in candidates.get("power_kw",[])
                       if x["scope"]=="premises" and not x["ambiguous"]}
            for note in notes[start:]:
                if note["kind"]=="potential_power_kw":
                    note["addition"]=note.pop("value")
                    if len(present)==1:
                        note["value"]=format(Decimal(next(iter(present)))+Decimal(note["addition"]),".2f")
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
            # Vehicle access itself is a capability. Plans to build a road are not access.
            if re.fullmatch(r"(?:есть )?(?:возможность подъезда|подъезд) грузового транспорта",q):
                add("truck_access","boolean",True,quote)
            if not capability and not re.search(r"\b(?:нет|без|не|отсутств\w*)\b",q):
                installed = re.fullmatch(
                    r"(?:(?:помещение|офис|блок|кабинет) )?(?:оборудован[оа]?|оснащен[оа]?) (.+)", q)
                if installed:
                    facilities = {"водоснабжением":"water_supply","водой":"water_supply",
                                  "канализацией":"sewerage","отоплением":"heating",
                                  "вентиляцией":"ventilation"}
                    items = re.split(r"\s+и\s+|,\s*",installed[1])
                    if all(item in facilities for item in items):
                        for item in items:
                            add(facilities[item],"boolean",True,quote)
                if re.fullmatch(r"(?:вода|водоснабжение) (?:заведена|заведено|подведена|подведено)(?: в (?:помещение|блок))?|подведен[ао] (?:вода|водоснабжение)",q):
                    add("water_supply","boolean",True,quote)
                if re.fullmatch(r"(?:есть |имеется )?раковина с подключением(?: к водоснабжению)?",q):
                    add("wet_points","boolean",True,quote)
                    add("water_supply","boolean",True,quote)
                if re.fullmatch(r"(?:есть )?(?:две|три|четыре|[1-9]\d*) мокр\w* точ\w*",q):
                    add("wet_points","boolean",True,quote)
                if re.fullmatch(r"(?:центральное )?водоснабжение и (?:канализация|отопление)",q):
                    add("water_supply","boolean",True,quote)
                    add("heating" if "отопление" in q else "sewerage","boolean",True,quote)
                if re.fullmatch(r"(?:удобная )?разгрузка с улицы|сквозной проезд и удобная разгрузка с улицы|грузовой пандус|пандус для грузов",q):
                    add("loading_access","boolean",True,quote)
                if re.fullmatch(r"(?:есть )?(?:погрузочные ворота|ворота для разгрузки|разгрузка через ворота)",q):
                    add("loading_access","boolean",True,quote)
                if re.fullmatch(r"отдельный вход на (?:ул|улиц\w*)(?: .+)?|(?:сдам |сдается )?помещение с отдельным входом в новом жилом комплексе",q):
                    add("separate_entrance","boolean",True,quote)
            for code, readings in boolean_evidence(q).items():
                if code=="accessible_entrance" and re.search(r"грузов\w* пандус|пандус для груз",q):
                    continue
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
    from .description_finance import payments
    for quote in clauses(description, split_commas=False):
        readings, payment_notes = payments(quote)
        for field, reading in readings:
            card[field] = reading
        notes.extend(payment_notes)
    # A ban on one route does not prohibit another explicitly available route.
    routes=candidates.get("unloading_methods",[])
    if any(r["value"] in (["service"],["street"],["dock"]) for r in routes):
        for code in ("loading_access","unloading_methods"):
            for reading in candidates.get(code,[])[:]:
                q=normalized_description(reading["quote"])
                if re.search(r"со двора (?:невозможна|запрещена)",q):
                    notes.append(dict(reading,kind="restricted_unloading",route="yard"))
                    candidates[code].remove(reading)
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
        if code=="power_kw" and len(local)==1 and conflict and not nonlocal_readings:
            bounds=[n for n in notes if n.get("kind")=="power_upper_bound" and n["quote"]==local[0]["quote"]]
            if len(bounds)==1 and not re.search(r"\d\s*(?:[-–—]|до)\s*\d",local[0]["quote"]):
                fact["extraction"]["upper_bound"]=bounds[0]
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
    for note in analysis['notes']:
        base = facts.get('power_kw')
        if not base or base.get('value') is None or note.get("kind") not in {
                "excluded_power_kw","outside_offer","power_kw","potential_power_kw","future_condition"}:
            continue
        # Do not project the API value when the only corresponding text
        # identifies another object or a future/denied supply.
        if note["kind"]=="power_kw" and note.get("scope")=="premises":
            continue
        current=analysis["facts"].get("power_kw",{})
        if (not current.get("conflicting") and current.get("value") is not None
                and Decimal(str(current["value"]))==Decimal(str(base["value"])) and note.get("exclusion")!="negated"):
            continue
        values=re.findall(r"(\d+(?:[.,]\d+)?)\s*(?:квт|кw)\b",note.get("quote","").lower())
        if note.get("value") is not None and values:
            values=[str(note["value"])]
        if any(Decimal(str(base["value"]))==Decimal(v.replace(",",".")) for v in values):
            base['conflicting'] = True
            provenance = base.setdefault('extraction', {'version':VERSION, 'scope':'premises', 'unit':'кВт', 'fragments':[]})
            provenance['fragments'] = list(dict.fromkeys([*provenance['fragments'], note['quote']]))
    return facts
