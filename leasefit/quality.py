"""Derived audit only. No detector may overwrite an advertised value."""
from collections import defaultdict, Counter
from datetime import timedelta
from decimal import Decimal
from statistics import median, quantiles
from django.db import transaction
from django.utils import timezone
from .models import Premises
from .rental_payments import monthly_rent

STATES = {
    "ok":"Корректно", "missing":"Отсутствуют данные", "suspect":"Возможная ошибка",
    "conflict":"Конфликт источников", "review":"Требуется проверка",
    "auto":"Исправлено автоматически", "manual":"Исправлено пользователем",
}


def unit_price(p):
    rent=monthly_rent(p)
    return rent/p.area if rent and p.area and p.area>0 and p.area_scope!="division_unknown" else None


def cohort(p):
    if not p.area or not p.city or not p.district or p.premises_type=="unknown":
        return None
    if not p.location_confirmed and not p.location_result.get("district",{}).get("trusted"):
        return None
    if not p.commercial_date or (timezone.localdate()-p.commercial_date).days not in range(181):
        return None
    size=next((v for v in (30,60,100,200,400,800,1600) if p.area<=v),3200)
    return (p.agency_id,p.city.casefold(),p.district.casefold(),p.premises_type,size,
            bool(p.pricing.get("short_term")),p.area_scope=="whole")


def market(objects):
    groups=defaultdict(list)
    for p in objects:
        key=cohort(p)
        value=unit_price(p)
        if key and value and not p.is_demo and not p.merged_into_id and not p.listing_conflicts:
            groups[key].append(value)
    stats={}
    for key,prices in groups.items():
        if len(prices)<12:
            continue
        q1,mid,q3=quantiles(prices,n=4,method="inclusive")
        spread=max(q3-q1,mid/5)
        stats[key]=dict(count=len(prices),median=str(mid.quantize(Decimal(".01"))),
                        low=str(max(mid/4,q1-3*spread)),high=str(min(mid*4,q3+3*spread)))
    return stats


