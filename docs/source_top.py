"""Check eligibility on 8010 for all current TOP IDs, including synthetic QA profiles."""
import json, os
from collections import Counter
from django.conf import settings
from django.db import connection
from leasefit.models import ClientRequest, Premises
from leasefit.services import RULES_VERSION, active_requirements, rank_premises
from leasefit.recommendations import recommend_catalog_premises

assert settings.UX_PREVIEW and connection.settings_dict["NAME"]=="leasefit_ux"
assert RULES_VERSION=="p0-5.7"
totals=Counter()
objects=set()
for pk,ids in json.loads(os.environ["TOP_IDS"]).items():
    if not ids:
        continue
    req=ClientRequest.objects.get(pk=pk)
    rules=list(active_requirements(req))
    selected=rank_premises(req,requirements=rules)[0]
    rows,_=recommend_catalog_premises(req,Premises.objects.filter(pk__in=ids,agency=req.agency),
                                      rules,{}, {r["p"].pk:r for r in selected})
    assert set(ids)=={r["p"].pk for r in rows}
    for row in rows:
        p=row["p"]
        objects.add(p.pk)
        costs=row["economics"]
        totals["positions"]+=1
        totals["all_conflict_flags"]+=bool(p.listing_conflicts)
        totals["rounding"]+=bool(p.pricing.get("areas",{}).get("rounding"))
        totals["has_restrictions"]+=bool(p.pricing.get("restrictions"))
        assert row["catalog_group"] in ("recommended","provisional")
        assert row["score"] is not None and not costs["rent_conflict"]
        assert not any(v["mode"]=="conflict" for v in costs["tax_terms"].values())
        assert not any(v["state"]=="conflict" for v in costs["expenses"])
        assert not any(x["priority"]=="required" and x["status"]!="pass" for x in row["rows"])
        assert not p.pricing.get("subject") and not p.pricing.get("short_term")
        assert not costs["schedule_question"]
print("TOP checked",len(objects),dict(totals))
