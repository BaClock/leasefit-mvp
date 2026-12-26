"""Full address keys; a street alone never identifies an administrative district."""
import json
import re
from .geography import place_key, districts_for_city, district_key

KINDS = {"микрорайон":r"микрорайон|мкр(?:-н)?\.?|м-н","улица": r"улица|ул\.?", "проспект": r"проспект|просп\.?|пр[- ]?к?т", "переулок": r"переулок|пер\.?", "шоссе": r"шоссе|ш\.?", "магистраль": r"магистраль", "площадь": r"площадь|пл\.?", "набережная": r"набережная|наб\.?", "проезд": r"проезд", "бульвар": r"бульвар|б[- ]?р"}
HOUSE = re.compile(r"(?:(?:д(?:ом)?|зд(?:ание)?)\.?\s*)?(?P<house>\d+\s*[а-яa-z]?(?:\s*/\s*\d+[а-яa-z]?)?)(?:\s*(?:корпус|корп\.?|к\.?)\s*(?P<corpus>\d+[а-яa-z]?(?:/\d+[а-яa-z]?)?))?(?:\s*(?:строение|стр\.?|с\.?)\s*(?P<building>\d+[а-яa-z]?))?(?:\s*(?:литера|лит\.?)\s*(?P<letter>[а-яa-z]))?\s*$", re.I)


def city_key(city):
    return re.sub(r"^(?:город|г\.)\s*", "", place_key(city)).strip()


def address_key(city, address, *, street="", house=""):
    city = city_key(city)
    text = place_key(address or "")
    if street and house:
        combined = address_key(city, f"{street}, {house}")
        if combined:
            return combined
    elif city:
        text = re.sub(r"(?:^|,\s*)(?:г\.?\s*)?" + re.escape(city) + r"(?:\s+г\.?)?(?=\s|,|$)\s*[,]?", "", text).strip(" ,")
    # Normalize visually identical characters, keeping slashes and suffixes distinct.
    text = text.translate(str.maketrans("abcekmoptxy–—","авсекмортху--"))
    text = re.sub(r"\s*-\s*", "-", text)
    text = re.sub(r"(?<=\d),\s*(?=(?:корпус|корп\.?|к\.?\s*\d|строение|стр\.?|с\.?\s*\d|литера|лит\.)\s*)"," ",text)
    first, comma, rest = text.partition(",")
    if comma and HOUSE.fullmatch(first.strip()) and not re.fullmatch(r"\d{6}",first.strip()):
        text = rest.strip()+", "+first.strip()
    match = HOUSE.search(text)
    if not city or not match:
        return None
    street_text = text[:match.start()].strip(" ,")
    # Strip country/region prefixes, but never silently accept a different city.
    parts = [p.strip() for p in street_text.split(",") if p.strip()]
    micro = [p for p in parts if re.match(r"^(микрорайон|мкр\.?|м-н) ",p) or p.endswith(" м-н")]
    parts = [p for p in parts if p != "россия" and not re.fullmatch(r"\d{6}", p) and "область" not in p and not p.endswith((" район", " обл.", " м-н", " ж/м")) and not p.startswith(("микрорайон ", "мкр. ", "мкр ", "жилмассив ", "жилой массив "))]
    districts = {place_key(name) for name in districts_for_city(city)}
    if len(parts) > 1:
        parts = [part for part in parts if district_key(part) not in districts and not part.endswith(" жилмассив")]
    if not parts and len(micro)==1:
        parts=micro
    if len(parts) != 1:
        return None
    street_text = parts[0]
    kind = None
    for canonical, expression in KINDS.items():
        pattern = rf"(?:^(?:{expression})(?:\s+|(?<=\.))|\s+(?:{expression})$)"
        if re.search(pattern, street_text):
            kind = canonical
            street_text = re.sub(pattern, "", street_text).strip()
            break
    street_text = re.sub(r"^(?:им\.?|имени)\s+", "", street_text)
    if not kind or not street_text:
        return None
    values = {k: re.sub(r"\s", "", (v or "")).translate(str.maketrans("abcekmoptxy", "авсекмортху")) for k, v in match.groupdict().items()}
    return {"city": city, "street_type": kind, "street": street_text, **values}


def key_string(parts):
    return json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":")) if parts else ""
