"""Pilot selection policy v1: eligibility before the common M12 score."""
from decimal import Decimal, ROUND_HALF_UP
from .business_fit import area_bounds, settings_for
from .geography import district_key, districts_for_city

POLICY_VERSION = "pilot-selection-v4"
WEIGHTS = {"B": 35, "A": 25, "T": 30, "W": 10}
DEFAULT_TOLERANCE = 10


def number_text(value):
    return format(Decimal(str(value)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP).normalize(), "f").replace(".", ",")


def tolerance(req, key):
    config = req.business_answers.get("selection", {})
    if config.get(key + "_mode") != "flex":
        return Decimal(0)
    value=config.get(key + "_tolerance")
    return Decimal(str(DEFAULT_TOLERANCE if value is None else value)) / 100


def deviation(value, bound, allowed, lower=False):
    if (value >= bound if lower else value <= bound):
        return "pass", Decimal(1), Decimal(0)
    gap = bound-value if lower else value-bound
    ratio = gap/bound if bound > 0 else None
    if ratio is None or allowed == 0 or ratio > allowed:
        return "excluded", Decimal(0), ratio
    return "close", max(Decimal(0), 1-ratio/allowed), ratio


def adjust_area(req, p, requirements, rows):
    gate = next((row for row in rows if row["code"] == "business_area"), None)
    if gate and gate["status"] == "clarify":
        for row in rows:
            if row["code"] == "area_sqm" and row["priority"] == "required":
                row.update(status="clarify",label="Требует уточнения",reason=gate["reason"])
    if not gate or gate["status"] != "blocker":
        return
    low, high, _ = area_bounds(requirements, settings_for(req))
    if p.area is None or low is None or high is None or low > high:
        return
    state, coefficient, ratio = deviation(p.area, low, tolerance(req,"area_low"),True) if p.area < low else deviation(p.area,high,tolerance(req,"area_high"))
    if state == "close":
        for row in rows:
            if row["code"] in {"area_sqm","business_area"} and row["priority"] == "required" and row["status"] == "blocker":
                row.update(status="pass", label="Близкий вариант", near=True,
                    reason=f"Площадь {number_text(p.area)} м² отклоняется от целевого диапазона {number_text(low)}–{number_text(high)} м² на {number_text(ratio*100)}%. Допуск явно разрешён профилем.")


