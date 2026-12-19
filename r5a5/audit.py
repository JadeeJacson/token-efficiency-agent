"""Paired comparisons using complete blocks only, with an explicit exclusion list."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import statistics
from zipfile import ZipFile

from evals.engine import atomic
from evals.provenance import fingerprint
from r5a.measure import summarize
from . import VERSION
from .suite import plan


def totals(rows):
    steps = [e for r in rows for e in r["diagnostics"]["steps"]]
    finds = [e for e in steps if e["first_hit"] is not None]
    passed = sum(r["passed"] for r in rows)
    price = sum(r["cost"] for r in rows)
    return dict(trials=len(rows), passed=passed, cost=price, per_success=price/passed if passed else None,
                requests=sum(r["requests"] for r in rows),
                input=sum(r["tokens"]["input"] for r in rows), cached=sum(r["tokens"]["cached"] for r in rows),
                output=sum(r["tokens"]["output"] for r in rows),
                invalid_recovery=sum(r["diagnostics"]["invalid_recovery"] for r in rows),
                invalid_invoke=sum(r["diagnostics"]["invalid_invoke"] for r in rows),
                targets=len(steps), searches=len(finds), first_hits=sum(e["first_hit"] for e in finds),
                correct_calls=sum(e["correct_call"] for e in steps),
                wrong_copy=sum(e["correct_call"] and not e["answer_ok"] for e in steps),
                shadow_gains=sum(e["joined_hit"] and not e["raw_hit"] for e in finds),
                shadow_losses=sum(e["raw_hit"] and not e["joined_hit"] for e in finds))


def analysis(jobs, rows, interrupted):
    blocks = defaultdict(list)
    for j in jobs:
        blocks[j["task_id"], j["repeat"]].append(j)
    index = {r["key"]: r for r in rows}
    if len(index) != len(rows) or len({j["key"] for j in jobs}) != len(jobs):
        raise ValueError("重复试次，请勿将 all 和 first/rest 合并")
    clean, excluded = [], []
    for (tid, rep), group in sorted(blocks.items()):
        reasons = {}
        for j in group:
            k = j["key"]
            r = index.get(k)
            if not r:
                reasons[k] = "pending"
            elif k in interrupted:
                reasons[k] = "interrupted"
            elif r["status"] != "measured":
                reasons[k] = r["status"]
            elif r["cost"] is None or r["tokens"]["cached"] is None:
                reasons[k] = "missing_usage"
        if reasons:
            excluded.append(dict(task_id=tid, repeat=rep, reasons=reasons))
            continue
        valid = [index[j["key"]] for j in group]
        if len({r["task_sha"] for r in valid}) != 1:
            raise ValueError("题目指纹不一致")
        clean.extend(valid)
    summary, pairs = summarize(clean)
    groups = defaultdict(list)
    for r in clean:
        for scope in ("all", str(r["scale"]), r["case"]):
            groups[scope, r["arm"]].append(r)
    contrasts = []
    for (scope, arm), items in sorted(groups.items()):
        reference = items[0]["reference"]
        if arm != reference:
            contrasts.append(contrast(scope, arm, items, reference, groups[scope, reference]))
        others = {"gate_hint": ("gate", "hint"), "joined": ("model",)}
        for other in others.get(arm, ()):
            if other != reference and (scope, other) in groups:
                contrasts.append(contrast(scope, arm, items, other, groups[scope, other]))
    return dict(summary=summary, pairs=pairs, contrasts=contrasts, excluded=excluded, included=len(clean))


def contrast(scope, arm, items, reference, controls):
    if [(x["task_id"], x["repeat"]) for x in items] != [(x["task_id"], x["repeat"]) for x in controls]:
        raise ValueError("配对键不匹配")
    base, test = totals(controls), totals(items)
    diffs = [int(t["passed"])-int(b["passed"]) for t, b in zip(items, controls)]
    by_seed = defaultdict(list)
    for r, delta in zip(items, diffs):
        by_seed[r["seed"]].append(delta)
    return dict(scope=scope, arm=arm, reference=reference, candidate=test, baseline=base,
                pairs=len(items), inputs=len({r["task_id"] for r in items}),
                wins=diffs.count(1), losses=diffs.count(-1),
                delta_pp=100*statistics.mean(diffs),
                seed_delta_pp={str(s): 100*statistics.mean(v) for s, v in by_seed.items()},
                saved_pct=100*(1-test["cost"]/base["cost"]) if base["cost"] else None,
                median_delta_ms=statistics.median(t["ms"]-b["ms"] for t,b in zip(items, controls)))


def collect(paths):
    signature, rows, jobs, bad = None, [], [], set()
    for path in paths:
        with ZipFile(path/"review.zip" if path.is_dir() else path) as z:
            m = json.loads(z.read("manifest.json"))
            report = json.loads(z.read("report.json"))
            sig = {k:m[k] for k in ("version", "stage", "mode", "profile", "implementation", "order_seed",
                                    "max_tokens", "window", "headroom", "repeats")}
            if m["version"] != VERSION or m["mode"] != "live" or signature and signature != sig:
                raise ValueError("请提供同一阶段、版本和模型配置的 R5A.5 实测")
            signature = sig
            scheduled, tasks = plan(m["stage"], m["part"], m["order_seed"], m["sizes"] or None, m["repeats"])
            if scheduled != m["jobs"] or fingerprint(tasks) != m["suite_sha"]:
                raise ValueError("当前题单与归档不一致")
            jobs.extend(scheduled)
            budget = report["budget"]
            bad.update(budget["interrupted_jobs"])
            for j in scheduled:
                path_in_zip = "rows/" + fingerprint(j["key"]) + ".json"
                if path_in_zip not in z.namelist():
                    if j["key"] not in report["pending"]:
                        raise ValueError("结果行缺失")
                    continue
                r = json.loads(z.read(path_in_zip))
                if (any(r.get(k) != v for k,v in j.items()) or r["task_sha"] != fingerprint(tasks[j["task_id"]])
                        or r["status"] == "measured" and r["passed"] != all(r["checks"].values())):
                    raise ValueError("试次或判分不一致")
                if set(r["attempts"]) & set(budget["unknown"]):
                    bad.add(r["key"])
                rows.append(r)
    return dict(signature=signature, scheduled=len(jobs), **analysis(jobs, rows, bad))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    data = collect(args.paths)
    args.out.mkdir(parents=True, exist_ok=False)
    atomic(args.out/"analysis.json", data)
    print("纳入试次", data["included"], "排除组数", len(data["excluded"]), args.out)

