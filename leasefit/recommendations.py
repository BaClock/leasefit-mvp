"""Read-only, agency-scoped shortlist preview."""

from collections import Counter
from decimal import Decimal

from datetime import timedelta

from django.db.models import F, Exists, OuterRef, Prefetch, Q
from django.utils import timezone
from .listing_filters import CATEGORY_NAMES
from .location import geography_result

from .geography import district_key, districts_for_city, requested_districts
from .models import Characteristic, ListingPublication, RequestPremises, Requirement
from .outcomes import GROUPS, budget_excess, outcome_priority
from .services import (
    assess_premises,
    assess_requirements,
    ranking_observations,
    score_order,
)


def power_summary(observations):
    from .evidence import resolve
    readings = [o for o in observations if o.characteristic.code == "power_kw"]
    result = resolve(readings)
    if not result["usable"]:
        return None
    return {"value": result["usable"][-1][1], "confirmed": True}



def for_request_city(catalog, req):
    catalog = catalog.filter(agency_id=req.agency_id, merged_into__isnull=True)
    if not req.is_demo:
        catalog = catalog.filter(is_demo=False)
    if req.city.strip():
        catalog = catalog.filter(
            Q(city__iexact=req.city.strip()) | Q(location_confirmed=False) | Q(city="")
        )
    return catalog


def with_availability(catalog):
    publications = ListingPublication.objects.filter(premises_id=OuterRef("pk"))
    siblings = ListingPublication.objects.filter(premises__merged_into_id=OuterRef("pk"),agency_id=OuterRef("agency_id"))
    return catalog.annotate(
        has_publications=Exists(publications)|Exists(siblings),
        has_active_publication=Exists(publications.filter(active=True))|Exists(siblings.filter(active=True)),
    )


def staff_availability():
    return Q(availability_confirmed_on__gte=timezone.localdate() - timedelta(days=7))


def is_available(obj):
    return not obj.has_publications or obj.has_active_publication or bool(
        obj.availability_confirmed_on and obj.availability_confirmed_on >= timezone.localdate() - timedelta(days=7)
    )


def category_rank(req, obj):
    category, _, format_name = req.business_format.partition(".")
    preferred = {
        "food": {"catering", "retail", "free_purpose"},
        "pickup": {"retail", "free_purpose"},
        "retail": {"retail", "free_purpose"},
        "service": {"retail", "free_purpose"},
        "services": {"retail", "free_purpose"},
        "office": {"office", "free_purpose"},
        "production": {"manufacturing", "warehouse"},
    }.get(category, set())
    if "bak" in format_name:
        preferred = preferred | {"manufacturing"}
    from .business_fit import settings_for
    preferred = set(settings_for(req)["preferred"])
    listing = getattr(obj, "listing", None)
    categories = set(listing.categories if listing else ())
    return not bool(preferred.intersection(categories))


def top_order(card):
    return sort_key(card, None)


def technical_filters(filters):
    selected = {
        code: filters[field]
        for field, code in (
            ("power_min", "power_kw"),
            ("water", "water_supply"),
            ("ventilation", "ventilation"),
        )
        if filters.get(field) not in (None, "")
    }
    if not selected:
        return []
    characteristics = Characteristic.objects.in_bulk(selected, field_name="code")
    return [
        Requirement(
            characteristic=characteristics[code],
            name=characteristics[code].label,
            unit=characteristics[code].unit,
            operator="gte" if code == "power_kw" else "eq",
            minimum=value if code == "power_kw" else None,
            expected=value == "yes",
            priority="required",
        )
        for code, value in selected.items()
    ]


