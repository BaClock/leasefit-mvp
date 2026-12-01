"""Human annotation editor. JSON remains an internal extraction contract."""
import math
from django import forms
from django.forms import formset_factory
from leasefit.characteristics import BY_CODE
from .schema import CODES, FACT_SCHEMA, InvalidExtraction, validate

EXTRA_LABELS = {
    "building_floors": "Этажей в здании", "rent": "Аренда", "deposit": "Залог / обеспечительный платёж",
    "commission": "Комиссия", "utilities": "Коммунальные платежи", "operating": "Эксплуатационные расходы",
    "combined_payment": "Общий платёж за несколько услуг", "business_opinion": "Для какого бизнеса предлагает автор",
    "division_allowed": "Можно арендовать часть объекта",
}
PAYMENTS = {"rent", "deposit", "commission", "utilities", "operating", "combined_payment"}
STATES = [("current", "Указано как имеющееся сейчас"), ("possible", "Возможно / можно организовать"),
    ("future", "Запланировано на будущее"), ("negated", "Явно отрицается в описании"),
    ("unknown", "Требует уточнения"), ("conflict", "В описании есть противоречие"),
    ("requirement", "Требование, а не характеристика объекта"), ("opinion", "Мнение автора объявления")]
SCOPES = [("premises", "Сдаваемое помещение целиком"), ("block", "Конкретный сдаваемый блок / часть"),
    ("building", "Всё здание / общая территория"), ("unknown", "Неясно, к чему относится")]


def label(code):
    return BY_CODE[code]["label"] if code in BY_CODE else EXTRA_LABELS.get(code, code)


def metadata():
    return {code: {"label": label(code), "kind": BY_CODE.get(code, {}).get("value_type",
        "boolean" if code == "division_allowed" else "text" if code == "business_opinion" else "number"),
        "unit": BY_CODE.get(code, {}).get("unit", "этаж" if code == "building_floors" else "₽" if code in PAYMENTS else ""),
        "payment": code in PAYMENTS} for code in CODES}


def initial_fact(fact):
    """Edit raw quantities, never accidentally replace them with normalized values."""
    value = fact["value"]
    mode = "unknown" if value is None else value.get("qualifier", "exact") if isinstance(value, dict) else "exact"
    return {**{k: fact[k] for k in ("code", "unit", "scope", "state", "quote", "period", "basis", "services")},
        "value_mode": mode, "value_text": "" if value is None or isinstance(value, (bool, dict)) else str(value),
        "value_bool": "yes" if value is True else "no" if value is False else "",
        "minimum": value.get("min") if isinstance(value, dict) else "",
        "maximum": value.get("max") if isinstance(value, dict) else ""}


def readable_facts(facts):
    result = []
    if isinstance(facts, dict):
        # Existing v5 drafts store grouped readings rather than semantic fact rows.
        facts = [{"code": code, "value": reading.get("value"), "unit": fact.get("extraction", {}).get("unit", ""),
            "quote": reading.get("quote", ""), "scope": reading.get("scope", "unknown"),
            "state": "conflict" if fact.get("conflicting") else "unknown" if reading.get("ambiguous") else "current"}
            for code, fact in facts.items() if isinstance(fact, dict)
            for reading in fact.get("extraction", {}).get("readings", []) if isinstance(reading, dict)]
    for fact in facts or []:
        if not isinstance(fact, dict) or "code" not in fact:
            continue
        value = fact.get("value")
        if isinstance(value, bool):
            value = "Есть" if value else "Нет"
        elif isinstance(value, dict):
            lo, hi = value.get("min"), value.get("max")
            value = f"от {lo} до {hi}" if lo is not None and hi is not None else f"от {lo}" if lo is not None else f"до {hi}"
        elif value is None:
            value = "Не указано"
        result.append({"label": label(fact["code"]), "value": value, "unit": fact.get("unit", ""),
            "quote": fact.get("quote", ""), "scope": dict(SCOPES).get(fact.get("scope"), "Не указано"),
            "state": dict(STATES).get(fact.get("state"), "Не указано")})
    return result


