"""Pilot selection policy v1: eligibility before the common M12 score."""
from decimal import Decimal, ROUND_HALF_UP
from .business_fit import area_bounds, settings_for
from .geography import district_key, districts_for_city

POLICY_VERSION = "pilot-selection-v5"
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
    budget_excluded = False
    from .location import geography_result
    geo_status, geo_reason, _ = geography_result(req, p)
    if geo_status != 'pass':
        states.append('excluded' if geo_status == 'blocker' else 'clarify'); reasons.append(geo_reason)
    subject = p.pricing.get("subject")
    if subject:
        states.append("excluded" if subject["certainty"]=="explicit" else "clarify")
        reasons.insert(0, subject["reason"] + " В объявлении «" + subject["quote"] + "».")
    if p.pricing.get("short_term") and p.commercial_status != "confirmed":
        states.append("excluded")
        reasons.append("Краткосрочное предложение не подходит для долгосрочной аренды.")
    if costs["base"] is None or (p.pricing.get("unit_uncertain") and p.commercial_status!="confirmed") or costs["rent_conflict"] or p.commercial_status == "conflict":
        reasons.extend(costs["missing_questions"])
        states.append("clarify")
        price_reason = p.pricing.get("reason") or "Стоимость аренды требует уточнения"
        if not any(reason.rstrip(".") == price_reason.rstrip(".") for reason in reasons):
            reasons.append(price_reason.rstrip(".") + ".")
        if req.budget is not None and p.commercial_status!="confirmed":
            possible = {Decimal(value) for value in p.pricing.get("alternative_totals",[])}
            for value in sorted(possible):
                if value>req.budget:
                    reasons.append(f"При расчёте по ставке из описания возможное превышение "
                                   f"месячного бюджета на {number_text(value-req.budget)} ₽ до доплат.")
        # Even without rent, uncontested mandatory charges can exceed the limit.
        lower = costs.get("minimum_monthly")
        if (lower is not None and req.budget is not None and p.commercial_status != "conflict"
                and costs["base"] is None and not any(
                    x["state"] == "conflict" and x["amount"] is not None for x in costs["expenses"])):
            gap = Decimal(lower) - req.budget
            if Decimal(lower) > req.budget * (1 + tolerance(req, "budget")):
                from .outcomes import money_text
                states.append("excluded")
                budget_excluded = True
                reasons.insert(0, f"Даже без аренды обязательные расходы выше бюджета на {money_text(gap)}.")
    elif req.budget is None:
        states.append("clarify"); reasons.append("Укажите месячный бюджет.")
    else:
        lower = Decimal(costs["minimum_monthly"] or costs["monthly_total"])
        allowed = tolerance(req,"budget")
        state, value, ratio = deviation(lower,req.budget,allowed)
        if costs.get("extra_required") and lower == req.budget*(1+allowed):
            state, value = "excluded", Decimal(0)
            reasons.append("Лимит исчерпан, отдельно оплачивается обязательный расход.")
        if costs.get("rent_schedule"):
            reasons.append(costs["rent_schedule"])
        if state != "excluded" and costs.get("schedule_question"):
            state, value = "clarify", None
        if state != "excluded" and any(x["state"]=="conflict" for x in costs["expenses"]):
            state, value = "clarify", None
        for rule in costs.get("tax_terms",{}).values():
            if rule.get("potential_extra") and lower<=req.budget:
                over=lower+Decimal(rule["potential_extra"])-req.budget
                if over>0:
                    from .outcomes import money_text
                    reasons.append(f"При начислении НДС сверх ставки возможно превышение бюджета на {money_text(over)}.")
        if not costs["complete"] and state == "pass":
            state = "provisional"
        if costs.get("budget_risk"):
            reasons.append("Высокий риск превышения бюджета с учётом дополнительных расходов.")
        if state != "excluded" and not outcome["monthly"]["confirmed"]:
            state, value = "clarify", None
            reasons.append(outcome["monthly"]["evidence"])
        budget_excluded = state=="excluded"
        states.append(state); factors["B"] = value
        if state in {"close","excluded"} and lower>req.budget:
            gap=lower-req.budget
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
    # A stricter desired threshold can coexist with the mandatory threshold.
    def signature(r):
        return r.characteristic_id,r.operator,r.minimum,r.maximum,r.expected,r.expected_text,str(r.structured_value)
    mandatory_conditions={signature(r) for r in requirements if r.priority=="required"}
    duplicate_ids={r.pk for r in requirements if r.priority=="desired" and signature(r) in mandatory_conditions}
    wishes = [r for r in rows if r["priority"]=="desired" and not r.get("compatibility") and r["requirement_id"] not in duplicate_ids]
    # A generated process gate already evaluates the template's default wish.
    process_codes={r["code"].removeprefix("business_") for r in technical if r.get("compatibility")}
    automatic={r.pk for r in requirements if r.origin!="client" and r.characteristic.code in process_codes}
    wishes=[r for r in wishes if r["requirement_id"] not in automatic]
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
        explanations.append(", ".join(dict.fromkeys(labels))+f" · соответствие {number_text(fit*100)}%")
    factors["W"]=points/total if total else Decimal(1)
    if (req.budget and costs["complete"] and factors.get("B") is not None
            and not req.business_answers.get("preferences",{}).get("ignore_reserve")):
        reserve = (req.budget-Decimal(costs["monthly_total"]))/req.budget
        bonus = min(Decimal(1),max(Decimal(0),reserve*20))
        factors["B"] = (30*factors["B"] + 5*bonus)/35
        explanations.append("Есть запас по бюджету." if bonus == 1 else "Малый запас по бюджету снижает оценку.")
    relevant = {r["code"].removeprefix("business_"): r["status"]!="clarify" for r in rows
                if r["priority"]=="required" and r["code"] not in ("business_quality","business_area")}
    relevant["area_sqm"]=bool(area_gate and area_gate["status"]!="clarify")
    for item in preferences:
        relevant.setdefault(item["code"],"нет надёжных сведений" not in item["title"])
    for r in wishes:
        relevant.setdefault(r["code"],r["status"]!="clarify")
    for line in costs["expenses"]:
        if line["key"]=="other_monthly" and line["state"]=="unmentioned":
            continue
        relevant["cost_"+line["key"]]=line["state"] in ("known","included","absent")
    if factors.get("B") is not None and not costs["complete"]:
        # Reserve points require a full bill. Penalize uncertainty, not a fictional invoice.
        unknown=sum(not known for k,known in relevant.items() if k.startswith("cost_"))
        risk=Decimal(5 if costs["budget_risk"] else 0)
        factors["B"]=max(Decimal(0),(30*factors["B"]-min(5,unknown)-risk)/35)
        explanations.append("Полная сумма неизвестна. Баллы за запас не начислены.")
        if risk:
            explanations.append("Есть риск превышения лимита. Уточните тарифы и сезонные расходы.")
    group="excluded" if "excluded" in states else "clarify" if "clarify" in states else "close" if "close" in states else "provisional" if "provisional" in states else "recommended"
    score=int(sum(WEIGHTS[k]*v for k,v in factors.items()).quantize(Decimal(1),rounding=ROUND_HALF_UP)) if group in {"recommended","provisional","close"} and len(factors)==4 else None
    known_count=sum(relevant.values())
    completeness=Decimal(known_count)/len(relevant)
    distance=sum((1-factors[k] for k in ("B","A") if factors.get(k) is not None),Decimal(0))
    from .prospects import prospect
    queue = prospect(req,p,rows,costs,group,states,low,high,factors,geo_status,outcome["monthly"]["confirmed"])
    return {"prospect":queue,"policy":POLICY_VERSION,"budget_excluded":budget_excluded,"provisional":bool(score is not None and not costs["complete"]),"explanations":explanations,"group":group,"score":score,"weights":WEIGHTS,"deviation":str(distance),
            "factors":{k:format(v.quantize(Decimal('.001')),'f') for k,v in factors.items() if v is not None},"known_count":known_count,"parameter_count":len(relevant),"completeness":str(completeness),"reasons":list(dict.fromkeys(reasons))}


def apply_outcome(outcome,rating):
    labels={"recommended":"Подходит","provisional":"Предварительно подходит","close":"Близкий вариант","clarify":"Требует уточнения","excluded":"Не подходит"}
    technical_blocker=outcome["group"] == "blocker"
    outcome.update(group=rating["group"],label=labels[rating["group"]])
    if rating["reasons"]:
        primary=outcome["primary"]
        monthly=outcome["monthly"]
        # The monthly warning already has the amount, gap and percentage.
        extra=[{"kind":"question","title":reason,"detail":""} for reason in rating["reasons"]
               if not (monthly["state"]=="over" and reason.startswith("Превышение бюджета"))
               and not any(reason in (item["title"],item.get("detail")) for item in primary)]
        if extra:
            primary=[item for item in primary if item["title"]!=monthly["label"]]
        outcome["primary"]=(primary+extra if technical_blocker or monthly["state"]=="over" else extra+primary)[:3]
    return outcome
