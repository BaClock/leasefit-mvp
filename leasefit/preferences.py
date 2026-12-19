"""Optional ranking choices; they never grant eligibility."""
from decimal import Decimal
from django import forms
from .evidence import resolve
from .geography import district_key, districts_for_city
from .location import location_state
from .operations import ENTRY, UNLOADING


def choices(values):
    return [("", "Без предпочтения"), *values.items()]


CODES = {"target":"area_sqm","district":"district","entry":"visitor_entry",
         "unloading":"unloading_methods","layout":"commercial_layout","ready":"repair_state"}
IMPORTANT = {"pickup":{"entry","district"}, "office":{"layout","ready"},
             "food":{"entry","ready"}, "retail":{"entry","district"},
             "services":{"entry","ready"}}


def important_codes(req):
    fmt = req.business_format
    if fmt in ("pickup.storage", "pickup.oversize"):
        return {"storage_zone", "loading_access", "unloading_methods", "truck_access", "visitor_entry"}
    if fmt == "pickup.standard":
        return {"visitor_entry", "accessible_entrance", "floor", "district"}
    if fmt.startswith("food.bakery") and fmt != "food.bakery_shop":
        return {"power_kw", "ventilation", "water_supply", "sewerage", "separate_exhaust", "loading_access"}
    if fmt.startswith("retail.") or fmt == "food.bakery_shop":
        return {"visitor_entry", "accessible_entrance", "display_windows", "commercial_layout", "district"}
    uses = req.business_answers.get("selection", {}).get("preferred", [])
    if fmt == "other.individual" and "warehouse" in uses:
        return {"truck_access", "loading_access", "unloading_methods", "ceiling_height_m", "storage_zone"}
    if fmt == "other.individual" and "manufacturing" in uses:
        return {"power_kw", "ventilation", "water_supply", "sewerage", "separate_exhaust"}
    result = {CODES[k] for k in IMPORTANT.get(fmt.split(".")[0], set())}
    if fmt.startswith("food."):
        result.update(("district", "display_windows"))
    if fmt.startswith("office."):
        result.add("accessible_entrance")
    return result


def weight(req, code):
    prefs=req.business_answers.get("preferences",{})
    explicit=prefs.get("weight_"+code)
    if explicit in ("1","2","3"):
        return int(explicit)
    return 2 if code in important_codes(req) else 1


class PreferenceForm(forms.Form):
    target = forms.DecimalField(label="Желаемая площадь, м²", required=False, min_value=Decimal(".01"), max_digits=10, decimal_places=2)
    district = forms.ChoiceField(label="Предпочтительный район", required=False)
    entry = forms.ChoiceField(label="Клиентский вход", required=False, choices=choices(ENTRY))
    unloading = forms.ChoiceField(label="Разгрузка", required=False, choices=choices({k:v for k,v in UNLOADING.items() if k!="none"}))
    layout = forms.ChoiceField(label="Планировка", required=False, choices=choices({"open":"Открытая","rooms":"Кабинетная"}))
    ready = forms.BooleanField(label="Желательно без ремонта перед открытием", required=False)
    ignore_reserve = forms.BooleanField(label="Не учитывать запас по месячному бюджету", required=False)

    def __init__(self, data, req):
        super().__init__(data, prefix="pref", initial=req.business_answers.get("preferences",{}))
        self.fields["district"].choices=choices({d:d for d in districts_for_city(
            data.get("city",req.city) if data else req.city)})

        labels={code:self.fields[key].label for key,code in CODES.items()}
        if req.pk:
            for rule in req.requirements.filter(priority="desired").select_related("characteristic"):
                labels.setdefault(rule.characteristic.code,rule.name)
        for code,label in labels.items():
            self.fields["weight_"+code]=forms.ChoiceField(label="Вес · "+label, required=False,
                choices=[("","По формату"),("1","Обычный ×1"),("2","Повышенный ×2"),("3","Высокий ×3")])

    def values(self):
        return {key:str(v) if isinstance(v,Decimal) else v for key,v in self.cleaned_data.items() if v}


def preference_rows(req,p,observations):
    prefs=req.business_answers.get("preferences",{})
    rows=[]
    if not prefs:
        return rows

    def read(code):
        resolution=resolve([o for o in observations if o.characteristic.code==code])
        return resolution["usable"][-1][1] if resolution["usable"] else None

    def add(key,label,value):
        detail="нет надёжных сведений" if value is None else "совпадает" if value==1 else "не совпадает"
        rows.append({"code":CODES[key],"title":label+" — "+detail,"value":str(int(bool(value)))})

    if prefs.get("target"):
        goal=Decimal(prefs["target"])
        if p.area is None or p.area_scope=="division_unknown":
            add("target","Желаемая площадь",None)
        else:
            fit=max(Decimal(0),1-abs(p.area-goal)/goal)
            rows.append({"code":"area_sqm","title":f"Площадь {p.area:g} м² при желаемых {goal:g} м²", "value":str(fit)})
    if prefs.get("district"):
        known=location_state(p)["district"]["trusted"]
        add("district","Район "+prefs["district"],district_key(p.district)==district_key(prefs["district"]) if known else None)
    if prefs.get("entry"):
        value=read("visitor_entry")
        add("entry",ENTRY[prefs["entry"]],value==prefs["entry"] if value else None)
    if prefs.get("unloading"):
        value=read("unloading_methods")
        add("unloading",UNLOADING[prefs["unloading"]],prefs["unloading"] in value if value else None)
    if prefs.get("layout"):
        media=getattr(p,"listing",None)
        layout=str((media.details if media else {}).get("commercial_layout","")).lower().strip()
        mode={"open":"open","открытая":"open","свободная":"open","open space":"open","кабинетная":"rooms","кабинеты":"rooms","rooms":"rooms"}.get(layout)
        add("layout","Открытая планировка" if prefs["layout"]=="open" else "Кабинетная планировка",
            mode==prefs["layout"] if mode else None)
    if prefs.get("ready"):
        state=read("repair_state")
        good={"чистовая отделка","готово к работе","не требует ремонта","евроремонт","дизайнерский ремонт","с ремонтом"}
        bad={"без ремонта","без отделки","требуется ремонт","черновая отделка"}
        add("ready","Готовность к открытию",state in good if state in good|bad else None)
    return rows
