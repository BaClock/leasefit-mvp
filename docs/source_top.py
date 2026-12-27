"""Check eligibility on 8010 for all current TOP IDs, including synthetic QA profiles."""
import json, os
from collections import Counter
from django.conf import settings
from django.db import connection
from leasefit.models import ClientRequest, Premises
from leasefit.services import RULES_VERSION, active_requirements, rank_premises
from leasefit.recommendations import recommend_catalog_premises

assert settings.UX_PREVIEW and connection.settings_dict["NAME"]=="leasefit_ux"
assert RULES_VERSION=="p0-5.8"
from leasefit.description_reparse import analyze, card_inputs
from leasefit.tax_terms import combine
from decimal import Decimal
publications=set()
totals=Counter()
objects=set()
# TOP_IDS maps a request ID to its ordered top, optionally accompanied by
# SCORED_IDS containing all [premises ID, score, known, total] audit tuples.
scored=json.loads(os.environ.get("SCORED_IDS","{}"))
for pk,ids in json.loads(os.environ["TOP_IDS"]).items():
    expected={pid:values for pid,*values in scored.get(pk,[])}
    if not ids and not expected:
        continue
    req=ClientRequest.objects.get(pk=pk)
    rules=list(active_requirements(req))
    selected=rank_premises(req,requirements=rules)[0]
    rows,_=recommend_catalog_premises(req,Premises.objects.filter(pk__in=set(ids)|set(expected),agency=req.agency),
                                      rules,{}, {r["p"].pk:r for r in selected})
    assert set(ids)|set(expected)=={r["p"].pk for r in rows}
    for row in rows:
        p=row["p"]
        if expected:
            rating=row["rating"]
            assert expected[p.pk]==[row["score"],rating["known_count"],rating["parameter_count"]]
            assert Decimal(rating["completeness"])==Decimal(rating["known_count"])/rating["parameter_count"]
            weights={"B":35,"A":25,"T":30,"W":10}
            assert weights==rating["weights"]
            estimate=sum(n*Decimal(rating["factors"][k]) for k,n in weights.items())
            # Factors are displayed to .001. Combined with the whole-point
            # rounding of the score this permits at most .55 difference.
            assert abs(estimate-row["score"])<=Decimal(".55")
            totals["scored"]+=1
        if p.pk not in ids:
            continue
        objects.add(p.pk)
        for pub in p.publications.filter(active=True):
            if pub.pk in publications:
                continue
            publications.add(pub.pk)
            snap=pub.snapshot
            fresh=analyze(snap)
            assert card_inputs(fresh)==card_inputs(snap)
            terms=fresh["pricing"]
            assert terms["state"] not in ("conflict","review") or p.commercial_status=="confirmed"
            assert all(x["mode"]!="conflict" for x in combine(terms.get("tax",[])).values())
            if p.commercial_status!="confirmed" and terms.get("monthly") and not terms.get("schedule") and not row["economics"].get("block_choice"):
                assert Decimal(terms["monthly"])==Decimal(row["economics"]["base"])
                totals["base_agrees"]+=1
        totals.update("flag_"+v["key"] for v in p.listing_conflicts)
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
print("TOP checked",len(objects),"active sources",len(publications),dict(totals))
