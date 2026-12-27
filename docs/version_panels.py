"""Pin a new projection without changing membership, source inputs or labels."""
import json
from pathlib import Path
from hashlib import sha256
from django.db import connection
from leasefit.models import ListingPublication

from django.conf import settings
assert settings.UX_PREVIEW and connection.settings_dict["NAME"] in ("proof29","leasefit_ux")
old=Path("/prior")
new=Path("/out")
changed=0

def encode(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True)

def digest(obj):
    return sha256(encode(obj).encode()).hexdigest()

def inputs(snapshot):
    data=dict(snapshot)
    data["pricing"]={k:v for k,v in data["pricing"].items() if k not in ("charges","subject")}
    return data

for part in ("development","holdout"):
    manifest=part+".jsonl"
    frozen=part+"-frozen.jsonl"
    rows=list(map(json.loads,(old/manifest).read_text().rstrip("\n").split("\n")))
    cases=list(map(json.loads,(old/frozen).read_text().rstrip("\n").split("\n")))
    assert len(rows)==len(cases)==400
    pubs=ListingPublication.objects.filter(active=True).select_related("premises").in_bulk(
        [r["publication"] for r in rows])
    for row,case in zip(rows,cases):
        pub=pubs[row["publication"]]
        assert row["publication_version"]==pub.version and row["premises"]==pub.premises_id
        assert row["snapshot_sha256"]==digest(case["source"])
        assert inputs(pub.snapshot)==inputs(case["source"])
        if digest(pub.snapshot)!=row["snapshot_sha256"] or row["premises_version"]!=pub.premises.version:
            changed+=1
        case.update(source=pub.snapshot,premises_version=pub.premises.version)
        row.update(premises_version=pub.premises.version,snapshot_sha256=digest(pub.snapshot))
    for name,records in ((manifest,rows),(frozen,cases)):
        with (new/name).open("x") as out:
            for item in records:
                out.write(encode(item)+"\n")
        print(name,sha256((new/name).read_bytes()).hexdigest())
    labels=part+"-labels.csv"
    with (new/labels).open("xb") as out:
        out.write((old/labels).read_bytes())
print("new projections or versions",changed)
