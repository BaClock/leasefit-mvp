"""Versioned business formats and recommendations without legal thresholds."""

from dataclasses import dataclass

from .operations import GENERAL_ACCESS

TEMPLATE_VERSION = "1"


@dataclass(frozen=True)
class BusinessFormat:
    label: str
    defaults: tuple[str, ...] = ()


CATEGORIES = {
    "food": (
        "Общественное питание",
        {
            "coffee_to_go": BusinessFormat(
                "Кофейня навынос", ("water_supply", "sewerage", "ventilation")
            ),
            "coffee_seating": BusinessFormat(
                "Кофейня с посадочными местами",
                ("water_supply", "sewerage", "ventilation", "accessible_entrance"),
            ),
            "cafe_limited": BusinessFormat(
                "Кафе без полного цикла приготовления",
                ("water_supply", "sewerage", "ventilation"),
            ),
            "cafe_kitchen": BusinessFormat(
                "Кафе с собственной кухней",
                ("water_supply", "sewerage", "ventilation", "separate_exhaust"),
            ),
            "bakery": BusinessFormat(
                "Пекарня · формат требует уточнения", ("water_supply", "sewerage", "ventilation")
            ),
            "bakery_retail": BusinessFormat("Пекарня с выпечкой на месте", ("water_supply", "sewerage", "ventilation", "separate_exhaust")),
            "bakery_shop": BusinessFormat("Продажа готовой выпечки", ("storage_zone",)),
            "bakery_production": BusinessFormat("Производственная пекарня", ("water_supply", "sewerage", "ventilation", "separate_exhaust", "loading_access")),
        },
    ),
    "pickup": (
        "Пункты выдачи заказов",
        {
            "standard": BusinessFormat("Стандартный ПВЗ", ("accessible_entrance",)),
            "storage": BusinessFormat(
                "ПВЗ с большой зоной хранения", ("storage_zone",)
            ),
            "oversize": BusinessFormat(
                "ПВЗ с приёмкой крупногабаритных товаров",
                ("storage_zone", "truck_access"),
            ),
        },
    ),
    "retail": (
        "Розничная торговля",
        {
            "grocery": BusinessFormat(
                "Продуктовый магазин", ("storage_zone", "ventilation")
            ),
            "nonfood": BusinessFormat(
                "Непродовольственный магазин", ("display_windows",)
            ),
            "specialized": BusinessFormat(
                "Специализированный магазин", ("storage_zone",)
            ),
        },
    ),
    "services": (
        "Услуги",
        {
            "beauty": BusinessFormat(
                "Салон красоты", ("water_supply", "sewerage", "ventilation")
            ),
            "hair": BusinessFormat("Парикмахерская", ("water_supply", "sewerage")),
            "repair": BusinessFormat("Ремонтная мастерская", ("ventilation",)),
        },
    ),
    "office": (
        "Офисы",
        {
            "clients": BusinessFormat(
                "Офис с приёмом клиентов", ("accessible_entrance", "heating")
            ),
            "internal": BusinessFormat("Офис без приёма клиентов", ("heating",)),
        },
    ),
    "other": (
        "Другое",
        {"individual": BusinessFormat("Индивидуальный профиль бизнеса")},
    ),
}

FORMATS = {
    f"{category}.{key}": spec
    for category, (_, formats) in CATEGORIES.items()
    for key, spec in formats.items()
}
FORMAT_CHOICES = [
    (label, [(f"{category}.{key}", spec.label) for key, spec in formats.items()])
    for category, (label, formats) in CATEGORIES.items()
]

# Explicit opt-ins. No equipment specifications or numeric limits are inferred.
PROCESS_RULES = {
    "intensive": ("unloading_methods", ["any_method"]),
    "parcel_storage": ("storage_zone", True),
    "shopfront": ("display_windows", True),
    "cold_storage": ("cold_storage", True),
    "wet_service": ("wet_points", True),
    "fumes": ("ventilation", True),
    "public_flow": ("visitor_entry", "open"),
    "warm_goods": ("heating", True),
    "heavy_goods": ("truck_access", True),
    "takeaway": ("visitor_entry", "any_visitor"),
    "heat_equipment": ("ventilation", True),
}

QUESTIONS = {
    "intensive": "Частые поставки требуют места для разгрузки?",
    "parcel_storage": "Обязательна зона хранения заказов?",
    "shopfront": "Для магазина или шоурума обязательны витринные окна?",
    "cold_storage": "Обязательно холодильное оборудование в помещении?",
    "wet_service": "Для оказания услуг нужна мокрая точка?",
    "fumes": "Для работы оборудования обязательна вентиляция?",
    "public_flow": "Из-за потока клиентов нужен свободный вход без пропусков?",
    "warm_goods": "Для продукции необходимо отопление?",
    "heavy_goods": "Из-за габаритов или массы товаров нужен подъезд грузовиков?",
    "takeaway": "Для выдачи навынос обязателен вход посетителей?",
    "heat_equipment": "Для печей или теплового оборудования нужна вентиляция?",
    "preparation": "Будет ли приготовление пищи или напитков?",
    "hot_kitchen": "Будет ли горячая кухня?",
    "seating": "Предусмотрены посадочные места?",
    "baking": "Будет ли собственная выпечка?",
    "food_delivery": "Нужна ли приёмка продуктов?",
    "food_storage": "Будут ли храниться продукты или сырьё?",
    "extraction": "Нужна ли отдельная вытяжка по технологии вашего производства?",
    "storage": "Нужна ли зона хранения?",
    "customers": "Будет ли приём клиентов?",
    "oversize": "Планируется ли приём крупногабаритных товаров?",
    "unloading": "Нужна ли отдельная зона разгрузки?",
}
QUESTION_GROUPS = {
    "food": (
        "preparation",
        "hot_kitchen",
        "seating",
        "baking",
        "takeaway",
        "heat_equipment",
        "food_delivery",
        "food_storage",
        "extraction",
    ),
    "pickup": ("storage", "customers", "oversize", "unloading", "intensive", "parcel_storage"),
    "office": ("public_flow",),
    "services": ("wet_service", "fumes"),
    "retail": ("shopfront", "cold_storage"),
    "other": ("warm_goods", "heavy_goods"),
}


def recommendations(format_code, answers):
    proposed = {code: True for code in FORMATS[format_code].defaults}
    for question, additions in {
        "preparation": ("water_supply", "sewerage"),
        "hot_kitchen": ("ventilation",),
        "seating": ("accessible_entrance",),
        "baking": ("ventilation",),
        "food_delivery": ("storage_zone",),
        "food_storage": ("storage_zone",),
        "extraction": ("separate_exhaust",),
        "storage": ("storage_zone",),
        "customers": ("accessible_entrance",),
        "oversize": ("storage_zone", "truck_access"),
    }.items():
        if answers.get(question) == "yes":
            proposed.update(dict.fromkeys(additions, True))
    for question, code in (
        ("customers", "visitor_entry"),
        ("unloading", "unloading_methods"),
    ):
        if answers.get(question) != "no":
            value = answers.get(code)
            if value or answers.get(question) == "yes":
                proposed[code] = value or GENERAL_ACCESS[code]
    if answers.get("operating_schedule"):
        proposed["operating_schedule"] = answers["operating_schedule"]
    for question, code in (("extraction", "separate_exhaust"), ("customers", "accessible_entrance"),
                           ("oversize", "truck_access"), ("unloading", "loading_access"),
                           ("storage", "storage_zone")):
        if answers.get(question) == "no":
            proposed.pop(code, None)
    return proposed