def inspect(p,stats=None,observations=(),previous=None):
    findings=[]
    manual=p.commercial_status=="confirmed"
    def issue(code,detail,critical=False,state="suspect"):
        findings.append(dict(code=code,detail=detail,critical=critical,state=state))
    rent=monthly_rent(p)
    if rent is None or p.area is None or p.area_scope=="division_unknown":
        issue("missing","Нужны цена и площадь конкретного блока",True,"missing")
    if p.pricing.get("reason") and not manual:
        issue("terms",p.pricing["reason"],True,"conflict" if p.pricing["state"]=="conflict" else "review")
    if p.area and p.rate is not None and p.rent is not None:
        if p.area!=1 and p.rent==p.rate:
            issue("basis","Аренда равна ставке за метр",True)
        if abs(p.rent-p.rate*p.area)>Decimal(".01"):
            issue("product","Аренда отличается от произведения ставки и площади",True)
    if rent and rent in (p.utilities,p.operating,p.service_bundle):
        issue("repeated","Аренда совпадает с платежом за услуги. Проверьте двойное начисление.",not manual)
    if p.area and any(x["kind"]=="building" and Decimal(x["area"])<p.area
                      for x in p.pricing.get("areas",{}).get("parts",[])):
        issue("oversize","Площадь блока больше здания",not manual)
    for conflict in p.listing_conflicts:
        key=conflict.get("key")
        # A rate awaiting its period is already covered by "terms". It isn't
        # evidence that two publishers reported different amounts.
        if key == "rent" and conflict.get("label") and conflict["label"] == p.pricing.get("reason"):
            continue
        if key in {"floor","area","area_sqm","rent","rate","utilities","operating","premises_type"} and not manual:
            issue("source_"+key,conflict.get("label",key)+" — расходятся сведения",key in {"area","area_sqm","rent","rate"},"conflict")
    if p.location_result.get("status")=="conflict" and not p.location_confirmed:
        issue("geo","Проверьте город, адрес, район и координаты",True,"conflict")
    for obs in observations:
        if obs.superseded or obs.value is None:
            continue
        code=obs.characteristic.code
        if code in ("ceiling_height_m","area_sqm","power_kw") and (obs.value<0 or (code!="power_kw" and obs.value==0)
            or code=="ceiling_height_m" and obs.value>100):
            issue("impossible_"+code,"Проверьте значение и единицу — "+obs.name,True)
    reference=(stats or {}).get(cohort(p)) if stats is not None else p.quality.get("reference")
    value=unit_price(p)
    if value and reference and not manual:
        if not Decimal(reference["low"])<=value<=Decimal(reference["high"]):
            ratio=value/Decimal(reference["median"])
            annual=Decimal(11)<=max(ratio,1/ratio)<=Decimal(13)
            issue("period" if annual else "market",
                  ("Проверьте годовую и месячную ставку" if annual else "Ставка резко отличается от сопоставимых предложений")
                  +f' · медиана {reference["median"]} ₽/м² по {reference["count"]} объектам',True)
    elif value and (value<100 or value>20000) and not manual:
        issue("extreme","Проверьте ставку за метр. Аналогов недостаточно для вывода.",False)
    if previous and rent and not manual and max(previous,rent)>min(previous,rent)*3:
        issue("jump","После обновления цена изменилась более чем втрое",True)
    elif not manual and not previous:
        findings.extend(x for x in p.quality.get("issues",[]) if x["code"]=="jump")
    if p.vat_mode=="unknown":
        issue("tax","Уточните применимые условия НДС",False,"missing")
    from .charge_terms import required
    if any(required(t) and t["kind"] not in ("exact","included","credit")
           for t in (p.pricing or {}).get("charges",[])):
        issue("extras","Нужно проверить условия дополнительных платежей",False,"review")
    listing = getattr(p,"listing",None)
    if not listing or not listing.photos:
        issue("photos","В карточке нет фотографий",False,"info")
    if not listing or not listing.description:
        issue("description","Описание недоступно",False,"info")
    for item in findings:
        item["severity"]="Критическое" if item["critical"] else "Информационное" if item["state"]=="info" else "Значимое"
    state=next((s for s in ("conflict","review","suspect","missing") if any(r["state"]==s for r in findings)),None)
    if not state:
        state="manual" if manual else "auto" if p.pricing.get("rate") and any(
            x.get("source")=="description" for x in p.pricing.get("evidence",[])) else "ok"
    return dict(state=state,label=STATES[state],issues=findings,reference=reference)


def critical(p, rows=None):
    required = {r["code"].removeprefix("business_") for r in rows or [] if r["priority"]=="required"}
    def relevant(issue):
        code=issue["code"]
        if code.startswith("impossible_") and rows is not None:
            return code[11:] in required or code=="impossible_area_sqm"
        if getattr(p,"block_choice",None) and code=="missing":
            return False
        if p.commercial_status=="confirmed" and not code.startswith("impossible_"):
            return False
        return issue["critical"] or code.startswith("source_") and code[7:] in required
    return [r["detail"] for r in p.quality.get("issues",[]) if relevant(r)]


def refresh(p,previous=None):
    observations=p.observations.filter(superseded=False).select_related("characteristic")
    data=inspect(p,observations=observations,previous=previous)
    if data!=p.quality:
        Premises.objects.filter(pk=p.pk,version=p.version).update(quality=data)
        p.quality=data


def audit_catalog(apply=False):
    from django.db.models import Prefetch,F
    from .models import Observation
    from django.db.models import Q
    stats=market(Premises.objects.filter(Q(publications__active=True)|Q(publications__isnull=True)).distinct().iterator(300))
    summary=Counter()
    observations=Observation.objects.filter(superseded=False).select_related("characteristic")
    qs=Premises.objects.prefetch_related(Prefetch("observations",queryset=observations,to_attr="audit_observations"))
    for p in qs.order_by("pk").iterator(200):
        new=inspect(p,stats,p.audit_observations)
        summary[new["state"]]+=1
        if p.quality==new:
            continue
        summary["changed"]+=1
        if apply:
            before=critical(p)
            p.quality=new
            updates={"quality":new}
            if before!=critical(p):
                updates["version"]=F("version")+1
            if not Premises.objects.filter(pk=p.pk,version=p.version).update(**updates):
                summary["stale"]+=1
    return dict(summary,cohorts=len(stats))