def recommend_catalog_premises(
    req, catalog, requirements, filters, selected_cards, *, district_names=None, compact=False
):
    """Evaluate all eligible candidates before sorting or paginating."""
    counts = Counter({group: 0 for group in GROUPS})
    counts.causes = Counter({name:0 for name in ("Бюджет","Площадь","Назначение","Технические уточнения")})
    if not any(row.priority == "required" for row in requirements):
        return [], counts
    candidates = with_availability(for_request_city(catalog, req)).select_related("listing")
    registered = districts_for_city(req.city)
    if district_names is None:
        available = ()
        if not registered and req.geography.strip():
            available = (
                candidates.exclude(district="")
                .values_list("district", flat=True)
                .distinct()
            )
        district_names, _ = requested_districts(req, available)
    required_districts = {district_key(name) for name in district_names or ()}
    if required_districts and registered:
        # Only skip canonical, currently trusted mismatches. Legacy spellings,
        # missing locations and obsolete boundaries still go through geography_result.
        from .location import policy
        outside=[d for d in registered if district_key(d) not in required_districts]
        trusted=Q(location_result__district__trusted=True) & (
            Q(location_result__method="manual") | Q(location_result__policy=policy()))
        rejected=catalog.filter(trusted,district__in=outside).values("pk")
        candidates=candidates.exclude(pk__in=rejected)
    if compact:
        candidates=candidates.defer("listing__photos")
    for field, lookup in (
        ("q", "label__icontains"),
        ("premises_type", "premises_type"),
        ("area_min", "area__gte"),
        ("area_max", "area__lte"),
        ("district", "district"),
    ):
        value = filters.get(field)
        if value not in (None, ""):
            candidates = candidates.filter(**{lookup: value})
            if field == "district":
                candidates = candidates.filter(Q(location_result__district__trusted=True) | Q(location_result={}))
    if filters.get("only_new"):
        candidates = candidates.exclude(pk__in=selected_cards)
    if filters.get("availability") == "archived":
        candidates = candidates.filter(has_publications=True, has_active_publication=False).exclude(staff_availability())
    else:
        candidates = candidates.filter(Q(has_publications=False) | Q(has_active_publication=True) | staff_availability())
    criteria = technical_filters(filters)
    candidates = candidates.prefetch_related(
        Prefetch("publications", queryset=ListingPublication.objects.only("id","premises_id","active").annotate(
            fit_notes=F("snapshot__description_analysis__notes"),
            fit_categories=F("snapshot__categories"), fit_deposit=F("snapshot__deposit_text")), to_attr="fit_publications"),
        Prefetch(
            "observations",
            queryset=ranking_observations(
                [*requirements, *criteria], extra_codes=("power_kw",)
            ),
            to_attr="ranking_observations",
        )
    )

    results = []
    contexts = {
        link.premises_id: link for link in RequestPremises.objects.filter(request=req, premises_id__in=selected_cards)
    }
    for obj in (candidates.iterator(chunk_size=750) if compact else candidates):
        preliminary = obj.has_active_publication
        geo_status, geo_reason, location = geography_result(req, obj)
        location_uncertain = geo_status == 'clarify'
        listing_location = location.get('method') == 'listing'
        if district_names is not None and location['district']['trusted'] and district_key(obj.district) not in required_districts:
            continue
        if geo_status == 'blocker':
            continue
        observations = obj.ranking_observations
        if criteria and assess_requirements(obj, criteria, observations, preliminary=preliminary)[0] != "pass":
            continue
        card = (
            dict(selected_cards[obj.pk])
            if obj.pk in selected_cards and not obj.has_publications
            else assess_premises(req, obj, requirements, observations, context=contexts.get(obj.pk), preliminary=preliminary)
        )
        if obj.group_members or getattr(card["p"],"block_choice",None):
            obj=card["p"]
        else:
            card["p"]=obj
        costs = card["economics"]
        if filters.get("monthly_max") is not None and (
            not costs["complete"]
            or Decimal(costs["monthly_total"]) > filters["monthly_max"]
        ):
            continue
        if filters.get("only_confirmed") and not card["evidence"]["confirmed"]:
            continue
        available = is_available(obj)
        card["catalog_group"] = "excluded" if not available else "clarify" if location_uncertain and card["outcome"]["group"] != "excluded" else card["outcome"]["group"]
        if filters.get("status") and card["status"] != filters["status"]:
            continue
        if filters.get("budget_state") and card["outcome"]["monthly"]["state"] != filters["budget_state"]:
            continue
        if filters.get("score_min") is not None and (card["score"] is None or card["score"] < filters["score_min"]):
            continue
        if filters.get("completeness") == "complete" and (card["unclear_count"] or not costs["complete"]):
            continue
        if filters.get("completeness") == "unknown" and not (card["unclear_count"] or not costs["complete"]):
            continue
        card["selected"] = obj.pk in selected_cards
        card["location_by_listing"] = listing_location and not obj.location_confirmed
        card["location"] = location
        if not compact:
            card["power"] = power_summary(observations)
        card["category_rank"] = category_rank(req, obj)
        counts[card["catalog_group"]] += 1
        flags = set()
        if card["rating"].get("budget_excluded"):
            flags.add("Бюджет")
        for row in card["rows"]:
            if row["priority"]!="required":
                continue
            if row["status"]=="blocker":
                if row["code"] in ("area_sqm","business_area"):
                    flags.add("Площадь")
                elif row["code"]=="business_purpose":
                    flags.add("Назначение")
                else:
                    flags.add(row["requirement"])
            elif row["status"]=="clarify" and row["code"] not in (
                    "business_geography","business_area","area_sqm","business_quality","business_purpose"):
                flags.add("Технические уточнения")
        counts.causes.update(flags)
        if compact:
            key=sort_key(card,filters.get("sort"))
            results.append((obj.pk,card["catalog_group"],bool(card["outcome"]["financial_limits"]),key,
                            top_order(card) if card["catalog_group"] in ("recommended","provisional") else None, bool(card["rating"].get("prospect"))))
            continue
        listing = getattr(obj, "listing", None)
        card["categories"] = [CATEGORY_NAMES[code] for code in (listing.categories if listing else ()) if code in CATEGORY_NAMES]
        results.append(card)
    results.sort(key=(lambda item:item[3]) if compact else (lambda card: sort_key(card, filters.get("sort"))))
    return results, counts


def sort_key(card, mode):
    from .outcomes import GROUP_ORDER
    obj=card["p"]
    preference = (obj.area is None, -(obj.area or 0)) if mode == "area" else (not card["economics"]["complete"],Decimal(card["economics"]["monthly_total"])) if mode == "monthly" else ()
    # Within exclusions, show negotiable price issues before technical blockers.
    hard_blocker = card["catalog_group"]=="excluded" and card["status"]=="blocker"
    from .prospects import order
    return (GROUP_ORDER[card["catalog_group"]], order(card), hard_blocker, score_order(card), -Decimal(card["rating"]["completeness"]), Decimal(card["rating"]["deviation"]), preference, card["category_rank"], obj.pk)
