"""Strict input boundary for untrusted model output and quote-grounded facts."""
import json
import math
import re
from copy import deepcopy
from decimal import Decimal, InvalidOperation

from leasefit.characteristics import BY_CODE

SCHEMA_VERSION = "semantic-facts-1"
STATES = ["current", "possible", "future", "negated", "unknown", "conflict", "requirement", "opinion"]
SCOPES = ["premises", "block", "building", "unknown"]
CODES = sorted({code for code, definition in BY_CODE.items() if definition["value_type"] in {"number", "text", "boolean"}} | {"building_floors", "rent", "deposit", "commission", "utilities", "operating",
    "combined_payment", "business_opinion", "division_allowed"})
BOUNDS = {"type": "object", "additionalProperties": False, "properties": {
    "min": {"type": ["number", "null"]}, "max": {"type": ["number", "null"]},
    "qualifier": {"type": "string", "enum": ["range", "at_least", "at_most", "approximate"]}},
    "required": ["min", "max", "qualifier"]}
FACT_SCHEMA = {"type": "object", "additionalProperties": False, "properties": {
    "code": {"type": "string", "enum": CODES},
    "value": {"anyOf": [{"type": ["string", "number", "boolean", "null"]}, BOUNDS]},
    "unit": {"type": "string"}, "scope": {"type": "string", "enum": SCOPES},
    "state": {"type": "string", "enum": STATES}, "quote": {"type": "string"},
    "period": {"type": "string", "enum": ["month", "year", "once", "unknown"]},
    "basis": {"type": "string", "enum": ["total", "per_sqm", "rent_months", "unknown"]},
    "services": {"type": "array", "items": {"type": "string", "enum": ["utilities", "operating", "other"]}}},
    "required": ["code", "value", "unit", "scope", "state", "quote", "period", "basis", "services"]}
OUTPUT_SCHEMA = {"type": "object", "additionalProperties": False,
    "properties": {"facts": {"type": "array", "maxItems": 100, "items": FACT_SCHEMA}}, "required": ["facts"]}


class InvalidExtraction(ValueError):
    pass


