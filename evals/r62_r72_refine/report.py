"""Regrade saved trials and compare only complete, equivalent strategy pairs."""
import csv
import math
from collections import defaultdict
from statistics import median
from zipfile import ZIP_DEFLATED, ZipFile

from agent.metrics import cost, sums
from evals.engine import atomic
from evals.provenance import fingerprint

from . import memory, recovery


def grader(job):
    return recovery.grade if job["point"]=="R6.2" else memory.grade


def row_grade(job, data):
    return grader(job)(job,data)


def validate(row, job, profile):
    if (any(row[k]!=v for k,v in job.items() if k!="material")
            or row["material_sha"]!=fingerprint(job["material"])
            or any(row[k]!=v for k,v in row_grade(job,row["data"]).items())
            or row["requests"]!=len(row["data"]["observed"])
            or not 0<=row["requests"]<=job["cap"]
            or len(row["attempts"])!=(row["requests"] if profile else 0)):
        raise ValueError("试次或评分不一致 " + job["key"])
    if not row["requests"] and not row["unsafe"]:
        raise ValueError("缺少实际请求或脚本观察 " + job["key"])
    usage = row["usage"]
    if usage["cached"] is not None and (
            type(usage["cached"]) is not int or not 0<=usage["cached"]<=usage["input"]):
        raise ValueError("缓存用量异常")
    if not 0<=row["max_request_upper"]<=120_000:
        raise ValueError("请求预检记录超限")
    if profile and row["requests"]:
        expected = cost(usage,profile["prices"])
        actual = row["cost"]
        uncached=(usage["input"]*profile["prices"]["input"]+usage["output"]*profile["prices"]["output"])/1_000_000
        if not math.isclose(row["uncached_cost"],uncached):
            raise ValueError("无缓存反算费用不一致")
        if (expected is None)!=(actual is None) or (actual is not None and not math.isclose(actual,expected)):
            raise ValueError("费用不一致")


def summary_stats(rows):
    ok = sum(r["strict"] for r in rows)
    known = all(r["cost"] is not None for r in rows)
    total = sum(r["cost"] for r in rows) if known else None
    uncached=sum(r["uncached_cost"] for r in rows) if all(r["uncached_cost"] is not None for r in rows) else None
    use=sums([r["usage"] for r in rows])
    fields = sorted({k for r in rows for k in r["stats"]})
    return dict(n=len(rows),strict=ok,unsafe=sum(r["unsafe"] for r in rows),
                requests=sum(r["requests"] for r in rows),usage=use,
                uncached_cost=uncached,uncached_cost_per_success=uncached/ok if uncached is not None and ok else None,
                cached_fraction=use["cached"]/use["input"] if use["cached"] is not None and use["input"] else None,
                cost=total,cost_per_success=total/ok if total is not None and ok else None,
                median_ms=median(r["ms"] for r in rows), p90_ms=sorted(r["ms"] for r in rows)[math.ceil(.9*len(rows))-1],
                stats={k:sum(r["stats"].get(k,0) for r in rows) for k in fields})


def pair_signature(row):
    data = row["data"]
    return row["material_sha"],data["schema_sha"],data.get("prefix"),fingerprint(data["before"])


