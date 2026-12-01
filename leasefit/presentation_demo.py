"""Create explicitly synthetic MVP presentation data without editing existing cards."""
import uuid

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from leasefit.models import Agency, Membership, ClientRequest, Premises, Characteristic, Requirement, Observation, RequestPremises
from leasefit.services import active_requirements, assess_premises, evaluate

NAMESPACE = uuid.UUID("dbf86942-a455-5ff1-870e-9fd8b801a362")
SOURCE = "Учебный сценарий показа LeaseFIT MVP · 01.12.2026"
DISCLAIMER = "Синтетические данные для демонстрации. Реального помещения, адреса и предложения аренды нет."

OBJECTS = [
    dict(key="office-a", name="Офис А · экономичный", kind="office", area=42, rent=45000, op=3000, util=3000, other=1000, power=8, entrance=False, parking=False, windows=False, deposit=150000),
    dict(key="office-b", name="Офис Б · отдельный вход", kind="office", area=54, rent=52000, op=3000, util=4000, other=1000, power=10, entrance=True, parking=True, windows=False),
    dict(key="retail-a", name="Магазин А · витринные окна", kind="retail", area=64, rent=90000, op=5000, util=6000, other=2000, power=20, entrance=True, parking=False, windows=True),
    dict(key="retail-b", name="Магазин Б · без витрин", kind="retail", area=86, rent=110000, op=6000, util=7000, other=2000, power=20, entrance=True, parking=False, windows=False),
    dict(key="grocery-a", name="Продуктовый А · парковка", kind="retail", area=113, rent=126000, op=5000, util=6000, other=2000, power=40, entrance=True, parking=True, windows=False),
    dict(key="grocery-b", name="Продуктовый Б · компактный", kind="retail", area=90, rent=112000, op=5000, util=5000, other=2000, power=35, entrance=True, parking=False, windows=False),
    dict(key="office-expensive", name="Офис · превышение бюджета", kind="office", area=54, rent=280000, op=8000, util=10000, other=2000, power=15, entrance=True, parking=True, windows=False),
    dict(key="warehouse", name="Склад целиком · 830 м²", kind="warehouse", area=830, rent=70000, op=4000, util=5000, other=1000, power=60, entrance=True, parking=True, windows=False),
    dict(key="retail-unknown", name="Магазин · мощность не указана", kind="retail", area=64, rent=80000, op=5000, util=5000, other=1000, power=None, entrance=True, parking=True, windows=True),
]

PROFILES = [
    dict(key="office", title="ДЕМО ПОКАЗ · Офис без приёма клиентов", format="office.internal", business="Офис без приёма клиентов", low=25, high=65, budget=70000, power=5, wish="separate_entrance", selected=["office-b", "office-a", "office-expensive"]),
    dict(key="retail", title="ДЕМО ПОКАЗ · Непродовольственный магазин", format="retail.nonfood", business="Магазин непродовольственных товаров", low=40, high=100, budget=135000, power=10, wish="display_windows", selected=["retail-a", "retail-b", "retail-unknown"]),
    dict(key="grocery", title="ДЕМО ПОКАЗ · Продуктовый магазин", format="retail.grocery", business="Продуктовый магазин без приготовления еды", low=70, high=130, budget=175000, power=25, wish="parking", selected=["grocery-a", "grocery-b", "warehouse"]),
]

def key(name):
    return uuid.uuid5(NAMESPACE, name)

def observation(p, code, actor, **values):
    c = Characteristic.objects.get(code=code, agency__isnull=True)
    return Observation.objects.create(
        premises=p, characteristic=c, name=c.label, unit=c.unit,
        source_type="manual", source=SOURCE, observed_on=timezone.localdate(),
        status="confirmed", confirmation=DISCLAIMER, author=actor,
        provenance={"kind": "synthetic_presentation", "dataset": str(NAMESPACE)}, **values,
    )

def requirement(req, code, priority="required", **values):
    c = Characteristic.objects.get(code=code, agency__isnull=True)
    return Requirement.objects.create(request=req, characteristic=c, name=c.label,
        unit=c.unit, origin="client", priority=priority, **values)

