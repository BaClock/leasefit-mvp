"""Business compatibility gates shared by every calculation entry point."""

import re
from decimal import Decimal, InvalidOperation
from datetime import timedelta
from django.utils import timezone

from .business import FORMATS
from .listing_filters import CATEGORY_NAMES
from .geography import district_key, place_key, requested_districts

TYPE_MAP = {"food": "catering", "retail": "retail", "office": "office", "warehouse": "warehouse", "service": "service"}
USES = [*CATEGORY_NAMES.items(), ("service", "Услуги")]
USE_NAMES = dict(USES)
SOURCE = "Настройки LeaseFIT для предварительного подбора. Условия уточняет клиент. Числовые нормы автоматически не назначаются."
EXTRA_CODES = ("area_sqm", "floor", "visitor_entry", "accessible_entrance", "storage_zone", "loading_access",
               "unloading_methods", "truck_access", "water_supply", "sewerage", "ventilation", "separate_exhaust")


def defaults(req):
    code = req.business_format
    category = code.split(".")[0]
    preferred = {
        "food": ["catering", "retail", "free_purpose"], "pickup": ["retail", "free_purpose"],
        "office": ["office", "free_purpose"], "retail": ["retail", "free_purpose"],
        "services": ["service", "retail", "free_purpose"],
    }.get(category, ["free_purpose"])
    conditional = ["warehouse", "manufacturing"] if code in {
        "pickup.storage", "pickup.oversize", "food.bakery_retail", "food.bakery_production",
    } else ["office"]
    if code == "food.bakery_production":
        preferred, conditional = ["manufacturing", "catering"], ["warehouse", "free_purpose"]
    customers = category in {"pickup", "retail", "services", "food"} and code != "food.bakery_production"
    engineering = []
    answers = req.business_answers
    baking = code in {"food.bakery_retail", "food.bakery_production"} or answers.get("baking") == "yes"
    if baking or answers.get("preparation") == "yes":
        engineering += ["water_supply", "sewerage", "ventilation"]
    if baking or answers.get("extraction") == "yes":
        engineering += ["separate_exhaust"]
    return {
        "preferred": preferred, "conditional": conditional, "excluded": [],
        "customer_access": customers or answers.get("customers") == "yes",
        "storage": code in {"pickup.storage", "pickup.oversize"} or answers.get("storage") == "yes" or answers.get("food_storage") == "yes",
        "loading": code in {"pickup.oversize", "food.bakery_production"} or answers.get("unloading") == "yes",
        "truck": code == "pickup.oversize" or answers.get("oversize") == "yes",
        "engineering": sorted(set(engineering)), "source": SOURCE,
    }


def settings_for(req):
    return {**defaults(req), **req.business_answers.get("selection", {})}


def row(key, label, status, reason, *, value="", sources=(), characteristic_id=None):
    return {
        "requirement_id": "business:" + key, "characteristic_id": characteristic_id or "business:" + key,
        "code": "business_" + key, "requirement": label, "name": label,
        "priority": "required", "status": status, "label": {"pass": "Соответствует", "clarify": "Требует уточнения", "blocker": "Не соответствует"}[status],
        "reason": reason, "value": value or reason, "adjustment": reason if status == "blocker" else "",
        "question": reason if status == "clarify" else "", "sources": list(sources), "compatibility": True,
    }


def area_bounds(requirements, config):
    area = [r for r in requirements if r.characteristic.code == "area_sqm" and r.priority == "required"]
    lows, highs = [], []
    for r in area:
        if r.minimum is not None and r.operator in {"gte", "eq", "range"}:
            lows.append(r.minimum)
        if r.operator == "lte" and r.minimum is not None:
            highs.append(r.minimum)
        if r.operator == "eq" and r.minimum is not None:
            highs.append(r.minimum)
        if r.operator == "range" and r.maximum is not None:
            highs.append(r.maximum)
    low = max(lows) if lows else Decimal(config["area_min"]) if config.get("area_min") else None
    high = min(highs) if highs else Decimal(config["area_max"]) if config.get("area_max") else None
    return low, high, area


