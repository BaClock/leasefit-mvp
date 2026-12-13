"""Reversible, agency-local groups. All evidence remains at the original IDs."""
from collections import defaultdict
from decimal import Decimal
import re
from django.db import transaction
from django.db.models import Min, F
from django.db.models.functions import Coalesce
from django.utils import timezone
from .location_address import address_key, key_string
from .models import Premises, DuplicatePair, Agency


def unique_selection(req):
    chosen = req.premises.order_by().values(root=Coalesce("merged_into_id","pk")).annotate(id_min=Min("pk"))
    return req.premises.filter(pk__in=chosen.values("id_min")).order_by("pk")


def features(p):
    media = getattr(p,"listing",None)
    text = (media.description if media else "").casefold().replace("ё","е")
    words = re.findall(r"[а-яa-z0-9]+", text)
    phrases = set(zip(words,words[1:],words[2:]))
    traits = {name for name in ("витрин","вытяж","парков","пандус","разгруз","отдельн","ворот","вентиляц","мокр","ремонт","сануз","антресол") if name in text}
    traits.update(re.findall(r"\d+(?:[.,]\d+)?\s*квт",text))
    return phrases,traits


def compare_pair(a,b,fa,fb):
    matches=["Совпадает полный адрес дома"]
    differences=[]
    if a.floor and b.floor:
        if a.floor != b.floor:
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
    if len(fa[0]&fb[0])>=5 and similarity>=0.32:
        matches.append(f"Общие фрагменты описания · {round(similarity*100)}% короткого текста")
    elif not (a.number and b.number or len(shared)>=3 and a.floor and b.floor):
        return
    if shared:
        names = dict(zip(("витрин","вытяж","парков","пандус","разгруз","отдельн","ворот","вентиляц","мокр","ремонт","сануз","антресол"),
                         ("витрины","вытяжка","парковка","пандус","разгрузка","отдельный доступ","ворота","вентиляция","мокрая точка","ремонт","санузел","антресоль")))
        matches.append("Общие упоминания · " + ", ".join(names.get(x,x) for x in shared))
    for key,label in (("rent","Аренда"),("premises_type","Назначение"),("area","Площадь"),("floor","Этаж"),("area_scope","Условия деления")):
        if getattr(a,key)!=getattr(b,key):
            differences.append(label)
    return dict(matches=matches, differences=differences, similarity=round(similarity,3))


def scan(agency):
    blocks=defaultdict(list)
    candidates=Premises.objects.filter(agency=agency,area__gt=0).select_related("listing").only(
        "pk","city","label","floor","number","area","area_scope","premises_type","rent","listing__description","is_demo").order_by("pk")
    for p in candidates.iterator(chunk_size=500):
        key=key_string(address_key(p.city,p.label))
        if key:
            blocks[key,p.is_demo].append(p)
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
    with transaction.atomic():
        Agency.objects.select_for_update().get(pk=agency.pk)
        old={(r.first_id,r.second_id):r for r in DuplicatePair.objects.filter(first__agency=agency,second__agency=agency)}
        new=[]
        for (one,two),info in found.items():
            prior=old.get((one,two))
            if not prior:
                new.append(DuplicatePair(first_id=one, second_id=two, evidence=info))
            elif prior.evidence!=info and prior.status in ("pending","later"):
                prior.evidence=info
                prior.revision+=1
                prior.save(update_fields=["evidence","revision"])
        DuplicatePair.objects.bulk_create(new,ignore_conflicts=True)
        DuplicatePair.objects.filter(pk__in=[r.pk for k,r in old.items() if k not in found and r.status=="pending"]).delete()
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
        Premises.objects.filter(pk__in=[a.pk,b.pk]).update(version=F("version")+1,updated_at=timezone.now())
    pair.history.append({"user":member.user_id,"at":timezone.now().isoformat(),"action":action,"evidence":pair.evidence})
    pair.revision+=1
    pair.status="pending" if action=="undo" else action
    pair.save()
    audit(member.user,"duplicate."+action,pair.pk)
    return ""
