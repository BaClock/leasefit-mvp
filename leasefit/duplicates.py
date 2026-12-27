"""Reversible, agency-local groups. All evidence remains at the original IDs."""
from collections import defaultdict
from decimal import Decimal
import re
from django.db import transaction
from django.db.models import Min, F
from django.db.models.functions import Coalesce
from django.utils import timezone
from .location_address import address_key, key_string
from .listing_keywords import normalized_description
from .models import Premises, DuplicatePair, Agency


def unique_selection(req):
    chosen = req.premises.order_by().values(root=Coalesce("merged_into_id","pk")).annotate(id_min=Min("pk"))
    return req.premises.filter(pk__in=chosen.values("id_min")).order_by("pk")


def features(p):
    media = getattr(p,"listing",None)
    text = normalized_description(media.description if media else "")
    words = re.findall(r"[а-яa-z0-9]+", text)
    phrases = set(zip(words,words[1:],words[2:]))
    traits = {name for name in ("витрин","вытяж","парков","пандус","разгруз","отдельн","ворот","вентиляц","мокр","ремонт","сануз","антресол") if name in text}
    traits.update(re.findall(r"\d+(?:[.,]\d+)?\s*квт",text))
    traits.update("код "+value for value in re.findall(r"\b(?:код|номер|id) объекта\s*[:№#-]?\s*(\d{4,})\b",text))
    return phrases,traits


def compare_pair(a,b,fa,fb):
    matches=["Совпадает полный адрес дома"]
    differences=[]
    def known(v):
        return v is not None and str(v).strip().casefold() not in ("", "unknown", "не указан", "неизвестно", "—", "-")

    missing=[]
    floors = known(a.floor) and known(b.floor)
    if floors:
        if str(a.floor).strip() != str(b.floor).strip():
            return
        matches.append("Один этаж")
    if a.number and b.number and a.number.casefold()!=b.number.casefold():
        return
    if a.area_scope=="division_unknown" or b.area_scope=="division_unknown":
        return
    if abs(a.area-b.area)>max(Decimal("0.5"),min(a.area,b.area)*Decimal("0.015")):
        return
    matches.append("Близкая площадь сдаваемого блока")
    similarity=len(fa[0] & fb[0])/max(1,min(len(fa[0]),len(fb[0])))
    shared=sorted(fa[1] & fb[1])
    codes=[v for v in shared if v.startswith("код ")]
    if codes:
        matches.append("Совпадает код объекта в описании "+", ".join(c[4:] for c in codes))
        shared=[v for v in shared if v not in codes]
    if len(fa[0]&fb[0])>=5 and similarity>=0.32:
        matches.append(f"Общие фрагменты описания · {round(similarity*100)}% короткого текста")
    elif not (a.number and b.number or len(shared)>=3 and floors or codes and floors):
        return
    if shared:
        names = dict(zip(("витрин","вытяж","парков","пандус","разгруз","отдельн","ворот","вентиляц","мокр","ремонт","сануз","антресол"),
                         ("витрины","вытяжка","парковка","пандус","разгрузка","отдельный доступ","ворота","вентиляция","мокрая точка","ремонт","санузел","антресоль")))
        matches.append("Общие упоминания · " + ", ".join(names.get(x,x) for x in shared))
    from .rental_payments import monthly_rent
    prices=[monthly_rent(p) for p in (a,b)]
    for label,values in (("Аренда",prices),("Назначение",[a.premises_type,b.premises_type]),
                         ("Площадь",[a.area,b.area]),("Этаж",[a.floor,b.floor]),
                         ("Условия деления",[a.area_scope,b.area_scope])):
        if not all(map(known, values)):
            missing.append(label)
        elif values[0]!=values[1] and label!="Этаж":
            differences.append(label)
    score,coverage=40,40
    weights={"адрес":25,"площадь":15}
    if floors:
        score+=7
        coverage+=7
        weights["этаж"]=7
    if a.number and b.number:
        score+=3
        coverage+=3
        weights["номер"]=3
    if fa[0] and fb[0]:
        coverage+=15
        weights["описание"]=round(15*similarity)
        score+=weights["описание"]
    if all(map(known,prices)):
        coverage+=5
        weights["стоимость"]=round(5*min(prices)/max(prices)) if max(prices) else 5
        score+=weights["стоимость"]
    if fa[1] and fb[1]:
        coverage+=10
        weights["особенности"]=round(10*len(shared)/min(len(fa[1]),len(fb[1])))
        score+=weights["особенности"]
    contradiction=False
    if all(v is not None for v in (a.latitude,a.longitude,b.latitude,b.longitude)):
        distance=round(((float(a.latitude-b.latitude)*111320)**2+(float(a.longitude-b.longitude)*63850)**2)**.5)
        if distance>200:
            differences.append(f"Координаты расходятся на {distance} м")
            contradiction=True
        else:
            matches.append(f"Между точками {distance} м")
    for field,name in (("commercial_layout","Планировка"),("entrance_type","Тип входа")):
        values=[getattr(getattr(p,"listing",None),"details",{}).get(field) for p in (a,b)]
        if not all(map(known,values)):
            missing.append(name)
        else:
            (matches if values[0]==values[1] else differences).append(name)
    return scored(dict(matches=matches,missing=missing,differences=differences,similarity=round(similarity,3),
                       weights=weights,base=score,known=coverage,contradiction=contradiction))


def scored(info,photos=None):
    info=dict(info)
    score,coverage=info["base"],info["known"]
    if photos and photos.get("available"):
        info["photos"]=photos
        coverage+=20
        score+=round(20*photos["matched"]/max(photos["available"],2))
    info["score"],info["coverage"]=score,coverage
    info["level"]=("Существенное противоречие" if info["contradiction"] else
        "Недостаточно данных" if coverage<60 else
        "Высокое сходство" if score>=62 and score/coverage>=.75 and info["similarity"]>=.55 else
        "Среднее сходство" if score>=52 else "Низкое сходство")
    return info


