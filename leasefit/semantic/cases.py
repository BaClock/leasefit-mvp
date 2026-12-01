"""Public specification cases. These are NOT an independent real-ad holdout."""
CASES = [
    ("power-current", "Мощность 15 кВт", [{"code": "power_kw", "normalized_value": "15", "state": "current", "scope": "premises"}]),
    ("power-possible", "Возможно подключение мощности 50 кВт", [{"code": "power_kw", "normalized_value": "50", "state": "possible"}]),
    ("power-upgrade", "Мощность 8 кВт, можно увеличить до 50", [{"code": "power_kw", "normalized_value": "8", "state": "current"}, {"code": "power_kw", "normalized_value": "50", "state": "possible"}]),
    ("power-future", "Планируемая мощность 40 кВт", [{"code": "power_kw", "normalized_value": "40", "state": "future"}]),
    ("power-negation", "Мощности 15 кВт нет", [{"code": "power_kw", "state": "negated"}]),
    ("power-building", "Мощность здания 100 кВт", [{"code": "power_kw", "normalized_value": "100", "scope": "building"}]),
    ("building-floors", "В здании пять этажей", [{"code": "building_floors", "normalized_value": "5", "scope": "building"}]),
    ("unit-floor", "Помещение на первом этаже пятиэтажного здания", [{"code": "floor", "normalized_value": "1", "state": "current", "scope": "premises"}, {"code": "building_floors", "normalized_value": "5", "scope": "building"}]),
    ("not-basement", "Это не подвал, помещение на первом этаже", [{"code": "floor", "normalized_value": "1", "state": "current"}]),
    ("block-area", "Склад 830 м², сдаётся блок 50 м²", [{"code": "area_sqm", "normalized_value": "830", "scope": "building"}, {"code": "area_sqm", "normalized_value": "50", "scope": "block"}]),
    ("no-division", "Площадь 44 м², деление невозможно", [{"code": "area_sqm", "normalized_value": "44", "scope": "premises", "state": "current"}]),
    ("restroom-only", "Санузел", [{"code": "restroom", "normalized_value": True, "state": "current"}]),
    ("opinion", "Подойдёт под ПВЗ", [{"code": "business_opinion", "state": "opinion"}]),
    ("rent-deposit", "Аренда 50 000 ₽, залог 100 000 ₽", [{"code": "rent", "normalized_value": "50000"}, {"code": "deposit", "normalized_value": "100000"}]),
    ("combined-payment", "Коммунальные и эксплуатационные вместе 5 000 ₽/мес.", [{"code": "combined_payment", "normalized_value": "5000", "period": "month", "services": ["utilities", "operating"]}]),
    ("separate-payments", "Коммунальные 5 000, эксплуатационные 3 000 ₽/мес.", [{"code": "utilities", "normalized_value": "5000", "period": "month"}, {"code": "operating", "normalized_value": "3000", "period": "month"}]),
    ("thousand-payment", "Коммунальные 5 тыс. руб. в месяц", [{"code": "utilities", "normalized_value": "5000", "period": "month"}]),
    ("included-payment", "Эксплуатация включена в аренду", [{"code": "operating", "normalized_value": "0", "state": "current"}]),
    ("unknown-payment", "Коммунальные отдельно", [{"code": "utilities", "normalized_value": None}]),
    ("annual-rate", "Ставка 12 000 ₽/м² в год", [{"code": "rent", "normalized_value": "12000", "period": "year", "basis": "per_sqm"}]),
    ("deposit-months", "Залог за два месяца", [{"code": "deposit", "normalized_value": "2", "basis": "rent_months"}]),
    ("power-range", "Мощность от 20 до 35 кВт", [{"code": "power_kw", "normalized_value": {"min": "20", "max": "35", "qualifier": "range"}}]),
    ("real-abbreviations", "Помещение свободного назначения в цоколе. Площадь 44 кв.м. Отдельный вход. Доступ 24.7. Санузел. Эл. мощности 8кВт.", [
        {"code": "floor", "normalized_value": "цоколь", "state": "current"}, {"code": "area_sqm", "normalized_value": "44"},
        {"code": "separate_entrance", "normalized_value": True}, {"code": "access_24h", "normalized_value": True},
        {"code": "restroom", "normalized_value": True}, {"code": "power_kw", "normalized_value": "8", "state": "current"}]),
]


def assess(text, expected, actual):
    missing = [e for e in expected if not any(all(f.get(k) == v or k == "services" and set(f.get(k, [])) == set(v)
        for k, v in e.items()) for f in actual)]
    allowed = {e["code"] for e in expected}
    if "деление" in text:
        allowed.add("division_allowed")
    extras = [f for f in actual if f["code"] not in allowed]
    unsafe = [f for f in actual if f["code"] == "power_kw" and f["state"] == "current"
        and not any(e.get("code") == "power_kw" and e.get("state", "current") == "current" and e.get("scope", "premises") != "building" for e in expected)
        and f["scope"] != "building"]
    return {"passed": not (missing or extras or unsafe), "missing": missing, "unexpected": extras + unsafe}
