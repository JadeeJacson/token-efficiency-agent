"""按角色核算、按题配对；报告不完整时不输出比较结论。"""
import csv
from evals import provenance as pv
import math
import random
from collections import Counter, defaultdict
from statistics import mean

from agent.metrics import sums
from .run import atomic


def charge(call, prices):
    rate = prices.get(call["requested"])
    usage = call["tokens"]
    if not rate or any(usage[k] is None for k in ("input", "output")):
        return None
    cold, hit, out = (rate[k] for k in ("input", "cached", "output"))
    if not all(type(x) in (int, float) and math.isfinite(x) and x >= 0 for x in (cold, hit, out)):
        raise ValueError("单价必须为有限非负数")
    cached = usage["cached"]
    if cached is None and cold != hit:
        return None
    if not 0 <= (cached or 0) <= usage["input"]:
        raise ValueError("缓存用量越界")
    return (usage["input"]*cold + (cached or 0)*(hit-cold) + usage["output"]*out)/1_000_000


def describe(rows, prices):
    calls = [c for r in rows for c in r["calls"]]
    costs = [charge(c, prices) for c in calls]
    retries = sum(len(r.get("prior_errors", [])) for r in rows)
    total = sum(costs) if not retries and None not in costs else None
    usage = sums([c["tokens"] for c in calls])
    wins = sum(r["passed"] for r in rows)
    by_id = defaultdict(list)
    diagnostics = defaultdict(list)
    for r in rows:
        by_id[r["id"]].append(r["passed"])
        for k, v in r["diagnostics"].items():
            if v is not None:
                diagnostics[k].append(v)
    roles = defaultdict(list)
    for c in calls:
        roles[c["role"]].append(c)
    return dict(n=len(rows), prior_errors=retries, passed=wins, success=wins/len(rows),
                all_repeats=mean(all(x) for x in by_id.values()),
                any_repeat=mean(any(x) for x in by_id.values()),
                cost=total, cost_per_success=total/wins if total is not None and wins else None,
                mean_ms=mean(r["ms"] for r in rows) if all(r["ms"] is not None for r in rows) else None,
                tokens=usage, cached_fraction=usage["cached"]/usage["input"]
                if usage["input"] and usage["cached"] is not None else None,
                diagnostics={k: dict(mean=mean(v), n=len(v)) for k,v in diagnostics.items()},
                failures=dict(Counter(r["reason"] for r in rows if not r["passed"])),
                roles={k: dict(calls=len(v), tokens=sums([c["tokens"] for c in v]),
                               cost=sum(charge(c, prices) for c in v) if total is not None else None,
                               returned=dict(Counter(c["returned"] or "unknown" for c in v)))
                       for k,v in roles.items()})


def contrast(left, right, blocks):
    # 先合并同题重复，再以共享同一台账的项目为簇重采样。
    def scores(rows):
        values = defaultdict(list)
        for row in rows:
            values[row["id"]].append(row["passed"])
        return {k: mean(v) for k,v in values.items()}
    a, b = scores(left), scores(right)
    groups = defaultdict(list)
    for k in sorted(a):
        groups[blocks[k]].append(b[k]-a[k])
    diffs = [v for values in groups.values() for v in values]
    ci = None
    if len(groups) >= 10:
        rng = random.Random(42)
        units = list(groups.values())
        draws = sorted(100*mean(x for g in rng.choices(units, k=len(units)) for x in g)
                       for _ in range(1000))
        ci = [draws[24], draws[974]]
    return dict(delta_pp=100*mean(diffs), improved=sum(v > 0 for v in diffs),
                regressed=sum(v < 0 for v in diffs), blocks=len(groups), bootstrap95_pp=ci)


def report(root, manifest, rows, prices=None):
    prices = prices or {}
    plan = manifest["jobs"]
    if len(rows) != len(plan) or {r["uid"] for r in rows} != set(plan):
        raise ValueError("缺失或重复结果")
    arms = defaultdict(list)
    flat = []
    for r in sorted(rows, key=lambda r: r["uid"]):
        job = plan[r["uid"]]
        if any(r[k] != job[k] for k in ("id", "arm", "trial")) or r["error"]:
            raise ValueError("结果与实验配置不符或有请求错误")
        arms[r["arm"]].append(r)
        row = {k:r[k] for k in ("arm","id","trial","passed","reason","ms")}
        row.update(pv.flat_versions(manifest))
        row.update(raw="results/" + r["uid"] + ".json", execution_path=" → ".join(c["role"] for c in r["calls"]),
                   group=job["group"], suite_sha=manifest["suite"], max_tokens=manifest["maximum"])
        if r.get("agent"):
            row.update({"agent_" + k: v for k, v in pv.trial_columns(r["agent"], "agent/"+r["uid"]+"/").items()})
        row.update(r["diagnostics"])
        row["first_in_block"] = job["first_in_block"]
        for role in sorted({c["role"] for c in r["calls"]}):
            calls = [c for c in r["calls"] if c["role"] == role]
            prefix = role+"_"
            costs = [charge(c, prices) for c in calls]
            row[prefix+"cost"] = sum(costs) if None not in costs else None
            row[prefix+"ms"] = sum(c["ms"] for c in calls) if calls[0]["ms"] is not None else None
            row[prefix+"calls"] = len(calls)
            row.update({prefix+k:v for k,v in sums([c["tokens"] for c in calls]).items()})
        flat.append(row)
    with (root/"decisions.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for row in flat for k in row)))
        writer.writeheader()
        for row in flat:
            writer.writerow({k: "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                             for k, v in row.items()})
    stats = {}
    for name, group in arms.items():
        s = describe(group, prices)
        s["templates"] = {g: describe([r for r in group if r["group"] == g], prices)
                          for g in sorted({r["group"] for r in group})}
        if manifest["study"] == "cache" and manifest["mode"] == "live":
            for first, key in ((True, "first"), (False, "subsequent")):
                subset = [r for r in group if plan[r["uid"]]["first_in_block"] == first]
                if subset:
                    s[key] = describe(subset, prices)
        if any(len(info["returned"]) > 1 for info in s["roles"].values()):
            raise ValueError("同组同角色出现不同的返回模型，请检查服务路由")
        stats[name] = s
        print(name, f"{s['passed']}/{s['n']}", "Token", s["tokens"]["total"], "费用估算", s["cost"])
    if all(s["cost"] is not None for s in stats.values()):
        for s in stats.values():
            s["pareto"] = not any(t["success"] >= s["success"] and t["cost"] <= s["cost"]
                                  and (t["success"] > s["success"] or t["cost"] < s["cost"])
                                  for t in stats.values())
    paired = {f"{b} minus {a}": contrast(arms[a], arms[b], manifest["blocks"])
              for i,a in enumerate(manifest["arms"]) for b in list(manifest["arms"])[i+1:]}
    result = dict(mode=manifest["mode"], prices=prices, arms=stats, contrasts=paired)
    atomic(root/"summary.json", result)
    return result
