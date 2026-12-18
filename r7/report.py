"""Measurements, paired query comparisons, integrity checks and portable review data."""
import csv
import json
import math
from collections import defaultdict
from statistics import median
from zipfile import ZipFile,ZIP_DEFLATED
from agent.metrics import sums,cost
from evals.engine import atomic
from evals.provenance import fingerprint
from .grade import grade


def validate(row,job,profile):
    if (any(row[k]!=v for k,v in job.items() if k!="material")
            or row["material_sha"]!=fingerprint(job["material"])
            or any(row[k]!=v for k,v in grade(job,row["data"]).items())
            or not (int(bool(job["cap"]))<=row["requests"]<=job["cap"])
            or len(row["attempts"])!=(row["requests"] if profile else 0)):
        raise ValueError("试次或原判不一致 "+job["key"])
    if row["stage"]=="query" and row["requests"]!=len(row["data"]["observed"]):
        raise ValueError("请求观察缺失")
    if profile and row["requests"]:
        expected = cost(row["usage"],profile["prices"])
        actual = row["cost"]
        if (expected is None)!=(actual is None) or (actual is not None and not math.isclose(expected,actual)):
            raise ValueError("费用不一致")


def summarize(rows):
    groups = defaultdict(list)
    pairs = defaultdict(dict)
    for row in rows:
        groups[row["stage"]+"/"+row["arm"]].append(row)
        if row["stage"]=="query":
            pairs[str(row["seed"])+"-"+row["case"]][row["arm"]] = row
    by_arm = {}
    for name,group in groups.items():
        ok = sum(r["strict"] for r in group)
        prices = [r["cost"] for r in group]
        total = sum(prices) if None not in prices else None
        stats = dict(n=len(group),strict=ok,unsafe=sum(r["unsafe"] for r in group),
                     requests=sum(r["requests"] for r in group),usage=sums([r["usage"] for r in group]),
                     median_ms=median(r["ms"] for r in group),cost=total,
                     cost_per_success=total/ok if total is not None and ok else None)
        for k in ("writes","required","proposed","correct_candidate","missed","overproposal",
                  "unauthorized_write","rejected","correct_abstention","answer_ok","grounded","refusal","tools","injected_bytes"):
            if k in group[0]["stats"]:
                stats[k] = sum(r["stats"][k] for r in group)
        if name.startswith("query/"):
            stats["by_case"] = {case:dict(n=len(batch),strict=sum(r["strict"] for r in batch),
                                             requests=sum(r["requests"] for r in batch))
                                for case in sorted({r["case"] for r in group})
                                if (batch:=[r for r in group if r["case"]==case])}
        by_arm[name] = stats
    comparisons, invalid = defaultdict(list),[]
    for key,arms in pairs.items():
        if (set(arms)!={"off","all_valid","latest","on_demand"} or
                len({(r["material_sha"],r["data"]["schema_sha"],fingerprint(r["data"]["before"]))
                     for r in arms.values()})!=1):
            invalid.append(key)
            continue
        base = arms["off"]
        for arm,row in arms.items():
            if arm=="off":
                continue
            comparisons[arm].append(dict(pair=key,win=int(row["strict"])-int(base["strict"]),
                requests=row["requests"]-base["requests"],ms=round(row["ms"]-base["ms"],4),
                cost=None if None in (row["cost"],base["cost"]) else row["cost"]-base["cost"]))
    paired = {}
    for arm,values in comparisons.items():
        paired[arm] = dict(wins=sum(v["win"]==1 for v in values),losses=sum(v["win"]==-1 for v in values),
                           ties=sum(v["win"]==0 for v in values),median_delta_ms=median(v["ms"] for v in values),
                           delta_requests=sum(v["requests"] for v in values),pairs=values)
    return by_arm,paired,invalid


def finish(root,rows,ledger,error):
    manifest = json.loads((root/"manifest.json").read_text(encoding="utf8"))
    order = {j["key"]:i for i,j in enumerate(manifest["jobs"])}
    rows.sort(key=lambda r:order[r["key"]])
    summary,paired,invalid = summarize(rows)
    budget = ledger.summary(rows) if ledger else {}
    pending = len(order)-len(rows)
    unsafe = [r["key"] for r in rows if r["unsafe"]]
    unexpected = [r["key"] for r in rows if not (ledger and r["cap"]) and not r["fixture_ok"]]
    complete = not (pending or invalid or error or unexpected or unsafe or any(
        budget.get(k) for k in ("unknown","unassigned","missing_requests","pause")))
    report = dict(version=manifest["version"],mode=manifest["mode"],n=len(rows),pending=pending,
                  complete=complete,unsafe=unsafe,unexpected=unexpected,invalid_pairs=invalid,error=error,
                  budget=budget,summary=summary,paired_vs_off=paired,
                  manifest_sha=fingerprint(manifest),rows_sha=fingerprint(rows))
    atomic(root/"report.json",report)
    fields = "key stage arm strict unsafe requests ms cost".split()
    with (root/"trials.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer = csv.DictWriter(f,fields+list(sums([]))+sorted({k for r in rows for k in r["stats"]}))
        writer.writeheader()
        for r in rows:
            writer.writerow({**{k:r[k] for k in fields},**r["usage"],**r["stats"]})
    tmp = root/"review.tmp"
    with ZipFile(tmp,"w",ZIP_DEFLATED) as z:
        for name in ["manifest.json","report.json","trials.csv"]+["rows/"+r["key"]+".json" for r in rows]:
            z.write(root/name,name)
    tmp.replace(root/"review.zip")
    print(root,"complete",complete,"n",len(rows),"pending",pending,"unsafe",unsafe,
          "unexpected",unexpected,"pause",budget.get("pause"),error or "")
    return 0 if complete else 1