@transaction.atomic
def create_presentation(owner_id):
    actor = User.objects.get(pk=owner_id, is_active=True)
    member = Membership.objects.select_related("agency").get(user=actor, active=True)
    agency = member.agency
    Agency.objects.select_for_update().get(pk=agency.pk)
    objects = {}
    made_objects, made_profiles = 0, 0
    for spec in OBJECTS:
        p = Premises.objects.filter(creation_key=key("object:" + spec["key"])).first()
        if p:
            if p.agency_id != agency.pk or not p.is_demo:
                raise ValueError("Набор показа уже принадлежит другому агентству или содержит неучебную карточку.")
        else:
            p = Premises.objects.create(
                agency=agency, creation_key=key("object:" + spec["key"]), is_demo=True,
                label="ДЕМО ПОКАЗ · " + spec["name"], city="Новосибирск",
                district="Советский" if spec["kind"] == "office" else "Калининский" if spec["key"].startswith("grocery") else "Центральный",
                location_confirmed=True, floor="1", premises_type=spec["kind"],
                permitted_uses=[spec["kind"]], area_scope="whole" if spec["key"] == "warehouse" else "block",
                area=spec["area"], rent=spec["rent"], operating=spec["op"], utilities=spec["util"],
                other_monthly=spec["other"], vat_mode="included", deposit=spec.get("deposit", spec["rent"]),
                commission=0, deposit_refundable=True, commercial_source_type="manual",
                commercial_source=SOURCE, commercial_date=timezone.localdate(),
                commercial_status="confirmed", commercial_confirmation=DISCLAIMER,
                lease_terms=DISCLAIMER, availability_confirmed_on=timezone.localdate(),
            )
            made_objects += 1
            observation(p, "area_sqm", actor, value=spec["area"])
            observation(p, "floor", actor, text="1")
            if spec["power"] is not None:
                observation(p, "power_kw", actor, value=spec["power"])
            for code, value in {
                "heating": True, "water_supply": True, "sewerage": True,
                "ventilation": True, "storage_zone": True, "loading_access": True,
                "separate_entrance": spec["entrance"], "parking": spec["parking"],
                "display_windows": spec["windows"],
            }.items():
                observation(p, code, actor, boolean=value)
            observation(p, "visitor_entry", actor,
                structured_value="staff" if spec["kind"] == "office" else "controlled" if spec["kind"] == "warehouse" else "open")
        objects[spec["key"]] = p
    results = []
    for spec in PROFILES:
        req = ClientRequest.objects.filter(creation_key=key("profile:" + spec["key"])).first()
        new_profile = req is None
        if req:
            if req.agency_id != agency.pk or req.owner_id != actor.pk or not req.is_demo:
                raise ValueError("Существующий набор имеет другого владельца. Карточки не изменены.")
        else:
            req = ClientRequest.objects.create(
                agency=agency, owner=actor, creation_key=key("profile:" + spec["key"]),
                title=spec["title"], business=spec["business"], business_format=spec["format"],
                is_demo=True, city="Новосибирск", budget=spec["budget"], start_budget=100000,
                stage="active", business_answers={"customers": "no" if spec["key"] == "office" else "yes",
                    "preparation": "no", "selection": {"area_min": spec["low"], "area_max": spec["high"], "source": SOURCE + ". Учебные условия клиента, не нормативы."}},
            )
            made_profiles += 1
            requirement(req, "area_sqm", operator="range", minimum=spec["low"], maximum=spec["high"])
            requirement(req, "power_kw", operator="gte", minimum=spec["power"])
            requirement(req, "heating", operator="eq", expected=True)
            if spec["key"] != "office":
                requirement(req, "visitor_entry", operator="eq", structured_value="open")
                requirement(req, "floor", operator="eq", expected_text="1")
            if spec["key"] == "grocery":
                for code in ("water_supply", "sewerage", "ventilation", "storage_zone"):
                    requirement(req, code, operator="eq", expected=True)
            requirement(req, spec["wish"], priority="desired", operator="eq", expected=True)
            for name in spec["selected"]:
                p = objects[name]
                RequestPremises.objects.create(request=req, premises=p, adaptation=0,
                    equipment=0, initial_stock=0, cash_reserve=0, other_once=0,
                    assumptions=DISCLAIMER, internal_notes="Контрольный вариант сценария показа")
                evaluate(p, actor, req)
        requirements = active_requirements(req)
        states = []
        for name in spec["selected"]:
            p = objects[name]
            context = RequestPremises.objects.filter(request=req, premises=p).first()
            if context is None:
                continue  # Preserve an employee's explicit removal from comparison.
            card = assess_premises(req, p, requirements,
                list(p.observations.select_related("characteristic")),
                context=context)
            states.append({"key": name, "object": p.pk, "group": card["rating"]["group"],
                "score": card["score"], "monthly": card["economics"]["monthly_total"],
                "area": str(p.area), "reasons": card["rating"]["reasons"]})
        if new_profile:
            expected = "clarify" if spec["key"] == "retail" else "excluded"
            if sum(s["group"] == "recommended" for s in states) < 2 or states[-1]["group"] != expected:
                raise ValueError("Текущая методика изменила контрольные исходы; создание набора отменено.")
        results.append({"profile": req.pk, "title": req.title, "owner": actor.pk,
                        "budget": str(req.budget), "area": [spec["low"], spec["high"]], "selected": states})
    return {"created_profiles": made_profiles, "created_objects": made_objects, "profiles": results}