class FactForm(forms.Form):
    code = forms.ChoiceField(label="Характеристика", choices=[("", "Выберите характеристику")] +
        sorted([(code, label(code)) for code in CODES], key=lambda item: item[1]))
    value_text = forms.CharField(label="Значение", required=False, max_length=500,
        widget=forms.TextInput(attrs={"placeholder": "Например: 40; для этажа — 1 или цоколь"}))
    value_bool = forms.ChoiceField(label="Наличие", required=False,
        choices=[("", "Не указано / неизвестно"), ("yes", "Есть / да"), ("no", "Нет")])
    value_mode = forms.ChoiceField(label="Как указано значение", initial="exact", choices=[
        ("exact", "Точное значение"), ("range", "Диапазон от и до"), ("at_least", "Не менее / от"),
        ("at_most", "Не более / до"), ("approximate", "Примерно"), ("unknown", "Значение не указано")])
    minimum = forms.CharField(label="От / примерно", required=False, max_length=40)
    maximum = forms.CharField(label="До", required=False, max_length=40)
    unit = forms.CharField(label="Единица из объявления", required=False, max_length=50,
        help_text="Например: кВт, м², м, см, ₽ или тыс. руб. Число не пересчитывайте.")
    quote = forms.CharField(label="Цитата из описания", max_length=1500, min_length=3,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Скопируйте точную фразу с характеристикой и значением"}))
    scope = forms.ChoiceField(label="К чему относится", choices=SCOPES, initial="premises")
    state = forms.ChoiceField(label="Что утверждает автор", choices=STATES, initial="current")
    period = forms.ChoiceField(label="Период платежа", initial="unknown", choices=[
        ("unknown", "Не указан"), ("month", "В месяц"), ("year", "В год"), ("once", "Разовый платёж")])
    basis = forms.ChoiceField(label="Как начисляется", initial="unknown", choices=[
        ("unknown", "Не указано"), ("total", "За весь объект"), ("per_sqm", "За м²"), ("rent_months", "В месяцах аренды")])
    services = forms.MultipleChoiceField(label="Что входит в общий платёж", required=False,
        widget=forms.CheckboxSelectMultiple, choices=[("utilities", "Коммунальные услуги"),
            ("operating", "Эксплуатация"), ("other", "Другие услуги")])

    def __init__(self, *args, source_text="", **kwargs):
        self.source_text = source_text
        super().__init__(*args, **kwargs)

    def number(self, name):
        raw = self.cleaned_data.get(name, "").replace("\u00a0", "").replace(" ", "").replace(",", ".")
        try:
            value = float(raw)
            if not math.isfinite(value):
                raise ValueError
            return int(value) if value.is_integer() else value
        except ValueError:
            self.add_error(name, "Введите число из объявления, например 40 или 3,5.")

    def clean(self):
        data = super().clean()
        if self.errors:
            return data
        code = data["code"]
        kind = metadata()[code]["kind"]
        mode = data["value_mode"]
        if kind == "boolean":
            value = {"yes": True, "no": False, "": None}[data["value_bool"]]
        elif mode == "unknown":
            value = None
        elif kind == "number":
            if mode == "exact":
                value = self.number("value_text")
            else:
                value = {"qualifier": mode, "min": self.number("minimum") if mode != "at_most" else None,
                    "max": self.number("maximum") if mode in {"range", "at_most"} else None}
        else:
            value = data["value_text"]
            if not value:
                self.add_error("value_text", "Введите значение или выберите «Значение не указано».")
        if self.errors:
            return data
        fact = {k: data[k] for k in ("code", "scope", "state", "quote", "period", "basis", "services")}
        fact.update(value=value, unit="" if kind == "boolean" else data["unit"] or metadata()[code]["unit"])
        if code not in PAYMENTS:
            fact.update(period="unknown", basis="unknown", services=[])
        if fact["basis"] == "rent_months":
            fact["unit"] = "месяц аренды"
        if fact["quote"] not in self.source_text:
            self.add_error("quote", "Цитата должна точно совпадать с фрагментом описания. Скопируйте её из текста выше.")
            return data
        try:
            checked = validate({"facts": [fact]}, self.source_text)[0]
        except InvalidExtraction as exc:
            messages = {
                "Numeric value not present in quotation": "Указанного числа нет в цитате. Проверьте значение и скопируйте фразу целиком.",
                "Reversed range": "Значение «от» не должно быть больше значения «до».",
                "An interval or bound cannot become an exact scalar": "В цитате указан диапазон или граница. Выберите соответствующий способ указания значения.",
                "Currency missing or unsupported": "Для суммы укажите ₽ или руб. Проценты и тарифы за потребление пока требуют доработки справочника; не записывайте их как суммы в рублях.",
                "Restroom does not establish utilities": "Санузел не подтверждает водоснабжение или канализацию. Выберите «Санузел».",
                "Combined payment requires at least two explicit services": "Отметьте минимум две услуги, входящие в общий платёж.",
                "Positive boolean contradicts negation; use a narrower exact quotation": "В цитате есть отрицание. Проверьте «Есть / Нет» или выберите более точную цитату.",
                "Voltage is not power": "Для мощности нужна единица кВт. Напряжение в вольтах не является мощностью.",
                "Unsupported height unit": "Для высоты укажите м, см или мм, как в объявлении.",
                "Unsupported area unit": "Для площади укажите м² или кв. м, как в объявлении.",
                "Unsupported count unit": "Для количества укажите шт. или этаж, как в объявлении.",
                "Unsupported floor-load unit": "Укажите нагрузку в т/м² или кг/м².",
                "Current measurement contradicts explicit modality or negation": "Цитата описывает возможность, планы или отсутствие. Измените поле «Что утверждает автор».",
                "Building measurement projected onto premises": "Параметр относится ко всему зданию. Проверьте поле «К чему относится».",
                "Negated boolean cannot assert presence": "При отрицании выберите «Нет», а не «Есть».",
            }
            raise forms.ValidationError(messages.get(str(exc), "Факт не прошёл проверку. Проверьте единицу, цитату, область и состояние характеристики."))
        self.fact = {key: checked[key] for key in FACT_SCHEMA["required"]}
        return data


FactFormSet = formset_factory(FactForm, extra=1, can_delete=True, max_num=100, validate_max=True, absolute_max=101)
