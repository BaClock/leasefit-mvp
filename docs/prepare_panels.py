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

assert connection.settings_dict["NAME"] == "review27"
root = Path("/audit")
randomizer = random.Random(27122026)
ignored = {int(j["pk"]) for j in map(json.loads, (root / "accuracy_real.jsonl").read_text(encoding="utf-8-sig").splitlines())}
ignored.update([10225,10226,11341,1727,11709,5732,8200,2723,672,1455,256,6130,11509,5576,661,1255,
                577,579,5271,1481,1848,11412,109,2663,2763,2653,11427,4701,5329,4151,9011,7380,9050,7463,
                9529,41,8759,7376,4138,4659])
for pair in DuplicatePair.objects.values_list("first_id","second_id"):
    ignored.update(pair)

def plain(text):
    return " ".join(re.findall("[а-яa-z0-9]+",str(text or "").lower().replace("ё","е")))

pool = []
cards = Premises.objects.filter(agency_id=1, is_demo=False, merged_into=None).exclude(pk__in=ignored)
sources = ListingPublication.objects.filter(active=True,premises__in=cards).order_by("pk")
for pid,pk,s in sources.values_list("premises_id","pk","snapshot").iterator():
    text = plain(s.get("description"))
    address = plain(s.get("address"))
    if len(text)<90 or len(address)<6 or not re.search("[0-9]",address):
        continue
    words=re.sub("[0-9]+","#",text).split()
    shingles={" ".join(words[i:i+5]) for i in range(len(words)-4)}
    facts=s.get("structured_facts",{})
    size=float((facts.get("area_sqm") or {}).get("value") or 0)
    price=float(s.get("price") or 0)
    depth=sum(bool(re.search(rx,text)) for rx in ["квт|мощност","вход|доступ","отоплен|коммун","вода|водоснаб","канализац","разгруз|ворота","вентиляц"])
    content=sha256(json.dumps(s,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    pool.append((pid,pk,address,shingles,size,price,depth,content))
randomizer.shuffle(pool)
profiles=ClientRequest.objects.filter(agency_id=1,pk__in=[44,6,33,7,8,34,35,43,39,36,10,11,41,37,13,38,16,14,40,42])
assert set(profiles.values_list("business_format",flat=True))==set(FORMATS)
used=set()
places=set()
index=defaultdict(list)
saved={}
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
        for name,n in (("detailed",10),("partial",6),("other",4)):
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
                saved[pid]=len(shingles)
                for key in shingles:
                    index[key].append(pid)
                parts[split].append(dict(profile=req.pk,version=req.version,format=req.business_format,
                    premises=pid,publication=pk,snapshot_sha256=content,band=band(row)))
                selected+=1
                if selected==n:
                    break
            assert selected==n
for split,rows in parts.items():
    randomizer.shuffle(rows)
    assert len(rows)==400 and set(Counter(r["format"] for r in rows).values())=={20}
    out=""
    for i,row in enumerate(rows,1):
        row["case"]=f"{split[0]}{i:03}"
        out+=json.dumps(row,ensure_ascii=False,sort_keys=True)+"\n"
    (root/(split+".jsonl")).write_text(out,encoding="utf-8")
    (root/(split+"-labels.csv")).write_text("case,decision,unknown,breach,relevance,evidence,reviewer\n"+
        "".join(r["case"]+",,,,,,\n" for r in rows),encoding="utf-8-sig")
    print(split,len(rows),Counter(r["band"] for r in rows),sha256(out.encode()).hexdigest())
