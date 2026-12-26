"""Compare MEASURE JSONL lines from manage.py test leasefit.accuracy_benchmark."""
import json
import math
import sys
from collections import defaultdict
from itertools import combinations


def load(path):
    with open(path,encoding="utf-8-sig") as f:
        rows=[json.loads(line.split("MEASURE ")[-1]) for line in f if "MEASURE " in line or line.startswith("{")]
    assert len(rows)==len({(r["segment"],r["index"]) for r in rows})==500
    return rows


def grade(g):
    return {"recommended":2,"provisional":1}.get(g,0)


def pct(a,b):
    return f"{100*a/b:.2f}%" if b else "—"


def order(r, adaptive=False):
    key=r["order"]
    # In the second release the review queue has its own sort sub-key.
    review=tuple(key[1]) if len(key)==9 else ()
    if len(key)==9:
        key=key[:1]+key[2:]
    score=key[2]
    if adaptive and r.get("factors") and r["score"] is not None:
        weights={"office":[45,25,20,10], "pickup":[30,30,25,15],
                 "shop":[30,25,25,20],"warehouse":[25,30,35,10]}.get(r["segment"],[25,25,40,10])
        score=-int(.5+sum(w*float(r["factors"][k]) for k,w in zip("BATW",weights)))
    return key[0],(review,key[1]),score,float(key[3]),float(key[4]),key[-2],key[-1]


def metrics(rows,adaptive=False):
    groups=defaultdict(list)
    for r in rows:
        groups[r["segment"],r["index"]//10].append(r)
    tp=shown=found=eligible=hit=pairs=duplicates=tied=0
    dcg=0
    def gain(grades):
        return sum((2**g-1)/math.log2(i+2) for i,g in enumerate(grades[:5]))
    for offers in groups.values():
        assert len(offers)==10
        offers.sort(key=lambda r:order(r,adaptive))
        expected=[grade(r["expected"]) for r in offers]
        top=[r for r in offers if grade(r["group"])][:5]
        duplicates+=len(top)-len({r["index"] for r in top})
        shown+=len(top)
        tp+=sum(bool(grade(r["expected"])) for r in top)
        eligible+=sum(bool(x) for x in expected)
        found+=sum(bool(grade(r["group"]) and grade(r["expected"])) for r in offers)
        dcg+=gain([grade(r["expected"]) for r in top])/gain(sorted(expected,reverse=True))
        for a,b in combinations(offers,2):
            x,y=grade(a["expected"]),grade(b["expected"])
            if x!=y:
                pairs+=1
                hit+=x>y
            if grade(a["group"]) and a["group"]==b["group"]:
                tied+=order(a,adaptive)[2]==order(b,adaptive)[2]
    unknown=[r for r in rows if r["question"]]
    correct=sum(r["group"] in ("clarify","prospect") and
                ("power_kw" if r["question"]=="conflict" else r["question"]) in r["issues"] for r in unknown)
    prospects=[r for r in rows if r["expected"]=="prospect"]
    rejected=[r for r in rows if grade(r["expected"]) and r["group"]=="excluded"]
    violations=[sum(bool(grade(r["group"])) and r["index"]%10==k for r in rows) for k in (3,4,5)]
    omitted=sum(bool(grade(r["expected"])) and not grade(r["group"]) for r in rows)
    lost=sum(len(r["issues"]) for r in rows if grade(r["expected"]))
    return [len(rows),f"{tp}/{shown}",pct(tp,shown),f"{found}/{eligible}",pct(found,eligible),
            "/".join(map(str,violations)),duplicates,len(rejected),pct(hit,pairs),f"{dcg/len(groups):.4f}",
            pct(correct,len(unknown)),sum(bool(grade(r["group"])) for r in unknown),
            f"{sum(r['group']=='prospect' for r in prospects)}/{len(prospects)}",
            sum(r["group"]==r["expected"] for r in rows),tied,omitted,lost]


if __name__=="__main__":
    old,new=map(load,sys.argv[1:3])
    assert [(r["segment"],r["index"],r["expected"],r["holdout"],r["size"],r["price"]) for r in old]==[
        (r["segment"],r["index"],r["expected"],r["holdout"],r["size"],r["price"]) for r in new]
    print("| Срез | Метод | N | Верно в ТОП | P@5 | Найдено | Recall | Бюджет/м²/кВт | Повторы | Ложный отказ | Пары | NDCG@5 | Пробелы | Ложное подтверждение | Перспективные | Группа верна | Равный балл | Упущено | Пропуски условий |")
    print("|"+"---|"*19)
    for name in ["Все","Отложено",*sorted({r["segment"] for r in new})]:
        for label,rows in [("5.2",old),("5.3.2",new),("Опыт",new)]:
            chosen=[r for r in rows if name=="Все" or name==r["segment"] or name=="Отложено" and r["holdout"]]
            print("|"+"|".join(map(str,[name,label,*metrics(chosen,label=="Опыт")]))+"|")
