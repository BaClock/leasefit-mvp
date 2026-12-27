"""Queue for verification. Never upgrades a decision or creates a score."""
import re
from decimal import Decimal

HARD = {"business_purpose","business_area","business_geography","business_quality",
        "business_migration","business_format","business_availability","area_sqm"}
ALIASES = {"visitor_access":"visitor_entry","loading_access":"unloading_methods"}
LEVELS = {"required":"Обязательное","desired":"Желательное","critical":"Критическое",
          "info":"Информационное","na":"Не применяется"}


def potential_conditions(publications):
    """Keep a future option separate from the current fact and its verdict."""
    result = {}
    for pub in publications:
        if not pub.active:
            continue
        if hasattr(pub,"fit_notes"):
            notes = pub.fit_notes
        else:
            notes = (pub.snapshot.get("description_analysis") or {}).get("notes")
        for note in notes or ():
            if not isinstance(note,dict) or note.get("scope","premises")!="premises":
                continue
            kind=note.get("kind")
            quote=str(note.get("quote","")).lower().replace("ё","е")
            if re.search(r"невозмож|нельзя|отсутств|нет возможности|без возможности|не допуска|не планиру|не будет|не предусмотр",quote):
                continue
            if kind=="potential_power_kw" or (kind=="excluded_power_kw" and note.get("exclusion")=="conditional"):
                if kind=="excluded_power_kw" and (
                        re.search(r"увелич\w*(?: еще)? на\s*\d",quote)
                        or not re.search(r"подключ|увелич|нараст|после|модернизац|будет|выдел",quote)):
                    continue
                value=str(note.get("value",""))
                if not re.fullmatch(r"[0-9]{1,7}(?:[.][0-9]+)?",value):
                    continue
                kw=format(Decimal(value).normalize(),"f").replace(".",",")
                result.setdefault("power_kw",set()).add(f"Возможная мощность по объявлению — {kw} кВт. Уточните условия подключения.")
            elif kind=="potential_water":
                result.setdefault("water_supply",set()).add("Упомянута возможность подключения воды. Проверьте фактическую подводку.")
            elif kind=="potential_exhaust":
                result.setdefault("separate_exhaust",set()).add("Упомянута возможность монтажа. Уточните наличие действующей отдельной вытяжки.")
    return result


def explain(req, rows, publications=()):
    potential = potential_conditions(publications)
    levels = req.business_answers.get("levels", {})
    for row in rows:
        key = row["code"].removeprefix("business_")
        level = levels.get(key,row["priority"])
        row["level"] = LEVELS.get(level,level)
        source = row.get("origin","")
        if row.get("compatibility"):
            source = "Настройки профиля" if row["code"] in HARD else "Условия бизнес-процесса"
        elif source == "client":
            source = "Пожелание клиента" if level=="desired" else "Задано клиентом"
        elif source.startswith("process:"):
            from .business import QUESTIONS
            source = "Ответ о процессе · " + QUESTIONS.get(source[8:],source[8:])
        elif source.startswith("norm:"):
            source = "Проверенная норма · " + source[5:]
        else:
            source = "Шаблон · " + source
        row["basis"] = source
        pending = potential.get(key)
        if pending and row["status"]!="pass":
            row["potential"] = sorted(pending)
            row["reason"] += " " + " ".join(row["potential"])
            if row["status"]=="clarify":
                row["question"] = row["reason"]
        reason = row["reason"].lower()
        row["evidence_state"] = (
            "conflict" if row["status"]=="clarify" and (row.get("conflict") or any(x in reason for x in ("неоднозначн","конфликт","противореч","расходятся","несколько значений"))) else
            "potential" if pending and row["status"]=="clarify" else
            "unknown" if row["status"]=="clarify" else row["status"])


def prospect(req,p,rows,costs,group,states,low,high,factors,geo,confirmed):
    if (p.pricing.get("subject") or group!="clarify" or geo!="pass" or not confirmed or req.budget is None
            or costs.get("schedule_question") or costs["base"] is None or costs["rent_conflict"] or p.commercial_status=="conflict"
            or (p.pricing.get("unit_uncertain") and p.commercial_status!="confirmed")
            or not low or not high or not p.area or "close" in states
            or Decimal(costs["minimum_monthly"] or costs["monthly_total"])>req.budget
            or any(x["state"]=="conflict" for x in costs["expenses"])):
        return None
    questions={}
    processes=set()
    checked=set()
    for r in rows:
        if r["priority"]!="required":continue
        if r["code"] in HARD:
            if r["status"]!="pass":return None
            checked.add(r["code"])
            continue
        k=r["code"].removeprefix("business_")
        k=ALIASES.get(k,k)
        processes.add(k)
        if r["status"]=="pass":continue
        if r["status"]!="clarify" or r.get("evidence_state")=="conflict":return None
        questions[k]=r
    if not {"business_area","business_purpose","business_geography"} <= checked:return None
    # A short checklist for simple briefs, at most half the process checks for complex ones.
    n=len(questions)
    if not n or n>max(2,(len(processes)+1)//2):return None
    target=req.business_answers.get("preferences",{}).get("target")
    distance=abs(p.area-Decimal(target)) if target else 0
    priority=sum(r.get("level")=="Критическое" for r in questions.values())
    return dict(count=n,critical=priority,passed=len(processes)-n,distance=str(distance),
                wishes=str(factors["W"]),questions=[dict(code=k,name=r["name"],reason=r["reason"],basis=r.get("basis",""))
                    for k,r in questions.items()])


def order(card):
    r=card["rating"]
    q=r.get("prospect")
    if not q:return (1,)
    return (0,q["critical"],q["count"],-q["passed"],card["category_rank"],
            float(q["distance"]),float(card["economics"]["minimum_monthly"] or card["economics"]["monthly_total"]),
            -float(q["wishes"]),-float(r["completeness"]),-card["p"].updated_at.timestamp() if getattr(card["p"],"updated_at",None) else 0)
