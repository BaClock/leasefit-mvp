"""Choose a documented area on a request-local copy of a listing."""
from copy import copy
from decimal import Decimal
from .business_fit import area_bounds, settings_for
from .offer_price import calculate, money
from .selection_policy import tolerance


def alternatives(data, low, high, target):
    if data.get("step"):
        step, cap = Decimal(data["step"]), Decimal(data["maximum"])
        if not 0 < step <= cap:
            return []
        # Nearby multiples are sufficient even for very fine increments.
        return sorted({v for pivot in (low, high, target, step, cap)
                       for v in (pivot//step*step, pivot//step*step+step) if step <= v <= cap})
    return sorted({Decimal(o["area"]) for o in data.get("options", [])
                   if o["availability"]=="advertised" and o["area"] and Decimal(o["area"])>0})


def choose_block(req, p, requirements, observations):
    data = p.pricing.get("areas", {})
    if not data.get("basis") or p.commercial_status=="confirmed" or p.commercial_source_type!="listing":
        return p, observations
    if data.get("variable") or data.get("inconsistent") or any(
        x["key"] in ("area", "area_sqm", "rate", "rent") for x in p.listing_conflicts
    ):
        return p, observations
    if p.area and money(p.area) != data.get("offered"):
        return p, observations
    source = p.pricing.get("selected", {})
    if source.get("unit")!="m2" or p.rent is not None or p.rate is None or money(p.rate)!=p.pricing.get("rate"):
        return p, observations
    low, high, _ = area_bounds(requirements, settings_for(req))
    if low is None or high is None or low > high:
        return p, observations
    desired = req.business_answers.get("preferences",{}).get("target")
    target = Decimal(desired) if desired else low
    sizes = alternatives(data,low,high,target)
    if not sizes:
        return p, observations
    obs = list(observations)
    if any(not o.superseded and o.characteristic.code=="area_sqm" and
           (o.source_type!="listing" or o.status=="confirmed") for o in obs):
        return p, obs

    from .services import economics
    from .outcomes import money_text
    limit = req.budget
    ceiling = limit * (1 + tolerance(req, "budget")) if limit is not None else None

    def order(size):
        costs = economics(_project(p, source, size), req, context=None)
        amount = costs["minimum_monthly"]
        monthly = Decimal(amount) if amount is not None else None
        outside = not low <= size <= high
        invalid = not low*(1-tolerance(req,"area_low")) <= size <= high*(1+tolerance(req,"area_high"))
        over = ceiling is not None and monthly is not None and (
            monthly > ceiling or monthly == ceiling and costs["extra_required"])
        close = outside or (limit is not None and monthly is not None and monthly > limit)
        return (invalid, over, monthly is None, close, not costs["complete"],
                abs(size-target) if desired or outside else monthly, size)

    # Include the last affordable multiple even when far from the target.
    if data.get("step") and ceiling is not None:
        step = Decimal(data["step"])
        left, right = 0, int(Decimal(data["maximum"]) // step)
        while left < right:
            mid = (left + right + 1) // 2
            if order(mid * step)[1]:
                right = mid - 1
            else:
                left = mid
        if left:
            sizes.append(left * step)

    size = min(sizes, key=order)
    criterion = "ближе к желаемой площади" if desired else "минимальная нагрузка в диапазоне" if low <= size <= high else "ближайшая доступная площадь"
    local = _project(p, source, size)
    costs = economics(local, req, context=None)
    label = "расходы за месяц" if costs["complete"] else "известные расходы за месяц"
    amount = costs["known_monthly"]
    bill = f"{label} {money_text(amount)}" if amount is not None else "расходы требуют уточнения"
    local.block_choice = {"area":money(size), "basis":data["basis"], "step":data.get("step"),
                          "maximum":data.get("maximum"), "options":data.get("options",[]),
                          "reason":f"Выбран блок {size:g} м² ({criterion}, {bill}). Основание в объявлении — {data['basis']}."}
    for i, o in enumerate(obs):
        if o.characteristic.code=="area_sqm" and not o.superseded and o.source_type=="listing":
            obs[i] = copy(o)
            obs[i].value,obs[i].text,obs[i].status = size,"","unverified"
            obs[i].locator = data["basis"]
    return local, obs


def _project(p, source, size):
    local = copy(p)
    local.area, local.area_scope = size, "block"
    local.pricing = {**p.pricing, "state":"exact","monthly":money(calculate(source,size))}
    local.pricing.pop("reason",None)
    # Rebase only charges whose stored value is still the projected area rate.
    # A different value may be an explicit staff correction.
    from .charge_terms import cost
    for field in ("operating","utilities","commission","deposit"):
        terms=[t for t in p.pricing.get("charges",[]) if t["key"]==field and t["mandatory"]]
        if not terms or not all(t["basis"]=="m2" for t in terms):
            continue
        if {cost(t,p.area) for t in terms} != {getattr(p,field)}:
            continue
        amounts={cost(t,size) for t in terms}
        setattr(local,field,amounts.pop() if len(amounts)==1 else None)
    local.quality = {**p.quality,"issues":[x for x in p.quality.get("issues",[]) if x["code"]!="terms"]}
    return local
