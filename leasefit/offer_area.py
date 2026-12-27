"""Separate advertised blocks from building, site and component measurements."""
import re
from .claim_context import around, classify, UNAVAILABLE
from .offer_price import clean, money, number, NUMBER, calculate

SQ = r"(?:м\s*\^?[2²]|кв\.?\s*м(?:етр\w*)?\.?|квадратн\w* метр\w*)"
SIZES = re.compile(rf"(?<![\d.,])({NUMBER})\s*{SQ}")
OBJECTS = re.compile(
    r"(?P<building>здани\w*|строени\w*|комплекс\w*)|(?P<land>территори\w*|участ\w*|земл\w*)"
    r"|(?P<hall>клиентск\w* зон\w*|торгов\w* зал\w*)|(?P<usable>полезн\w* площад\w*)"
    r"|(?P<extra>(?:бытов|подсобн|дополнительн)\w* помещени\w*|вспомогательн\w* помещени\w*)"
    r"|(?P<floor>(?:перв\w*|втор\w*|трет\w*|\d+[- ]?й?) этаж\w*)"
    r"|(?P<block>блок\w*)|(?P<office>офис\w*)|(?P<warehouse>склад\w*)"
    r"|(?P<room>помещени\w*|общая площадь|объект\w*)")
LIST = re.compile(rf"блок(?:и|ов)\s*(?:площадью|по)?\s*[:—-]?\s*"
                  rf"(?P<items>{NUMBER}(?:\s*(?:{SQ})?\s*(?:, | и | или )\s*{NUMBER})+)\s*{SQ}")
RANGE = re.compile(rf"\bот\s*({NUMBER})\s*(?:{SQ})?\s*до\s*({NUMBER})\s*{SQ}")
FLOOR = {"перв":"1","втор":"2","трет":"3"}