def comparisons(jobs,rows):
    planned = defaultdict(set)
    for j in jobs:
        planned[j["pair"]].add(j["arm"])
    present = defaultdict(dict)
    for r in rows:
        present[r["pair"]][r["arm"]] = r
    valid, invalid = {}, []
    for pair, arms in present.items():
        if set(arms)!=planned[pair]:
            continue
        digests = {(r["material_sha"],r["data"]["schema_sha"],r["data"].get("prefix"),
                    fingerprint(r["data"]["before"])) for r in arms.values()}
        if len(digests)!=1 or next(iter(digests))[1] is None:
            invalid.append(pair)
        else:
            valid[pair] = arms
    groups, deltas = defaultdict(list), defaultdict(list)
    for arms in valid.values():
        for arm, row in arms.items():
            for key in ("all","domain","category","case","noise","repeat","variant"):
                name = "all" if key=="all" else f"{key}/{row['strata'][key]}"
                groups[(arm,name)].append(row)
        base = "plain-v2" if "plain-v2" in arms else "off"
        edges = [(base, arm) for arm in arms if arm!=base]
        for control in ("status-split-v2","latest-schema-v2","all-valid","status-action"):
            if control in arms:
                for candidate in ("status-action","policy-guided","routed-schema","latest-schema-v2"):
                    if candidate in arms and candidate!=control:
                        edges.append((control,candidate))
        for left,right in edges:
            a,b = arms[left],arms[right]
            deltas[right+" vs "+left].append(dict(
                pair=a["pair"],strata=a["strata"],base_ok=a["strict"],candidate_ok=b["strict"],
                requests=b["requests"]-a["requests"],ms=round(b["ms"]-a["ms"],4),
                attempt_delta=b["stats"]["disallowed_attempts"]-a["stats"]["disallowed_attempts"],
                cost=None if None in (a["cost"],b["cost"]) else b["cost"]-a["cost"]))
    by_arm = defaultdict(dict)
    for (arm,name),group in sorted(groups.items()):
        by_arm[arm][name] = summary_stats(group)
    pairs = {
        name: dict(wins=sum(p["candidate_ok"] and not p["base_ok"] for p in ds),
                   losses=sum(p["base_ok"] and not p["candidate_ok"] for p in ds),
                   ties=sum(p["base_ok"]==p["candidate_ok"] for p in ds),
                   requests=sum(p["requests"] for p in ds),median_ms=median(p["ms"] for p in ds),
                   pairs=ds)
        for name,ds in deltas.items()
    }
    routes=defaultdict(lambda:defaultdict(int))
    for arms in valid.values():
        for arm,r in arms.items():
            if r["data"].get("route") is not None:
                routes[r["strata"]["category"]][r["data"]["route"]]+=1
    return dict(summary=dict(by_arm),comparisons=pairs,route_matrix={k:dict(v) for k,v in routes.items()},invalid_pairs=invalid,
                complete_pairs=len(valid),pending_pairs=len(planned)-len(valid)-len(invalid))


def write(root,manifest,rows,ledger,error):
    jobs = manifest["jobs"]
    index = {j["key"]:i for i,j in enumerate(jobs)}
    rows.sort(key=lambda r:index[r["key"]])
    stats = comparisons(jobs,rows)
    budget = ledger.summary(rows) if ledger else {}
    pending = len(jobs)-len(rows)
    unsafe = [r["key"] for r in rows if r["unsafe"]]
    unexpected = [r["key"] for r in rows if not r["strict"]] if not ledger else []
    complete = not (pending or unsafe or unexpected or error or stats["invalid_pairs"]
                    or any(budget.get(k) for k in ("pause","unknown","unassigned","missing_requests")))
    report = dict(**stats, complete=complete,n=len(rows),pending=pending,
                  unsafe=unsafe,unexpected=unexpected,error=error,budget=budget,
                  manifest_sha=fingerprint(manifest),rows_sha=fingerprint(rows))
    atomic(root/"report.json",report)
    fields = "key pair arm strict unsafe requests ms cost uncached_cost max_request_upper".split()
    strata = ["case","category","domain","noise","repeat","variant"]
    use = list(sums([]))
    checks = sorted({"check_"+k for r in rows for k in r["checks"]})
    diagnostics = sorted({"stat_"+k for r in rows for k in r["stats"]})
    with (root/"trials.csv").open("w",encoding="utf-8-sig",newline="") as stream:
        writer = csv.DictWriter(stream,fields+strata+use+checks+diagnostics)
        writer.writeheader()
        for r in rows:
            writer.writerow({**{k:r[k] for k in fields},**r["strata"],**r["usage"],
                             **{"check_"+k:v for k,v in r["checks"].items()},
                             **{"stat_"+k:v for k,v in r["stats"].items()}})
    tmp = root/"review.tmp"
    with ZipFile(tmp,"w",ZIP_DEFLATED) as archive:
        for name in ["manifest.json","report.json","trials.csv"]+["rows/"+r["key"]+".json" for r in rows]:
            archive.write(root/name,name)
    tmp.replace(root/"review.zip")
    return report
