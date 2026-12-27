"""Verify frozen inputs against 8010. Never run selection or print individual cases."""
import json
from collections import Counter
from hashlib import sha256
from pathlib import Path

from django.conf import settings
from django.db import connection
from leasefit.business import FORMATS
from leasefit.location_address import address_key, key_string
from leasefit.models import ClientRequest, DuplicatePair, ListingPublication
from leasefit.services import RULES_VERSION

assert settings.UX_PREVIEW and connection.settings_dict["NAME"]=="leasefit_ux"
root=Path("/audit")


def digest(value):
    raw=json.dumps(value,ensure_ascii=False,sort_keys=True,default=str)
    return sha256(raw.encode()).hexdigest()


def read(name):
    with (root/name).open(encoding="utf-8-sig") as stream:
        return [json.loads(line) for line in stream]


known={pk for pair in DuplicatePair.objects.values_list("first_id","second_id") for pk in pair}
for part in ("development","holdout"):
    known.update(r["premises"] for r in read("previous/"+part+".jsonl"))
known.update(int(r["pk"]) for r in read("previous/accuracy_real.jsonl"))
prior_keys=set()
if (root/"prior").is_dir():
    for part in ("development","holdout"):
        for previous in read("prior/"+part+".jsonl"):
            known.add(previous["premises"])
            prior_keys.add(previous["building_hash"])
    assert len(prior_keys)==800
buildings=set()
used=set()
profiles={}
for part in ("development","holdout"):
    manifest=read("current/"+part+".jsonl")
    frozen=read("current/"+part+"-frozen.jsonl")
    assert len(manifest)==len(frozen)==400
    assert Counter(r["format"] for r in manifest)==Counter({code:20 for code in FORMATS})
    publications=ListingPublication.objects.filter(active=True).select_related("premises").in_bulk(
        [r["publication"] for r in manifest])
    for row,case in zip(manifest,frozen):
        pid=row["profile"]
        if pid not in profiles:
            item=ClientRequest.objects.get(pk=pid)
            profiles[pid]=ClientRequest.objects.filter(pk=pid).values(
                "version","business_format","business_answers","financial_plan","districts",
                "city","geography","budget","start_budget","is_demo").get()
            profiles[pid]["requirements"]=list(item.requirements.order_by("pk").values())
        assert row["method"]==RULES_VERSION
        assert row["requirements_sha256"]==digest(case["profile"])==digest(profiles[pid])
        assert row["demo_requirements"]==profiles[pid]["is_demo"]
        pub=publications[row["publication"]]
        p=pub.premises
        assert pub.version==row["publication_version"] and p.version==row["premises_version"]
        assert p.pk==row["premises"] and not p.is_demo and not p.merged_into_id
        assert row["snapshot_sha256"]==digest(case["source"])==digest(pub.snapshot)
        key=key_string(address_key(p.city,p.label))
        assert key and digest(key)==row["building_hash"] and key not in buildings
        assert row["building_hash"] not in prior_keys
        assert p.pk not in known and p.pk not in used
        buildings.add(key)
        used.add(p.pk)
print(RULES_VERSION,len(used),len(buildings),"verified on 8010")
