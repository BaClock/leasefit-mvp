"""Cross-worker shortlist ordering. Cache IDs only, never model instances or rendered HTML."""
import hashlib
import json
from collections import Counter
from django.core.paginator import Paginator
from django.db import connection
from django.utils import timezone
from .models import (ShortlistIndex, ClientRequest, Premises, Requirement, Observation,
                     Characteristic, RequestPremises, ListingPublication, PremisesListing)
from .services import RULES_VERSION
from .location import policy

MIN_CATALOG_SIZE=1000
TOP_GROUPS=("recommended","provisional")


def fingerprint(req,filters):
    # PostgreSQL row versions include bulk writes and removals, even without updated_at.
    # ctid also distinguishes updates within one transaction. Other DB engines bypass this cache.
    pieces=[]
    params=[]
    properties=connection.ops.quote_name(Premises._meta.db_table)
    owned=f"premises_id IN (SELECT id FROM {properties} WHERE agency_id=%s)"
    for model,condition,param in (
        (ClientRequest,"id=%s",req.pk),
        (Requirement,"request_id=%s",req.pk),
        (RequestPremises,"request_id=%s",req.pk),
        (Premises,"agency_id=%s",req.agency_id),
        (ListingPublication,"agency_id=%s",req.agency_id),
        (Observation,owned,req.agency_id),
        (PremisesListing,owned,req.agency_id),
        (Characteristic,"agency_id IS NULL OR agency_id=%s",req.agency_id),
    ):
        table=connection.ops.quote_name(model._meta.db_table)
        pieces.append(f"SELECT md5(string_agg(xmin::text || ':' || ctid::text, ',' ORDER BY ctid)) FROM {table} WHERE {condition}")
        params.append(param)
    with connection.cursor() as c:
        c.execute("SELECT "+",".join("("+piece+")" for piece in pieces),params)
        versions=c.fetchone()
    value=[req.agency_id,req.pk,req.version,req.selection_version,timezone.localdate(),filters,versions,RULES_VERSION,policy()]
    return hashlib.sha256(json.dumps(value,default=str,sort_keys=True).encode()).hexdigest()


def shortlist(req, catalog, count, filters, compute, *, analysis, excluded, page_number, prospect_page=None):
    from .recommendations import top_order
    key=None
    index=None
    if connection.vendor=="postgresql" and count>=MIN_CATALOG_SIZE:
        key=fingerprint(req,filters)
        index=ShortlistIndex.objects.filter(request=req,key=key).values_list("data",flat=True).first()
    if index is None:
        if key:
            # Sort compact values, then hydrate only the requested page with full evidence.
            ranked,counts=compute(catalog,compact=True)
            index={"prospects":[e[0] for e in ranked if len(e)>5 and e[5]],"order":[entry[:3] for entry in ranked],"counts":dict(counts),
                   "top":[entry[0] for entry in sorted((e for e in ranked if e[1] in TOP_GROUPS),key=lambda e:e[4])[:5]]}
            cards=None
        else:
            cards,counts=compute(catalog)
            best=sorted((card for card in cards if card["catalog_group"] in TOP_GROUPS),key=top_order)[:5]
            index={"prospects":[r["p"].pk for r in cards if r["rating"].get("prospect")],"order":[(card["p"].pk,card["catalog_group"],bool(card["outcome"]["financial_limits"])) for card in cards],
                   "counts":dict(counts),"top":[card["p"].pk for card in best]}
        index["causes"]=dict(getattr(counts,"causes",{}))
        if key and key==fingerprint(req,filters):
            ShortlistIndex.objects.get_or_create(request=req,key=key,defaults={"data":index})
            old=list(ShortlistIndex.objects.filter(request=req).order_by("-pk").values_list("pk",flat=True)[6:])
            if old:
                ShortlistIndex.objects.filter(pk__in=old).delete()
    else:
        cards=None
    visible=[row for row in index["order"] if excluded or row[1]!="excluded"]
    candidates=index.get("prospects",[]) if analysis else []
    queue=Paginator(candidates,5).get_page(prospect_page)
    reserved=set(candidates)
    page=Paginator([pk for pk,group,_ in visible if not analysis or (group not in TOP_GROUPS and pk not in reserved)],20).get_page(page_number)
    top_ids=index["top"] if analysis else []
    needed=set(page.object_list+top_ids+queue.object_list)
    if cards is None:
        cards,_=compute(catalog.filter(pk__in=needed)) if needed else ([],{})
        if {c["p"].pk for c in cards}!=needed or key!=fingerprint(req,filters):
            return shortlist(req,catalog,0,filters,compute,analysis=analysis,excluded=excluded,page_number=page_number,prospect_page=prospect_page)
    by_id={c["p"].pk:c for c in cards if c["p"].pk in needed}
    queue.object_list=[by_id[pk] for pk in queue.object_list]
    for position,card in enumerate(queue.object_list,queue.start_index()):
        card["review_rank"]=position
    page.prospects=queue
    page.other_clarify=index["counts"].get("clarify",0)-len(candidates)
    page.causes=Counter(index.get("causes",{})).most_common()
    page.object_list=[by_id[pk] for pk in page.object_list]
    top=[by_id[pk] for pk in top_ids]
    for position,card in enumerate(top,1):
        card["rank"]=position
    return page,top,Counter(index["counts"]),sum(bool(row[2]) for row in visible)