def rate(req,p,requirements,rows,costs,outcome,context=None,observations=()):
    low, high, _ = area_bounds(requirements, settings_for(req))
    states, reasons, factors = [], [], {}
    from .location import geography_result
    geo_status, geo_reason, _ = geography_result(req, p)
    if geo_status != 'pass':
        states.append('excluded' if geo_status == 'blocker' else 'clarify'); reasons.append(geo_reason)
    if p.pricing.get("short_term") and p.commercial_status != "confirmed":
        states.append("excluded")
        reasons.append("Краткосрочное предложение не подходит для долгосрочной аренды.")
    if costs["rent_conflict"] or p.commercial_status == "conflict":
        states.append("clarify")
        reasons.append(p.pricing.get("reason") or "Конфликт сумм: уточните регулярные платежи.")
    elif req.budget is None:
        states.append("clarify"); reasons.append("Укажите месячный бюджет.")
    else:
        state, value, ratio = deviation(Decimal(costs["monthly_total"]),req.budget,tolerance(req,"budget"))
        if not costs["complete"] and state != "excluded":
            state, value = "clarify", None
        if state != "excluded" and not outcome["monthly"]["confirmed"]:
            state, value = "clarify", None
            reasons.append(outcome["monthly"]["evidence"])
        states.append(state); factors["B"] = value
        if state in {"close","excluded"}:
            gap=Decimal(costs["monthly_total"])-req.budget
            from .outcomes import money_text
            reasons.append(f"Превышение бюджета на {money_text(gap)} / {number_text(ratio*100)}%" if ratio is not None else f"Расходы {money_text(gap)} при нулевом бюджете")
        if not costs["complete"]:
            reasons.extend(costs.get("missing_questions",costs["missing"]))
    area_gate=next((r for r in rows if r["code"] == "business_area"),None)
    if not area_gate or area_gate["status"] == "clarify" or low is None or high is None or p.area is None or low > high:
        states.append("clarify"); reasons.append(area_gate["reason"] if area_gate else "Уточните площадь и границы профиля.")
    else:
        checks=[deviation(p.area,low,tolerance(req,"area_low"),True),deviation(p.area,high,tolerance(req,"area_high"))]
        states.extend(item[0] for item in checks); factors["A"]=min(item[1] for item in checks)
        for state, _, ratio in checks:
            if state in {"close","excluded"}:
                reasons.append(f"Площадь {number_text(p.area)} м² вне целевого диапазона {number_text(low)}–{number_text(high)} м²: отклонение {number_text(ratio*100)}%" if ratio is not None else "Нарушена жёсткая граница площади.")
    technical=[r for r in rows if r["priority"]=="required" and r["code"] not in {"area_sqm","business_area"}]
    if any(r["status"]=="blocker" for r in rows if r["priority"]=="required"):
        states.append("excluded")
    if any(r["code"] == "business_availability" for r in rows):
        states.append("excluded"); reasons.append("Объявления недоступны: возможность аренды не установлена.")
    if any(r["status"]=="clarify" for r in technical):
        states.append("clarify")
    def fraction(items, default=1):
        groups={}
        for row in items:
            groups.setdefault(row["characteristic_id"],set()).add((row["requirement"],row["status"]))
        return sum(Decimal(all(status=="pass" for _,status in values)) for values in groups.values())/len(groups) if groups else Decimal(default)
    factors["T"]=fraction(technical)
    from .preferences import preference_rows, weight
    wishes = [r for r in rows if r["priority"]=="desired" and not r.get("compatibility")]
    preferences = preference_rows(req,p,observations)
    components={}
    for item in preferences:
        components[item["code"]]=[Decimal(item["value"]),[item["title"]]]
    for r in wishes:
        part=components.setdefault(r["code"],[Decimal(1),[]])
        part[0]=min(part[0],Decimal(int(r["status"]=="pass")))
        part[1].append(r["requirement"]+" — "+r["label"])
    total=0
    points=Decimal(0)
    explanations=[]
    for code,(fit,labels) in components.items():
        importance=weight(req,code)
        total+=importance
        points+=fit*importance
        explanations.append(", ".join(dict.fromkeys(labels))+f" · вес ×{importance}, выполнено на {number_text(fit*100)}%")
    factors["W"]=points/total if total else Decimal(1)
    if (req.budget and factors.get("B") is not None
            and not req.business_answers.get("preferences",{}).get("ignore_reserve")):
        reserve = (req.budget-Decimal(costs["monthly_total"]))/req.budget
        bonus = min(Decimal(1),max(Decimal(0),reserve*20))
        factors["B"] = (30*factors["B"] + 5*bonus)/35
        explanations.append(f"Запас по бюджету даёт {number_text(5*bonus)} из 5 баллов")
    group="excluded" if "excluded" in states else "clarify" if "clarify" in states else "close" if "close" in states else "recommended"
    score=int(sum(WEIGHTS[k]*v for k,v in factors.items()).quantize(Decimal(1),rounding=ROUND_HALF_UP)) if group in {"recommended","close"} and len(factors)==4 else None
    completeness=fraction([r for r in rows if r["priority"]=="required"])
    distance=sum((1-factors[k] for k in ("B","A") if factors.get(k) is not None),Decimal(0))
    return {"policy":POLICY_VERSION,"explanations":explanations,"group":group,"score":score,"weights":WEIGHTS,"deviation":str(distance),
            "factors":{k:format(v.quantize(Decimal('.001')),'f') for k,v in factors.items() if v is not None},"completeness":str(completeness),"reasons":reasons}


def apply_outcome(outcome,rating):
    labels={"recommended":"Подходящее помещение","close":"Близкий вариант","clarify":"Требует уточнения","excluded":"Исключён из обычной подборки"}
    technical_blocker=outcome["group"] == "blocker"
    outcome.update(group=rating["group"],label=labels[rating["group"]])
    if rating["reasons"]:
        extra=[{"kind":"question","title":reason,"detail":""} for reason in rating["reasons"][:2]]
        outcome["primary"]=outcome["primary"]+extra if technical_blocker else extra+outcome["primary"]
    return outcome