def area_sources(requirements, config):
    sources = [f"{r} · {r.get_priority_display()} · источник: {r.origin}" for r in requirements if r.characteristic.code == "area_sqm" and r.priority != "na"]
    for key, label in (("area_min", "Нижняя граница"), ("area_max", "Верхняя граница")):
        if config.get(key) is not None:
            sources.append(f"{label}: {config[key]} м² · настройки подбора · {config.get('source') or 'источник требует уточнения'}")
    return sources


def compatibility(req, p, requirements, observations, *, preliminary=False):
    if p.is_demo and not req.is_demo:
        return [row("demo", "Учебное помещение", "blocker", "Учебные данные не участвуют в реальном подборе. Помещение оставлено в сравнении только как учебный пример.")]
    if req.business_format not in FORMATS:
        return [row("format", "Формат бизнеса", "clarify", "Выберите конкретный формат бизнеса.")]
    config = settings_for(req)
    results = []
    if p.migration_conflicts:
        results.append(row("migration", "Конфликт сведений при объединении", "clarify", "Источники MVP и showcase содержат разные значения. Сведения сохранены в карточке; требуется выбрать актуальное значение."))
    districts, unresolved = requested_districts(req, ())
    known_city = bool(p.city and place_key(p.city) == place_key(req.city))
    known_district = not districts or district_key(p.district) in {district_key(name) for name in districts}
    location_conflict = any(c["key"] in {"city", "district", "label"} for c in p.listing_conflicts) and not p.location_confirmed
    if location_conflict or not req.city or not p.city or unresolved or districts and not p.district:
        status, reason = "clarify", "Местоположение требует уточнения."
    elif not known_city or not known_district:
        status, reason = "blocker", "Город или район не соответствует профилю бизнеса."
    else:
        status, reason = "pass", "Город и выбранные районы соответствуют профилю."
    results.append(row("geography", "География бизнеса", status, reason))
    if req.business_format == "food.bakery":
        results.append(row("format", "Процесс пекарни", "clarify", "Уточните формат пекарни: выпечка на месте, готовая продукция или производство."))
    low, high, area_rules = area_bounds(requirements, config)
    area = p.area
    listing = getattr(p, "listing", None)
    description = listing.description if listing else ""
    division = p.area_scope == "division_unknown" or (
        p.area_scope == "offered" and re.search(r"делени[ея]|сда[её]тся\s+часть|аренда\s+части|блоки\s+от|площади\s+от", description, re.I)
    )
    area_conflict = p.commercial_status != "confirmed" and any(c["key"] in {"area", "area_sqm"} for c in p.listing_conflicts)
    area_id = area_rules[0].characteristic_id if area_rules else None
    status, reason = "pass", f"Площадь сдаваемого предложения {area} м² входит в диапазон {low}–{high} м²."
    if low is not None and high is not None and low > high:
        status, reason = "clarify", "Обязательные требования площади противоречат друг другу. Исправьте границы в профиле."
    elif division or area is None or area <= 0 or area_conflict:
        status, reason = "clarify", "Уточните площадь конкретного сдаваемого блока и условия деления. Площадь здания не заменяет площадь блока."
    elif (low is not None and area < low) or (high is not None and area > high):
        violated = [
            rule for rule in area_rules if rule.minimum is not None and (
                rule.operator in {"gte", "range", "eq"} and area < rule.minimum
                or rule.operator in {"lte", "eq"} and area > rule.minimum
                or rule.operator == "range" and rule.maximum is not None and area > rule.maximum
            )
        ]
        mandatory = not violated or any(rule.priority == "required" for rule in violated)
        status = "blocker" if mandatory else "clarify"
        reason = f"Площадь предложения {area} м² вне диапазона {low if low is not None else 'не задано'}–{high if high is not None else 'не задано'} м². Предполагаемая часть объекта не учитывается."
    elif low is None or high is None:
        status, reason = "clarify", "Задайте обе границы необходимой площади в требованиях или настройках подбора."
    results.append(row("area", "Масштаб и площадь сдаваемого объекта", status, reason, characteristic_id=area_id))
    categories = set(listing.categories if listing else ())
    publications = getattr(p, "fit_publications", None)
    if publications is None:
        publications = list(p.publications.all())
    active_publications = [pub for pub in publications if pub.active]
    source_uses = [set(pub.snapshot.get("categories") or ()) for pub in active_publications if pub.snapshot.get("categories")]
    if publications and not active_publications and not (
        p.availability_confirmed_on and p.availability_confirmed_on >= timezone.localdate() - timedelta(days=7)
    ):
        results.append(row("availability", "Актуальность предложения", "clarify", "Все публикации недоступны. Проверьте возможность аренды."))
    common = TYPE_MAP.get(p.premises_type)
    conflict = bool(common and categories and common not in categories) or any(
        not first.intersection(second) for first in source_uses for second in source_uses
    )
    if p.permitted_uses:
        categories, conflict = set(p.permitted_uses), False
    elif common:
        categories.add(common)
    usage = ", ".join(USE_NAMES.get(code, code) for code in sorted(categories)) or "Не указано"
    if conflict or any(c["key"] in {"premises_type", "categories"} for c in p.listing_conflicts) and not p.permitted_uses:
        status, reason = "clarify", "Назначения в карточке и публикациях противоречат друг другу."
    elif not categories:
        status, reason = "clarify", "Уточните назначение помещения."
    elif categories.intersection(config["excluded"]):
        status, reason = "blocker", "Назначение исключено настройками выбранного формата."
    elif categories.intersection(config["preferred"]):
        status, reason = "pass", f"Назначение подходит формату «{req.business_format_label}». Дополнительно проверяются процессы и доступ."
    elif categories.intersection(config["conditional"]):
        status, reason = "clarify", "Условно допустимое назначение. Сотруднику нужно проверить использование помещения для этого бизнеса."
    else:
        status, reason = "blocker", f"Назначение не подходит формату «{req.business_format_label}» по настройкам подбора."
    results.append(row("purpose", "Назначение для выбранного формата", status, reason, value=usage + ". " + reason))
    needed = []
    if config["customer_access"]:
        needed.append(("visitor_entry", "Клиентский вход"))
    if config["storage"]:
        needed.append(("storage_zone", "Зона хранения"))
    if config["loading"]:
        needed.append(("loading_access", "Разгрузка"))
    if config["truck"]:
        needed.append(("truck_access", "Подъезд грузового транспорта"))
    needed.extend((code, "Инженерное условие процесса") for code in config["engineering"])
    codes = {r.characteristic.code for r in requirements if r.priority == "required" or r.origin == "client"}
    for code, label in needed:
        # Explicit requirements, including user-selected priority, own this characteristic.
        alternatives = {"loading_access": "unloading_methods", "truck_access": "delivery_vehicles", "visitor_entry": "visitor_access"}
        if code in codes or alternatives.get(code) in codes:
            continue
        from .models import Requirement
        from .services import check_requirement
        from .operations import GENERAL_ACCESS
        relevant = [o for o in observations if o.characteristic.code == code]
        from .models import Characteristic
        char = relevant[0].characteristic if relevant else Characteristic(code=code, label=label, value_type="enum" if code == "visitor_entry" else "boolean", allowed_operators=["eq"])
        rule = Requirement(characteristic=char, name=label, operator="eq", unit=char.unit, priority="required", expected=True,
                           structured_value=GENERAL_ACCESS["visitor_entry"] if code == "visitor_entry" else None)
        checked = check_requirement(rule, p, observations=relevant, preliminary=preliminary)
        result = row(code, label, checked["status"], checked["reason"], sources=checked["sources"], characteristic_id=char.pk)
        result.update(evidence_applicable=True, evidence_code=code)
        results.append(result)
    floor_low, floor_high = config.get("floor_min"), config.get("floor_max")
    if "floor" not in codes and (floor_low is not None or floor_high is not None):
        try:
            floor = Decimal(p.floor)
            good = (floor_low is None or floor >= Decimal(str(floor_low))) and (floor_high is None or floor <= Decimal(str(floor_high)))
            status = "pass" if good else "blocker"
            reason = f"Этаж {p.floor}, допустимые границы {floor_low}–{floor_high}."
        except InvalidOperation:
            status, reason = "clarify", "Уточните этаж помещения."
        results.append(row("floor", "Этаж для выбранного формата", status, reason))
    return results