def _unique_pairs(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise InvalidExtraction("Duplicate JSON key")
        obj[key] = value
    return obj


def strict_json(value):
    try:
        return json.loads(value, object_pairs_hook=_unique_pairs,
            parse_constant=lambda value: (_ for _ in ()).throw(InvalidExtraction("Non-finite JSON number")))
    except (ValueError, TypeError) as exc:
        raise InvalidExtraction("Invalid model JSON") from exc


WORDS = {"один": 1, "одна": 1, "первом": 1, "первый": 1, "два": 2, "две": 2, "двух": 2,
    "втором": 2, "второй": 2, "три": 3, "трех": 3, "третьем": 3, "четыре": 4, "пять": 5,
    "пяти": 5, "шесть": 6, "семь": 7, "восемь": 8, "девять": 9, "десять": 10}
WORDS.update({"третий": 3, "третья": 3, "четырех": 4, "четвертый": 4, "четвертом": 4,
    "пятый": 5, "пятом": 5, "шестой": 6, "шестом": 6, "седьмой": 7, "седьмом": 7,
    "восьмой": 8, "восьмом": 8, "девятый": 9, "девятом": 9, "десятый": 10, "десятом": 10})


def generation_schema(text):
    """Constrain copying, not semantics: model still chooses code/scope/state/payment relation.

    Exact source fragments and raw magnitudes are the only allowable generated
    evidence. This does not turn them into facts until the full validator passes.
    """
    schema = deepcopy(OUTPUT_SCHEMA)
    quotes = set()
    for paragraph in text.splitlines() + [text]:
        parts, left = [], 0
        for boundary in re.finditer(r"[.!?,;]\s+", paragraph):
            prefix = paragraph[left:boundary.start() + 1]
            # A dot inside an abbreviation is not a sentence boundary.
            if re.search(r"\b(?:эл|тыс|руб|кв|пл|ул|д)\.$", prefix, re.I):
                continue
            parts.append(prefix)
            left = boundary.end()
        parts.append(paragraph[left:])
        for part in [paragraph, *parts]:
            part = part.strip()
            if 3 <= len(part) <= 1500 and not re.fullmatch(r"(?:эл|тыс|руб|кв|пл|ул|д)\.?", part, re.I):
                quotes.add(part)
                if part[-1] in ".,;!?" and len(part) > 3:
                    quotes.add(part[:-1])
    for start in range(0, len(text), 750):
        part = text[start:start + 1000].strip()
        if len(part) >= 3:
            quotes.add(part)
    if not quotes:
        return schema
    properties = schema["properties"]["facts"]["items"]["properties"]
    properties["quote"] = {"type": "string", "enum": sorted(quotes)}
    magnitudes = set()
    for raw in re.findall(r"-?\d[\d \u00a0]*(?:[.,]\d+)?", text):
        try:
            magnitudes.add(number(raw))
        except InvalidExtraction:
            continue
    written = text.casefold().replace("ё", "е")
    magnitudes.update(Decimal(v) for k, v in WORDS.items() if re.search(r"\b" + re.escape(k) + r"(?:этаж\w*)?\b", written))
    if re.search(r"включен|без\s+(?:залога|комиссии)|не\s+начисл|вход\w*\s+в", written):
        magnitudes.add(Decimal(0))
    if magnitudes:
        numbers = sorted(int(n) if n == n.to_integral() else float(n) for n in magnitudes)
        bounded = deepcopy(BOUNDS)
        for edge in ("min", "max"):
            bounded["properties"][edge] = {"anyOf": [{"type": "number", "enum": numbers}, {"type": "null"}]}
        properties["value"] = {"anyOf": [{"type": ["string", "boolean", "null"]}, {"type": "number", "enum": numbers}, bounded]}
    return schema


def number(raw):
    if isinstance(raw, bool):
        raise InvalidExtraction("Boolean is not a measurement")
    key = str(raw).casefold().replace("ё", "е").strip()
    if key in WORDS:
        return Decimal(WORDS[key])
    try:
        result = Decimal(re.sub(r"[\s\u00a0]", "", key).replace(",", "."))
    except InvalidOperation as exc:
        raise InvalidExtraction("Invalid raw numeric value") from exc
    if not result.is_finite() or abs(result) > Decimal("1000000000000"):
        raise InvalidExtraction("Measurement outside supported bounds")
    return result


def decimal_text(value):
    return format(value.normalize(), "f")


def normalize_value(fact):
    value, unit, code = fact["value"], fact["unit"].casefold().replace("ё", "е").strip(), fact["code"]
    if value is None or isinstance(value, bool):
        return value, fact["unit"]
    if code == "floor":
        raw = str(value).casefold().replace("ё", "е").strip()
        return (decimal_text(number(value)) if raw in WORDS or re.fullmatch(r"-?\d+", raw) else raw), ""
    numerical = BY_CODE.get(code, {}).get("value_type") == "number" or code in {"area_sqm", "power_kw", "potential_power_kw", "ceiling_height_m", "building_floors",
        "rent", "deposit", "commission", "utilities", "operating", "combined_payment"}
    if not numerical:
        return value, fact["unit"]
    multiplier = Decimal(1)
    target_unit = fact["unit"]
    if code in {"rent", "deposit", "commission", "utilities", "operating", "combined_payment"}:
        if fact["basis"] == "rent_months":
            target_unit = "месяц аренды"
        else:
            if not re.search(r"₽|руб|rub", unit):
                raise InvalidExtraction("Currency missing or unsupported")
            multiplier = Decimal(1000000) if "млн" in unit else Decimal(1000) if "тыс" in unit else Decimal(1)
            target_unit = "RUB"
    elif code in {"ceiling_height_m", "gate_height", "gate_width"}:
        if unit in {"см", "cm"}:
            multiplier = Decimal(".01")
        elif unit in {"мм", "mm"}:
            multiplier = Decimal(".001")
        elif unit not in {"м", "m", "метр", "метра", "метров"}:
            raise InvalidExtraction("Unsupported height unit")
        target_unit = "м"
    elif code in {"power_kw", "potential_power_kw"}:
        if unit not in {"квт", "кbт", "кw", "kw", "киловатт", "киловатта"}:
            raise InvalidExtraction("Voltage is not power")
        target_unit = "кВт"
    elif code == "area_sqm":
        if not re.fullmatch(r"м[²2]|m[²2]|кв\.?\s*м\.?|квадратн\w*\s+метр\w*", unit):
            raise InvalidExtraction("Unsupported area unit")
        target_unit = "м²"
    elif code == "floor_load":
        compact = re.sub(r"\s|\.", "", unit).replace("квм", "м²").replace("м2", "м²")
        if compact in {"кг/м²", "kg/m2", "kg/m²"}:
            multiplier = Decimal(".001")
        elif compact not in {"т/м²", "t/m2", "t/m²"}:
            raise InvalidExtraction("Unsupported floor-load unit")
        target_unit = "т/м²"
    elif code in {"room_count", "building_floors"}:
        if unit and not re.fullmatch(r"шт\.?|этаж\w*|эт\.?|комнат\w*|помещени\w*", unit):
            raise InvalidExtraction("Unsupported count unit")
        target_unit = "этаж" if code == "building_floors" else "шт."
    elif code in BY_CODE:
        if unit != BY_CODE[code]["unit"].casefold():
            raise InvalidExtraction("Unsupported characteristic unit")
        target_unit = BY_CODE[code]["unit"]
    if isinstance(value, dict):
        result = {key: (decimal_text(number(value[key]) * multiplier) if value[key] is not None else None) for key in ("min", "max")}
        result["qualifier"] = value["qualifier"]
        if result["min"] is not None and result["max"] is not None and Decimal(result["min"]) > Decimal(result["max"]):
            raise InvalidExtraction("Reversed range")
    else:
        result = decimal_text(number(value) * multiplier)
    return result, target_unit


def validate(raw, text, *, offset=0):
    data = strict_json(raw) if isinstance(raw, str) else raw
    if not isinstance(data, dict) or set(data) != {"facts"} or not isinstance(data["facts"], list) or len(data["facts"]) > 100:
        raise InvalidExtraction("Unexpected extraction shape")
    result = []
    for fact in data["facts"]:
        if not isinstance(fact, dict) or set(fact) != set(FACT_SCHEMA["required"]):
            raise InvalidExtraction("Unexpected fact fields")
        if fact["code"] not in CODES or fact["scope"] not in SCOPES or fact["state"] not in STATES:
            raise InvalidExtraction("Unknown code, scope or state")
        if not isinstance(fact["period"], str) or not isinstance(fact["basis"], str) or fact["period"] not in {"month", "year", "once", "unknown"} or fact["basis"] not in {"total", "per_sqm", "rent_months", "unknown"}:
            raise InvalidExtraction("Unknown payment dimension")
        if not isinstance(fact["services"], list) or len(fact["services"]) > 3 or any(not isinstance(x, str) or x not in {"utilities", "operating", "other"} for x in fact["services"]):
            raise InvalidExtraction("Unknown service group")
        if not isinstance(fact["unit"], str) or len(fact["unit"]) > 50 or not isinstance(fact["quote"], str):
            raise InvalidExtraction("Invalid unit or quote type")
        quote = fact["quote"]
        start = text.find(quote)
        if not 3 <= len(quote) <= 1500 or start < 0:
            raise InvalidExtraction("Quote is absent from the source")
        value = fact["value"]
        if isinstance(value, dict):
            if set(value) != {"min", "max", "qualifier"} or value["qualifier"] not in {"range", "at_least", "at_most", "approximate"}:
                raise InvalidExtraction("Invalid range or qualifier")
            if all(value[k] is None for k in ("min", "max")) or any(type(value[k]) not in (int, float, type(None)) for k in ("min", "max")):
                raise InvalidExtraction("Empty or non-numeric interval")
            if (value["qualifier"] == "at_least" and (value["min"] is None or value["max"] is not None)
                or value["qualifier"] == "at_most" and (value["max"] is None or value["min"] is not None)
                or value["qualifier"] == "range" and any(value[k] is None for k in ("min", "max"))):
                raise InvalidExtraction("Interval does not match qualifier")
        elif not isinstance(value, (str, int, float, bool, type(None))):
            raise InvalidExtraction("Invalid value type")
        if isinstance(value, float) and not math.isfinite(value):
            raise InvalidExtraction("Non-finite number")
        definition = BY_CODE.get(fact["code"])
        if definition and value is not None:
            kind = definition["value_type"]
            if kind == "boolean" and type(value) is not bool:
                raise InvalidExtraction("Boolean characteristic requires a boolean value")
            if kind == "number" and not isinstance(value, dict) and (type(value) not in (int, float)):
                raise InvalidExtraction("Measurement requires a numeric value")
            if kind == "text" and type(value) not in (str, int):
                raise InvalidExtraction("Text characteristic requires text")
            if kind not in {"number", "boolean", "text"}:
                raise InvalidExtraction("Structured characteristic requires a dedicated adapter")
        if fact["code"] in {"rent", "deposit", "commission", "utilities", "operating", "combined_payment", "building_floors", "potential_power_kw"} and value is not None and type(value) not in (int, float, dict):
            raise InvalidExtraction("Numeric fact cannot contain boolean or text")
        if fact["code"] == "division_allowed" and value is not None and type(value) is not bool:
            raise InvalidExtraction("Division capability requires a boolean")
        if isinstance(value, str) and len(value) > 500:
            raise InvalidExtraction("Value text too long")
        normalized, unit = normalize_value(fact)
        # Schema validity alone does not ground a value. Require raw magnitudes in its quotation.
        raw_numbers = ([v for k, v in value.items() if k in {"min", "max"} and v is not None]
                       if isinstance(value, dict) else [value] if isinstance(value, (int, float)) and not isinstance(value, bool) else [])
        written = re.sub(r"\s+", " ", quote.casefold().replace("ё", "е"))
        magnitudes = {number(m) for m in re.findall(r"-?\d[\d \u00a0]*(?:[.,]\d+)?", written)}
        magnitudes.update(Decimal(v) for k, v in WORDS.items() if re.search(r"\b" + re.escape(k) + r"(?:этаж\w*)?\b", written))
        included_zero = value == 0 and fact["code"] in {"operating", "utilities", "deposit", "commission"} and bool(re.search(r"включен|без\s+(?:залога|комиссии)|не\s+начисл|вход\w*\s+в", written))
        if not included_zero and any(number(v) not in magnitudes for v in raw_numbers):
            raise InvalidExtraction("Numeric value not present in quotation")
        if (definition and definition["value_type"] == "number" and type(value) in (int, float)
            and re.search(r"\b(?:от|до|около|примерно|более|менее)\s+\d|\d\s*[-–—]\s*\d", written)
            and not re.search(r"увелич|подключ|можно|возмож", written)):
            raise InvalidExtraction("An interval or bound cannot become an exact scalar")
        if fact["code"] == "floor" and isinstance(value, (str, int)) and re.fullmatch(r"\d+", str(value)):
            if number(value) not in magnitudes:
                raise InvalidExtraction("Floor number absent from quotation")
        if fact["code"] == "combined_payment" and len(set(fact["services"])) < 2:
            raise InvalidExtraction("Combined payment requires at least two explicit services")
        if fact["code"] == "building_floors" and not re.search(r"этаж|уров", written):
            raise InvalidExtraction("Building storey count has no matching statement in the quote")
        if fact["code"] in {"water_supply", "sewerage"} and re.fullmatch(r"санузел[. ]*", written):
            raise InvalidExtraction("Restroom does not establish utilities")
        if fact["code"] == "first_line" and re.search(r"подвал|цокол|этаж", written) and not re.search(r"лини|фасад|улиц", written):
            raise InvalidExtraction("Floor information cannot prove street frontage; omit first_line without a separate explicit statement")
        if fact["code"] == "access_24h" and re.search(r"охран|видеонаблюд", written) and not re.search(r"доступ|вход", written):
            raise InvalidExtraction("Security does not establish access_24h; omit it without an explicit access statement")
        if fact["code"] == "use_restrictions" and not re.search(r"запрещ|нельзя|только|огранич|разреш|не допуска", written):
            raise InvalidExtraction("Building type is not a use restriction; omit use_restrictions without an explicit restriction")
        if fact["code"] == "business_opinion" and not re.search(r"подойд|идеальн|\bпод\s|можно\s+использ|для\s+(?:кафе|торгов|офис|пвз|склад|производ|магазин|пекар|услуг)", written):
            raise InvalidExtraction("An existing property type is not a seller suitability opinion; omit business_opinion without an explicit proposed use")
        context_start = max(text.rfind("\n", 0, start), text.rfind(". ", 0, start)) + 1
        ends = [pos for separator in ("\n", ". ") if (pos := text.find(separator, start + len(quote))) >= 0]
        context_end = min(ends) if ends else len(text)
        context = text[context_start:context_end].strip()
        if fact["code"] in {"power_kw", "potential_power_kw"} and not re.search(r"к\s*[вb]\s*т|\bkw\b|киловат", context.casefold()):
            raise InvalidExtraction("Power unit is absent from governing source context")
        if fact["code"] == "ceiling_height_m":
            raw_unit = fact["unit"].casefold()
            if raw_unit in {"м", "m", "метр", "метра", "метров"} and re.search(r"\d\s*см\b", written) and not re.search(r"\d\s*м\b", written):
                raise InvalidExtraction("Centimetres cannot be declared as metres")
        if (definition and definition["value_type"] == "boolean" and value is True and re.search(r"\bнет\b|\bбез\b|отсутств", written)):
            raise InvalidExtraction("Positive boolean contradicts negation; use a narrower exact quotation")
        if fact["state"] == "current" and fact["code"] in {"power_kw", "area_sqm", "ceiling_height_m", "floor"}:
            numeric = re.search(r"\d|перв\w*|втор\w*|треть\w*|четверт\w*", written)
            before = written[:numeric.start()] if numeric else written
            after = written[numeric.end():] if numeric else ""
            if re.search(r"возмож|планиру|можно|требу|необходимо|ищем", before) or re.search(r"(?:квт|м²|метр\w*)?\s*(?:нет|отсутствует)", after):
                raise InvalidExtraction("Current measurement contradicts explicit modality or negation")
            if fact["scope"] in {"premises", "block"}:
                building_at = max(before.rfind("здани"), before.rfind("на все здание"))
                unit_at = max(before.rfind("блок"), before.rfind("помещени"))
                if building_at >= 0 and building_at > unit_at:
                    raise InvalidExtraction("Building measurement projected onto premises")
        if fact["state"] == "negated" and isinstance(value, bool) and value:
            raise InvalidExtraction("Negated boolean cannot assert presence")
        # A combined charge cannot be replicated as two separate services.
        if len(set(fact["services"])) > 1 and fact["code"] != "combined_payment":
            raise InvalidExtraction("Combined payment represented as separate charges")
        if fact["code"] in {"utilities", "operating"} and set(fact["services"]) - {fact["code"]}:
            raise InvalidExtraction("Service allocation contradicts payment code")
        result.append({**fact, "normalized_value": normalized, "normalized_unit": unit,
            "start": start + offset, "end": start + offset + len(quote), "confidence": None,
            "context_quote": context, "context_start": text.find(context, context_start) + offset})
    return result
