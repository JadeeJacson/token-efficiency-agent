"""Audit complete, matched blocks. Synthetic faults are never pooled with natural rows."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import mean, median
from zipfile import ZipFile

from evals.engine import atomic
from evals.provenance import fingerprint
from . import VERSION
from .suite import plan


def totals(rows):
    n = len(rows)
    wins = sum(r["passed"] for r in rows)
    initial = sum(r["first"]["strict"] for r in rows)
    cost = sum(r["cost"] for r in rows)
    repaired = sum(r["repaired"] for r in rows)
    attempted = sum(r["acted"] and not r["first"]["strict"] for r in rows)
    checks = {k:sum(r["final"]["checks"][k] for r in rows) for k in rows[0]["final"]["checks"]}
    keys = ("sent direct acted regression false_intervention actionable evidence correct_contract failed_intervention returned_wrong "
            "protocol false_file requests extra_requests invalid_calls invalid_reads invalid_refs changes").split()
    return dict(n=n, seeds=len({r["seed"] for r in rows}), first_passed=initial, passed=wins, checks=checks,
                first_failed=n-initial, repaired=repaired, repair_rate=repaired/(n-initial) if n>initial else None,
                attempts_on_failures=attempted, rescued_given_action=repaired/attempted if attempted else None,
                issues=dict(Counter(r["issue"] for r in rows if r["issue"] is not None)),
                repair_cny=sum(r["extra_cost"] or 0 for r in rows),
                cost=cost, per_success=cost/wins if wins else None, median_ms=median(r["ms"] for r in rows),
                decisions=dict(Counter(r["reason"] for r in rows)), labels=dict(Counter(r["contract"] for r in rows)),
                tokens={k:sum(r["tokens"][k] for r in rows) for k in ("input", "cached", "output")},
                **{k:sum(r[k] for r in rows) for k in keys})


def contrast(base, other):
    delta = [int(a["passed"])-int(b["passed"]) for a,b in zip(other, base)]
    costs = [a["cost"]-b["cost"] for a,b in zip(other, base)]
    by_seed = defaultdict(list)
    for r, change in zip(other, delta):
        by_seed[r["seed"]].append(change)
    base_cost = sum(r["cost"] for r in base)
    return dict(reference=base[0]["arm"], arm=other[0]["arm"], pairs=len(delta),
                wins=delta.count(1), losses=delta.count(-1), delta_pp=100*mean(delta),
                seed_delta_pp={str(k):100*mean(v) for k,v in by_seed.items()},
                median_delta_ms=median(a["ms"]-b["ms"] for a,b in zip(other,base)),
                delta_cny=sum(costs), saved_pct=-100*sum(costs)/base_cost if base_cost else None,
                per_net_win=sum(costs)/sum(delta) if sum(delta)>0 else None)


def analysis(jobs, rows, budget):
    index = {r["key"]:r for r in rows}
    if len(index) != len(rows) or len({j["key"] for j in jobs}) != len(jobs):
        raise ValueError("重复试次，不可合并重叠批次")
    blocks, groups = defaultdict(list), defaultdict(lambda:defaultdict(list))
    for j in jobs:
        blocks[j["task_id"], j["repeat"]].append(j)
    excluded, included = [], 0
    for (tid, rep), block in sorted(blocks.items()):
        issues = {}
        for j in block:
            k = j["key"]
            r = index.get(k)
            if r is None:
                issues[k] = "pending"
            elif k in budget["interrupted_jobs"] or set(r["attempts"]) & set(budget["unknown"]):
                issues[k] = "ledger"
            elif r["status"] != "measured":
                issues[k] = r["status"]
            elif r["cost"] is None:
                issues[k] = "missing_cost"
        if issues:
            excluded.append(dict(task=tid, repeat=rep, issues=issues))
            continue
        samples = [index[j["key"]] for j in block]
        if len({r["task_sha"] for r in samples}) != 1:
            raise ValueError("配对题目有差异")
        if block[0]["cohort"] in ("fault", "control"):
            if len({r["first_sha"] for r in samples}) != 1 or not samples[0]["first_sha"]:
                raise ValueError("受控历史不一致")
        included += len(samples)
        for r in samples:
            for scope in ("all", r["case"]):
                groups[r["cohort"], scope][r["arm"]].append(r)
    summary, contrasts, interactions = [], [], []
    for (cohort, scope), arms in sorted(groups.items()):
        for name, items in arms.items():
            summary.append(dict(cohort=cohort, scope=scope, arm=name, **totals(items)))
            ref = items[0]["reference"]
            refs = [ref]
            if name == "both":
                refs += ["gate", "hooks"]
            if name == "typed":
                refs += ["isolated"]
            if name == "isolated":
                refs += ["raw"]
            if name == "hybrid":
                refs += ["guarded"]
            for b in refs:
                if name != b:
                    contrasts.append(dict(cohort=cohort, scope=scope, **contrast(arms[b], items)))
        if "both" in arms:
            rows4 = list(zip(*(arms[k] for k in ("both", "gate", "hooks", "off"))))
            def interaction(field):
                return mean(a[field]-b[field]-c[field]+d[field] for a,b,c,d in rows4)
            interactions.append(dict(scope=scope, blocks=len(rows4), quality_pp=100*interaction("passed"),
                                     cost_per_trial=interaction("cost"), requests=interaction("requests")))
    return dict(included=included, excluded=excluded, summary=summary, contrasts=contrasts, interactions=interactions)


def collect(paths):
    signature, jobs, rows, incomplete = None, [], [], set()
    for path in paths:
        with ZipFile(path/"review.zip" if path.is_dir() else path) as archive:
            m = json.loads(archive.read("manifest.json"))
            report = json.loads(archive.read("report.json"))
            sig = {k:m[k] for k in ("version", "stage", "mode", "profiles", "implementation", "policy",
                                   "repeats", "order_seed", "window", "max_tokens", "headroom")}
            if sig["mode"] != "live" or sig["version"] != VERSION or signature and signature != sig:
                raise ValueError("只能合并同组、同实现、同配置的 R5B.5 实测")
            signature = sig
            expected, tasks = plan(m["stage"], m["part"], m["repeats"], m["order_seed"], m["policy"])
            if expected != m["jobs"] or fingerprint(tasks) != m["suite_sha"]:
                raise ValueError("题库或顺序漂移")
            jobs.extend(expected)
            budget = report["budget"]
            incomplete.update(budget["interrupted_jobs"])
            for j in expected:
                k = j["key"]
                if k in report["pending"]:
                    continue
                r = json.loads(archive.read("rows/"+fingerprint(k)+".json"))
                if any(r.get(f) != v for f,v in j.items()) or fingerprint(tasks[j["task_id"]]) != r["task_sha"]:
                    raise ValueError("试次清单不符 " + k)
                for state in (r["first"], r["final"]):
                    if state["strict"] != all(state["checks"].values()):
                        raise ValueError("判分不一致 " + k)
                if r["status"] == "measured" and r["passed"] != r["final"]["strict"]:
                    raise ValueError("严格分不一致 " + k)
                if set(r["attempts"]) & set(budget["unknown"]):
                    incomplete.add(k)
                rows.append(r)
    return dict(signature=signature, planned=len(jobs),
                **analysis(jobs, rows, dict(interrupted_jobs=incomplete, unknown=[])))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    result = collect(args.paths)
    args.out.mkdir(parents=True, exist_ok=False)
    atomic(args.out/"analysis.json", result)
    print("有效试次", result["included"], "排除组数", len(result["excluded"]), args.out)

