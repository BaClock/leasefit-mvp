"""Evaluate the current logical offer without rewriting any member or original link."""
from copy import copy
from django.db.models import F
from django.utils import timezone
from .models import Premises, Observation
from .rental_payments import monthly_rent


def invalidate(p):
    if p.group_members:
        Premises.objects.filter(agency_id=p.agency_id,pk__in=p.group_members).exclude(pk=p.pk).update(
            version=F("version")+1, updated_at=timezone.now())


def offer(p):
    if not p.group_members or getattr(p,"_resolved_group",False):
        return p
    members=list(Premises.objects.filter(agency_id=p.agency_id,pk__in=p.group_members)
                 .select_related("listing").prefetch_related("publications").order_by("id"))
    pubs=[pub for m in members for pub in m.publications.all()]
    ids={pub.premises_id for pub in pubs if pub.active}
    reliable=[m for m in members if m.commercial_status=="confirmed"]
    current=[m for m in members if m.pk in ids or not m.publications.all()]
    sources=reliable or current
    result=copy(p)
    result._resolved_group=True
    result.fit_publications=pubs
    result._active_members=ids
    result.has_active_publication=bool(ids)
    result.has_publications=bool(pubs)
    result.listing_conflicts=[]
    result.group_terms=[]
    if sources:
        primary=sources[0]
        for field in ("pricing","commercial_source_type","commercial_status","commercial_date","commercial_source",
                      "commercial_confirmation","listing_url","area_scope","quality","deposit_refundable"):
            setattr(result,field,getattr(primary,field))
        if current:
            result.premises_type=current[0].premises_type
            result._state.fields_cache["listing"]=getattr(current[0],"listing",None)
        for obj in sources:
            result.listing_conflicts.extend(obj.listing_conflicts)
        for field in ("area","utilities","operating","service_bundle","other_monthly","commission","vat_mode",
                      "vat_rate","deposit","deposit_months","floor","permitted_uses"):
            values=[getattr(m,field) for m in sources if getattr(m,field) not in (None,"","unknown",[])]
            if values:
                setattr(result,field,values[0])
            else:
                setattr(result,field,getattr(primary,field))
            if any(v!=values[0] for v in values):
                result.listing_conflicts.append({"key":field,"label":str(p._meta.get_field(field).verbose_name)})
                setattr(result,field,p._meta.get_field(field).get_default())
        result.bundle_sources=[row for m in sources for row in m.bundle_sources]
        prices={monthly_rent(m) for m in sources if monthly_rent(m) is not None}
        result.rent,result.rate=primary.rent,primary.rate
        for m in members:
            result.group_terms.append({"id":m.pk,"monthly":monthly_rent(m),"active":m.pk in ids,"url":m.listing_url})
        if len(prices)>1:
            result.rent=result.rate=None
            result.commercial_status="conflict"
            result.listing_conflicts.append({"key":"rent","label":"Различаются цены объединённых предложений"})
        elif len(prices)==1 and monthly_rent(result) is None:
            result.rent=next(iter(prices))
            result.rate=None
        if result.listing_conflicts and len(reliable)>1:
            result.commercial_status="conflict"
    return result


def group_assessment(p,observations,preliminary):
    obj=offer(p)
    if not p.group_members:
        return p,observations,preliminary
    active={pub.pk for pub in obj.fit_publications if pub.active}
    facts=Observation.objects.filter(premises_id__in=p.group_members,premises__agency_id=p.agency_id).select_related("characteristic").order_by("id")
    observations=[o for o in facts if o.source_type!="listing" or o.provenance.get("publication_id") in active
                  or not o.provenance.get("publication_id") and o.premises_id in obj._active_members]
    return obj,observations,bool(active)
