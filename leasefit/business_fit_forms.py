from django import forms

from .business import FORMAT_CHOICES
from .business_fit import USES, area_bounds, area_sources, settings_for
from .characteristics import BY_CODE
from .parser_forms import CheckPicker

ENGINEERING = [(code, BY_CODE[code]["label"]) for code in ("water_supply", "sewerage", "ventilation", "separate_exhaust")]


class BusinessFitForm(forms.Form):
    transition_token = forms.CharField(widget=forms.HiddenInput, required=False)
    transfer = forms.MultipleChoiceField(label="Какие прежние условия перенести (по умолчанию — настройки нового формата)", choices=(), widget=forms.CheckboxSelectMultiple, required=False)
    version = forms.IntegerField(widget=forms.HiddenInput)
    business_format = forms.ChoiceField(label="Конкретный формат бизнеса", choices=FORMAT_CHOICES)
    preferred = forms.MultipleChoiceField(label="Предпочтительные назначения", choices=USES, widget=CheckPicker, required=False)
    conditional = forms.MultipleChoiceField(label="Назначения после проверки сотрудником", choices=USES, widget=CheckPicker, required=False)
    excluded = forms.MultipleChoiceField(label="Несовместимые назначения", choices=USES, widget=CheckPicker, required=False)
    area_min = forms.DecimalField(label="Необходимая площадь от, м²", required=False, min_value=0, max_digits=14, decimal_places=2)
    area_max = forms.DecimalField(label="Необходимая площадь до, м²", required=False, min_value=0, max_digits=14, decimal_places=2)
    floor_min = forms.IntegerField(label="Этаж от", required=False, min_value=-10, max_value=200)
    floor_max = forms.IntegerField(label="Этаж до", required=False, min_value=-10, max_value=200)
    customer_access = forms.BooleanField(label="Необходим клиентский вход", required=False)
    storage = forms.BooleanField(label="Необходима зона хранения", required=False)
    loading = forms.BooleanField(label="Необходима разгрузка", required=False)
    truck = forms.BooleanField(label="Необходим подъезд грузового транспорта", required=False)
    engineering = forms.MultipleChoiceField(label="Инженерные условия процесса", choices=ENGINEERING, widget=CheckPicker, required=False)
    source = forms.CharField(label="Источник и пояснение настроек", max_length=700, widget=forms.Textarea(attrs={"rows": 2}))

    budget_mode = forms.ChoiceField(label="Месячный бюджет: строгость", choices=[("hard","Жёсткое ограничение"),("flex","Допускается небольшое отклонение")], initial="hard", required=False)
    budget_tolerance = forms.DecimalField(label="Допуск месячного бюджета, %", initial=10, min_value=0, max_value=10, required=False)
    area_low_mode = forms.ChoiceField(label="Минимальная площадь: строгость", choices=[("hard","Жёсткое ограничение"),("flex","Допускается небольшой недостаток")], initial="hard", required=False)
    area_low_tolerance = forms.DecimalField(label="Допустимый недостаток площади, %", initial=10, min_value=0, max_value=10, required=False)
    area_high_mode = forms.ChoiceField(label="Максимальная площадь: строгость", choices=[("hard","Жёсткое ограничение"),("flex","Допускается небольшое превышение")], initial="hard", required=False)
    area_high_tolerance = forms.DecimalField(label="Допустимое превышение площади, %", initial=10, min_value=0, max_value=10, required=False)

    def __init__(self, *args, request_obj, requirements, transfer_choices=(), transition_token="", **kwargs):
        config = settings_for(request_obj)
        low, high, _ = area_bounds(requirements, config)
        super().__init__(*args, initial={
            **config, "version": request_obj.version, "business_format": request_obj.business_format,
            "area_min": low, "area_max": high,
        }, **kwargs)
        self.fields["transfer"].choices = transfer_choices
        self.initial["transition_token"] = transition_token
        if not transfer_choices:
            self.fields.pop("transfer")
        self.area_requirements = [r for r in requirements if r.characteristic.code == "area_sqm"]
        self.area_sources = area_sources(requirements, config)
        if self.area_requirements:
            for name in ("area_min", "area_max"):
                self.fields[name].help_text = "Существующие границы в требованиях профиля имеют приоритет. Их можно изменить в профиле."

    def clean(self):
        data = super().clean()
        for low, high in (("area_min", "area_max"), ("floor_min", "floor_max")):
            if data.get(low) is not None and data.get(high) is not None and data[low] > data[high]:
                self.add_error(high, "Верхняя граница меньше нижней.")
        if set(data.get("excluded", ())) & (set(data.get("preferred", ())) | set(data.get("conditional", ()))):
            self.add_error("excluded", "Исключённое назначение нельзя одновременно разрешить.")
        return data

    def selection(self):
        return {
            name: str(value) if name in {"area_min", "area_max", "budget_tolerance", "area_low_tolerance", "area_high_tolerance"} and value is not None else value
            for name, value in self.cleaned_data.items() if name not in {"version", "business_format", "transfer", "transition_token"}
        }


def validate_profile_area(grouped, formset):
    from copy import copy
    from types import SimpleNamespace
    rules = []
    for form in formset.forms:
        data = getattr(form, "cleaned_data", {})
        obj = form.instance
        if not data or data.get("DELETE") or not obj.characteristic_id or obj.characteristic.code != "area_sqm":
            continue
        obj = copy(obj)
        for field in ("operator", "minimum", "maximum", "priority"):
            setattr(obj, field, data.get(field))
        rules.append(obj)
    if "area_sqm" not in grouped.ambiguous_codes:
        data = grouped.cleaned_data
        low, high = data.get("area_sqm_min"), data.get("area_sqm_max")
        rules.append(SimpleNamespace(
            characteristic=SimpleNamespace(code="area_sqm"), priority=data.get("area_sqm_priority"),
            minimum=low if low is not None else high, maximum=high,
            operator="range" if low is not None and high is not None else "gte" if low is not None else "lte",
        ))
    low, high, _ = area_bounds(rules, {})
    if low is not None and high is not None and low > high:
        grouped.add_error(None, "Обязательные границы площади противоречат друг другу. Исправьте требования площади.")
        return False
    return True