def parse_area(description, api=None):
    text = clean(description)
    # Restore damaged area units only after a named space or area, never a rent basis.
    if re.search(r"\d\s*[?�₽]?\s*за\s*(?:1\s*)?м[?�]",text):
        text = re.sub(r"(\b(?:офис|кабинет|площадь|помещение|блок)\s*[:—-]?\s*\d+(?:[.,]\d+)?\s*м)[?�]", r"\1²", text)
    if "этаж" in text:
        text=re.sub(r"(,\s*(?:первый|второй|третий))\s+(?=\d)", r"\1 этаж ", text)
    source = money(number(api))
    data = {"source":source,"offered":source,"scope":"offered","parts":[],"options":[]}
    # A rounded platform area can be immaterial for one request and cross
    # another request's hard boundary. Preserve the two readings for the gate.
    if source and number(source)==number(source).to_integral_value():
        for size in SIZES.finditer(text):
            actual=number(size[1])
            if not actual or not 0<abs(number(source)-actual)<1:
                continue
            before,after=around(text,size)
            claim=classify("area",before+size[0]+after,unit="m²")
            if claim["mode"]!="actual" or claim["scope"]!="unit" or re.search(
                    r"(?:здани\w*|территори\w*|участ\w*|подсоб\w*|кухн\w*|от|до|за|/)\s*$",before):
                continue
            if re.search(r"площад|офис|кабинет|помещени|сда[ею]|блок|склад",claim["quote"]) or not before.strip():
                data["rounding"]=dict(api=source,description=money(actual),quote=claim["quote"])
                break
    variable = re.search(r"(?:цена|стоимость|ставка).{0,30}(?:зависит от площади|зависимости от (?:размера|площади)|для разных площадей)",text)
    whole = re.search(r"только целиком|без деления|не делится",text)
    step = re.search(rf"(?:кратно|кратными|кратностью|с шагом|шаг деления)\s*[:—-]?\s*({NUMBER})\s*{SQ}",text)
    entire = re.search(rf"(?:сдается|сдаем|сдаются|в аренду)\s+(?:только\s+)?целиком\s*[:—-]?\s*({NUMBER})\s*{SQ}",text)
    if entire:
        value = money(number(entire[1]))
        data["parts"].append(dict(kind="room",area=value,quote=entire[0]))
        if source and source!=value:
            data.update(offered=None,scope="division_unknown",reason="Площадь объекта целиком расходится с данными источника.")
        else:
            data.update(offered=value,scope="whole")
        return data
    whole_offer = re.search(r"(?<!не )\b(?:(?:(?:сдается|сдаем|сдам|сдаю|сдают)\s+(?:(?:только|исключительно) )?|только |исключительно )(?:целиком|полностью|(?:одним|единым) (?:помещением|лотом|объектом))|без деления|не делится|(?:предлагается|сдается|сдаем|сдам|сдаю|в аренду) (?:весь|все) (?:склад|объект|помещение|офис)|(?:весь|все) (?:склад|объект|помещение|офис) (?:сдается|предлагается))\b",text)
    # Predicates of indivisibility belong to the offered unit. A building
    # containing a separately offered block is only a location.
    offered_block=re.search(r"\b(?:сда\w*|предлага\w*|в аренду)\s+(?:(?:отдельн\w*|самостоятельн\w*|офисн\w*) )?блок\b",text)
    if whole_offer and offered_block and not re.search(r"\b(?:весь склад|все здание|весь объект)\b",text):
        whole_offer=None
    if whole_offer:
        total = re.search(rf"\b(?:общая площадь|склад|помещение|объект)\s*(?:площадью\s*)?[:—-]?\s*({NUMBER})\s*{SQ}", text)
        value = money(number(total[1])) if total else source
        data.update(scope="whole",offered=value,basis=whole_offer[0])
        if not value or source and value!=source:
            data.update(scope="division_unknown",offered=None,reason="Уточните площадь объекта, сдаваемого целиком.")
        return data
    if step and not whole:
        increment = number(step[1])
        cap = number(source)
        if not cap:
            limit = re.search(rf"(?:склад|помещение|объект|общая площадь)\s*(?:площадью)?\s*({NUMBER})\s*{SQ}",text)
            cap = number(limit[1]) if limit else None
        if cap and increment and increment <= cap and cap % increment == 0:
            data.update(step=money(increment), minimum=money(increment), maximum=money(cap),
                        offered=money(cap), scope="whole", basis=step[0], variable=bool(variable))
            return data
        data.update(offered=None,scope="division_unknown",reason="Уточните общую площадь и шаг деления.")
        return data
    options = LIST.search(text)
    if options:
        data.update(offered=None,scope="division_unknown",reason="Указано несколько блоков. Выберите конкретный блок.",
                    basis=options[0],variable=bool(variable or whole),
                    options=[{"area":money(number(n)), "availability":"advertised"} for n in
                             re.split(r"\s*(?:, | и | или )\s*",re.sub(SQ,"",options["items"]))])
        return data
    interval = RANGE.search(text)
    if interval:
        low, high = map(number,interval.groups())
        data.update(minimum=money(low),maximum=money(high))
        if variable or not source or number(source) not in (low,high):
            data.update(offered=None,scope="division_unknown",reason="Указан диапазон площадей. Требуется уточнить блок.")
            return data
        data.update(reason="В объявлении диапазон. Расчёт приведён для площади из карточки источника.")
        return data
    unavailable = []
    explicit = []
    main = []
    floors = {}
    component = []
    for m in SIZES.finditer(text):
        left = re.split(r"[,;!]|\.\s",text[max(0,m.start()-85):m.start()])[-1]
        objects=list(OBJECTS.finditer(left))
        if not objects or re.search(r"(?:руб|₽|ставк|/|за)\s*$", left):
            continue
        obj=objects[-1]
        if len(left)-obj.end()>35 or re.search(r"\d",left[obj.end():]):
            continue
        value=money(number(m[1]))
        kind=obj.lastgroup
        # A lower bound, a per-unit breakdown and the next summand are not offers.
        tail=left[obj.end():].strip()
        if re.search(r"\b(?:от|до|по|и|плюс|или|свыше|менее|около)$",tail) or tail.endswith("+"):
            continue
        if kind=="warehouse" and "площадк" in tail:
            kind="land"
        part={"kind":kind,"area":value,"quote":left[obj.start():]+m[0]}
        data["parts"].append(part)
        if kind=="block":
            before,after=around(text,m)
            claim=classify("area",before+m[0]+after,scope="block",unit="m²")
            if UNAVAILABLE.search(claim["quote"]) or claim["mode"]!="actual":
                part.update(claim,certainty="unknown",availability="unconfirmed")
                unavailable.append(claim["quote"])
                continue
        if kind=="floor":
            key=FLOOR.get(obj[0][:4],obj[0].split()[0].split("-")[0])
            floors[key]=value
        elif kind in ("building","land","usable","hall","extra"):
            component.append(value)
        elif re.search(r"(?:сда[ею]тся|сдаются|аренд[ау]|сдаем|сдаваем\w*|арендуем\w*)\s*$",left[:obj.start()]) or kind=="block":
            explicit.append(value)
        elif kind!="office" or not re.search("внутри склада|в том числе|в составе|из них|включая",text):
            main.append(value)
    target=re.search(r"(?:аренд[ау]|сдается)\s+(перв(?:ого|ый)|втор(?:ого|ой)|трет(?:ьего|ий)|\d+(?=\s*(?:-?\s*й\s*)?этаж))\b",text)
    if target and floors:
        value=floors.get(FLOOR.get(target[1][:4],target[1]))
        if value:
            explicit=[value]
    if unavailable and not explicit:
        data.update(offered=None,scope="division_unknown",basis=unavailable[0],
                    reason="Блок занят или его выделение не подтверждено. Уточните доступную площадь.")
        return data
    bound = re.search(rf"\b(?:(?:возможна )?аренда|сдаем|сдается|сдам|сдаю|часть(?: помещения| склада)?|блок|минимальный блок|минимальная площадь)"
                      rf"\s*[:—-]?\s*(?P<direction>от|до)?\s*({NUMBER})\s*{SQ}",text)
    if bound and (bound["direction"] or bound[0].startswith("минимальн")):
        key = "maximum" if bound["direction"]=="до" else "minimum"
        data[key]=money(number(bound[2]))
        if key=="minimum" and source and number(source)>number(bound[2]):
            data["maximum"]=source
        data.update(offered=None,scope="division_unknown",basis=bound[0],
                    reason="Указана граница площади. Уточните фактически доступный блок и условия деления.")
        return data
    split = re.search(r"(?:сда[ею]тся|сдаются|в аренду|блок\w*|част\w*|минимальн\w* площадь\w*)\s+(?:площадью\s+)?от\s*("+NUMBER+r")\s*"+SQ,text)
    if split:
        data["minimum"]=money(number(split[1]))
    if split or (re.search(r"возможн\w* делени|аренда (?:и )?меньшей площади|аренда частями|можно разделить|сдается по частям",text) and not explicit):
        data.update(offered=None,scope="division_unknown",reason="Нужна фактическая площадь сдаваемого блока.")
        return data
    candidates=set(explicit or main)
    if data.get("rounding") and candidates=={data["rounding"]["description"]}:
        data["basis"]=data["rounding"]["quote"]
        return data
    if len(candidates)==1:
        value=candidates.pop()
        if source and source!=value and source not in component+list(floors.values())+(main if explicit else []):
            data.update(scope="division_unknown",offered=None,reason="Площадь предложения различается в источниках.",
                        options=[{"area":source,"availability":"api"},{"area":value,"availability":"description"}])
        else:
            data.update(offered=value,scope="block" if explicit else "whole" if "целиком" in text else "offered")
    elif len(candidates)>1 or (not candidates and source and source in component and not floors):
        data.update(scope="division_unknown",offered=None,reason="Неясно, какая из площадей относится к предложению.")
    return data


def apply_area(snapshot):
    api = (snapshot.get("structured_facts") or {}).get("area_sqm",{}).get("value")
    data = parse_area(snapshot.get("description"),api)
    if not (data.get("rounding") or data["parts"] or data["options"] or data.get("reason") or data.get("basis")):
        return {}
    if data["offered"] or data["scope"]=="division_unknown":
        snapshot["area"]=data["offered"]
        fragments=[r["quote"] for r in data["parts"]] or [data.get("basis") or data.get("rounding",{}).get("quote") or data["reason"]]
        fact={"locator":"Описание объявления", "extraction":{"scope":"premises","fragments":fragments}}
        if data["offered"]:
            fact["value"]=data["offered"]
        else:
            fact.update(conflicting=not bool(data.get("basis")),text=data["reason"])
        snapshot["facts"]["area_sqm"]=fact
    return data


def attach_options(data, price):
    for option in data.get("options",[]):
        rate=price.get("selected",{})
        option["monthly"]=money(calculate(rate,option["area"])) if rate.get("unit")=="m2" else None
    if data:
        if data.get("variable"):
            price.update(state="review",monthly=None,rate=None,rent=None,
                         reason="Уточните цену для выбранной площади и доступность блока.")
        price["areas"]=data