def scan(agency, *, additions_only=False):
    from .rental_payments import monthly_rent
    partial=defaultdict(list)
    blocks=defaultdict(list)
    candidates=Premises.objects.filter(agency=agency,area__gt=0).select_related("listing").only(
        "pk","city","label","floor","number","area","area_scope","premises_type","rent","rate","latitude","longitude","listing__description","listing__details","is_demo","pricing").order_by("pk")
    for p in candidates.iterator(chunk_size=500):
        key=key_string(address_key(p.city,p.label))
        if key:
            blocks[key,p.is_demo].append(p)
        media=getattr(p,"listing",None)
        if media and p.city and p.floor and (price:=monthly_rent(p)):
            words=tuple(re.findall(r"[а-яa-z0-9]+",normalized_description(media.description)))
            if len(words)>=10:
                partial[p.city.casefold(),p.is_demo,p.area,p.floor,price,words].append((key,p))
    found={}
    comparisons=0
    for group in blocks.values():
        if len(group)<2:
            continue
        ordered=sorted(group,key=lambda p:p.area)
        feats={p.pk:features(p) for p in ordered}
        for i,a in enumerate(ordered):
            for j in range(i+1,len(ordered)):
                b=ordered[j]
                if b.area-a.area>max(Decimal("0.5"),a.area*Decimal("0.015")):
                    break
                comparisons+=1
                info=compare_pair(a,b,feats[a.pk],feats[b.pk])
                if info:
                    found[min(a.pk,b.pk),max(a.pk,b.pk)]=info
    for group in partial.values():
        # A repeated agency template with multiple possible anchors is not
        # enough evidence. Require one and only one known building.
        if len(group)!=2 or sum(bool(key) for key,_ in group)!=1:
            continue
        (_,a),(_,b)=group
        comparisons+=1
        info=compare_pair(a,b,features(a),features(b))
        if info and "Этаж" not in info["missing"]:
            info["missing"].append("Адрес")
            info["matches"].remove("Совпадает полный адрес дома")
            weight=info["weights"].pop("адрес")
            info["base"]-=weight
            info["known"]-=weight
            found[a.pk,b.pk]=scored(info)
    with transaction.atomic():
        Agency.objects.select_for_update().get(pk=agency.pk)
        old={(r.first_id,r.second_id):r for r in DuplicatePair.objects.filter(first__agency=agency,second__agency=agency)}
        new=[]
        for (one,two),info in found.items():
            prior=old.get((one,two))
            if prior and additions_only:
                continue
            if prior and prior.evidence.get("photos"):
                info=scored(info,prior.evidence["photos"])
            if not prior:
                new.append(DuplicatePair(first_id=one, second_id=two, evidence=info))
            elif prior.status=="stale" or prior.evidence!=info and prior.status in ("pending","later"):
                if prior.status=="stale":
                    prior.status="pending"
                prior.evidence=info
                prior.revision+=1
                prior.save(update_fields=["evidence","revision","status"])
        DuplicatePair.objects.bulk_create(new,ignore_conflicts=True)
        if not additions_only:
            DuplicatePair.objects.filter(pk__in=[r.pk for k,r in old.items() if k not in found and r.status=="pending"]).update(status="stale",revision=F("revision")+1)
    return dict(blocks=len(blocks),compared=comparisons,found=len(found),added=len(new))


@transaction.atomic
def decide_pair(member,pk,action,revision):
    from django.core.exceptions import PermissionDenied
    from django.shortcuts import get_object_or_404
    from .services import audit
    if not member.active or member.role!="manager":
        raise PermissionDenied
    Agency.objects.select_for_update().get(pk=member.agency_id)
    pair=get_object_or_404(DuplicatePair.objects.select_for_update(),pk=pk, first__agency=member.agency,second__agency=member.agency)
    if str(pair.revision)!=str(revision):
        return "Решение уже изменено. Обновите список."
    if action not in ("merge","different","later","undo"):
        return "Неизвестное действие."
    if (action=="undo") != (pair.status=="merge"):
        return "Сначала проверьте текущее решение."
    a,b=Premises.objects.select_for_update().filter(pk__in=[pair.first_id,pair.second_id]).order_by("pk")
    if action=="merge":
        if a.merged_into_id or b.merged_into_id or b.aliases.exists() or a.is_demo!=b.is_demo:
            return "Проверьте уже объединённые карточки перед новым объединением."
        if (not a.area or not b.area or not address_key(a.city,a.label)
                or address_key(a.city,a.label)!=address_key(b.city,b.label)
                or not compare_pair(a,b,features(a),features(b))):
            return "Характеристики изменились. Обновите поиск дублей."
        b.merged_into=a
    elif action=="undo":
        if b.merged_into_id!=a.pk:
            return "Связь уже изменилась."
        b.merged_into=None
    if action in ("merge","undo"):
        b.save(update_fields=["merged_into"])
        ids=[a.pk,*a.aliases.filter(agency=member.agency).values_list("pk",flat=True)]
        Premises.objects.filter(pk__in=ids).update(group_members=ids if len(ids)>1 else [],version=F("version")+1,updated_at=timezone.now())
        if action=="undo":
            Premises.objects.filter(pk=b.pk).update(group_members=[],version=F("version")+1,updated_at=timezone.now())
    pair.history.append({"user":member.user_id,"at":timezone.now().isoformat(),"action":action,"evidence":pair.evidence})
    pair.revision+=1
    pair.status="pending" if action=="undo" else action
    pair.save()
    audit(member.user,"duplicate."+action,pair.pk)
    return ""
