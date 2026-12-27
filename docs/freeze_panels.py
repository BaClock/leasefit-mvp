"""Prepare local masked panels from the 8010 backup. Never invoke the assessor."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
import random
import re
from pathlib import Path

from django.db import connection
from leasefit.models import ClientRequest, Premises, DuplicatePair, ListingPublication
from leasefit.business import FORMATS
from leasefit.business_fit import area_bounds, settings_for
from leasefit.services import active_requirements

from leasefit.location_address import address_key, key_string
from leasefit.services import RULES_VERSION

from django.conf import settings

prior=Path("/prior")
refresh=prior.is_dir()
if refresh:
    assert settings.UX_PREVIEW and connection.settings_dict["NAME"] in ("scope30","terms32","leasefit_ux")
else:
    assert connection.settings_dict["NAME"]=="context27"
root=Path("/out")
previous=Path("/previous")
randomizer=random.Random(30122026 if refresh else 28122026)
def encode(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,default=str)

def digest(value):
    return sha256(encode(value).encode()).hexdigest()

old=set()
for split in ("development","holdout"):
    old.update(r["premises"] for r in map(json.loads,(previous/(split+".jsonl")).read_text().splitlines()))
assert len(old)==800
ignored = {int(j["pk"]) for j in map(json.loads, (previous / "accuracy_real.jsonl").read_text(encoding="utf-8-sig").splitlines())}
ignored.update([10225,10226,11341,1727,11709,5732,8200,2723,672,1455,256,6130,11509,5576,661,1255,
                577,579,5271,1481,1848,11412,109,2663,2763,2653,11427,4701,5329,4151,9011,7380,9050,7463,
                9529,41,8759,7376,4138,4659])
for pair in DuplicatePair.objects.values_list("first_id","second_id"):
    ignored.update(pair)

def plain(text):
    return " ".join(re.findall("[а-яa-z0-9]+",str(text or "").lower().replace("ё","е")))


ignored.update([8483,8484,9360,950,355,10190,9390,8501,9224,11333,8454,9847,11562,11184,10942,283])
ignored.update(old)
if refresh:
    # Replace the entire previous blind panel without inspecting its labels or results.
    prior_ids=set()
    for split in ("development","holdout"):
        prior_ids.update(row["premises"] for row in map(json.loads,(prior/(split+".jsonl")).read_text().splitlines()))
    assert len(prior_ids)==800
    ignored.update(prior_ids)
    ignored.update([9412,10155,9272,9868,1568,1569,3651,6648,82,10624,2888,10439])
# Optional re-freeze after changes to extraction or duplicate detection.
# Never move a prior blind example to development, or disclose any individual label.
stable=Path("/preserve")
kept={"development":[],"holdout":[]}
retired=set()
if stable.is_dir():
    assert refresh
    ignored.update([1851,11735,6731,6053,614,10505,11309,10259,11262,8793,10654,146,10573,
                    9237,2809,5793,1335,11463,960,1505,5938,2189,2967,4652,5569,7315])
    ignored.update([577,579,1848,4105,5657,9271,9620,3412,10892,9610,6346,6347,6348,10773])
    for split in kept:
        prior_rows=list(map(json.loads,(stable/(split+".jsonl")).read_text().splitlines()))
        assert len(prior_rows)==400
        objects=ListingPublication.objects.filter(active=True).select_related("premises").in_bulk(
            [r["publication"] for r in prior_rows])
        for row in prior_rows:
            pid=row["premises"]
            pub=objects[row["publication"]]
            assert pub.premises_id==pid and pub.version==row["publication_version"]
            if pid not in ignored:
                row.update(snapshot_sha256=digest(pub.snapshot),premises_version=pub.premises.version)
                kept[split].append(row)
            else:
                retired.add(pid)
            ignored.add(pid)
    print("Retired candidates or exposed controls",len(retired))


def building(city,label):
    return key_string(address_key(city,label))

def fragments(text):
    words=re.sub("[0-9]+","#",text).split()
    return {" ".join(words[i:i+5]) for i in range(len(words)-4)}

index=defaultdict(list)
saved={}
def reserve(key,pieces):
    saved[key]=len(pieces)
    for fragment in pieces:
        index[fragment].append(key)

places={building(*row) for row in Premises.objects.filter(pk__in=ignored).values_list("city","label")}
for pk,s in ListingPublication.objects.filter(premises_id__in=ignored).values_list("pk","snapshot").iterator():
    pieces=fragments(plain(s.get("description")))
    if len(pieces)>=10:
        reserve(-pk,pieces)
pool=[]
cards=Premises.objects.filter(agency_id=1,is_demo=False,merged_into=None).exclude(pk__in=ignored)
meta={p.pk:(building(p.city,p.label),p.version) for p in cards.only("city","label","version")}
sources=ListingPublication.objects.filter(active=True,premises__in=cards).order_by("pk")
for pid,pk,s in sources.values_list("premises_id","pk","snapshot").iterator():
    text=plain(s.get("description"))
    address=meta[pid][0]
    if len(text)<90 or not address or address in places:
        continue
    shingles=fragments(text)
    if len(shingles)<10:
        continue
    facts=s.get("structured_facts",{})
    size=float((facts.get("area_sqm") or {}).get("value") or 0)
    price=float(s.get("price") or 0)
    depth=sum(bool(re.search(rx,text)) for rx in ["квт|мощност","вход|доступ","отоплен|коммун","вода|водоснаб","канализац","разгруз|ворота","вентиляц"])
    content=digest(s)
    pool.append((pid,pk,address,shingles,size,price,depth,content))
randomizer.shuffle(pool)
profiles=ClientRequest.objects.filter(agency_id=1,pk__in=[44,6,33,7,8,34,35,43,39,36,10,11,41,37,13,38,16,14,40,42])
assert set(profiles.values_list("business_format",flat=True))==set(FORMATS)
used=set()

parts={"development":[],"holdout":[]}
for req in profiles.order_by("pk"):
    lo,hi,_=area_bounds(active_requirements(req),settings_for(req))
    def band(row):
        _,_,_,_,area,price,depth,_=row
        within=area and price and (not lo or area>=lo) and (not hi or area<=hi) and (not req.budget or price<=req.budget)
        if within:
            return "detailed" if depth>=2 else "partial"
        return "other"
    for split in parts:
        previous_rows=[r for r in kept[split] if r["profile"]==req.pk]
        parts[split].extend(previous_rows)
        targets=(("replacement",20-len(previous_rows)),) if stable.is_dir() else (("detailed",10),("partial",6),("other",4))
        for name,n in targets:
            if not n:
                continue
            selected=0
            for row in sorted(pool,key=lambda item:band(item)!=name):
                pid,pk,address,shingles,area,price,depth,content=row
                if pid in used or address in places:
                    continue
                hits=Counter(other for key in shingles for other in index[key])
                if any(2*common>=min(len(shingles),saved[other]) for other,common in hits.items()):
                    continue
                used.add(pid)
                places.add(address)
                reserve(pid,shingles)
                parts[split].append(dict(profile=req.pk,version=req.version,format=req.business_format,
                    premises=pid,publication=pk,demo_requirements=req.is_demo,
                    building_hash=digest(address),premises_version=meta[pid][1],snapshot_sha256=content,band=band(row)))
                selected+=1
                if selected==n:
                    break
            assert selected==n
for split,rows in parts.items():
    randomizer.shuffle(rows)
    assert len(rows)==400 and set(Counter(r["format"] for r in rows).values())=={20}
    profiles_by_id={}
    frozen=[]
    publications=ListingPublication.objects.in_bulk([r["publication"] for r in rows])
    for row in rows:
        profile=row["profile"]
        if profile not in profiles_by_id:
            obj=profiles.get(pk=profile)
            prof=profiles.filter(pk=profile).values("version","business_format","business_answers","financial_plan",
                                                   "districts","city","geography","budget","start_budget","is_demo").get()
            prof["requirements"]=list(obj.requirements.order_by("pk").values())
            profiles_by_id[profile]=prof
        data=profiles_by_id[profile]
        pub=publications[row["publication"]]
        assert digest(pub.snapshot)==row["snapshot_sha256"] and data["version"]==row["version"]
        row.update(publication_version=pub.version,requirements_sha256=digest(data),method=RULES_VERSION)
        frozen.append(dict(source=pub.snapshot,profile=data,premises_version=row["premises_version"]))
    assert len({r["building_hash"] for r in rows})==400
    print(split,"demo requirements",sum(r["demo_requirements"] for r in rows))
    with (root/(split+"-frozen.jsonl")).open("x") as file:
        for f in frozen:
            file.write(encode(f)+"\n")
    out=""
    for i,row in enumerate(rows,1):
        row["case"]=f"{split[0]}{i:03}"
        out+=json.dumps(row,ensure_ascii=False,sort_keys=True)+"\n"
    with (root/(split+".jsonl")).open("x",encoding="utf-8") as manifest:
        manifest.write(out)
    (root/(split+"-labels.csv")).write_text("case,decision,unknown,breach,relevance,evidence,reviewer\n"+
        "".join(r["case"]+",,,,,,\n" for r in rows),encoding="utf-8-sig")
    print(split,len(rows),Counter(r["band"] for r in rows),sha256(out.encode()).hexdigest())


assert not used.intersection(ignored)
assert len({r["building_hash"] for rows in parts.values() for r in rows})==800
print("verified",sum(map(len,parts.values())),"distinct address keys and premises")
