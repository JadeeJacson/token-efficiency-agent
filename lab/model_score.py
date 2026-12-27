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
    if not rate or any(usage[key] is None for key in ("input", "output")):
        return None
    cold, hit, out = (rate[key] for key in ("input", "cached", "output"))
    if not all(
        type(price) in (int, float) and math.isfinite(price) and price >= 0 for price in (cold, hit, out)
    ):
        raise ValueError("单价必须为有限非负数")
    cached = usage["cached"]
    if cached is None and cold != hit:
        return None
    if not 0 <= (cached or 0) <= usage["input"]:
        raise ValueError("缓存用量越界")
    return (usage["input"] * cold + (cached or 0) * (hit - cold) + usage["output"] * out) / 1_000_000


def describe(rows, prices):
    calls = [call for row in rows for call in row["calls"]]
    costs = [charge(call, prices) for call in calls]
    retries = sum(len(row.get("prior_errors", [])) for row in rows)
    total = sum(costs) if not retries and None not in costs else None
    usage = sums([call["tokens"] for call in calls])
    wins = sum(row["passed"] for row in rows)
    by_id = defaultdict(list)
    diagnostics = defaultdict(list)
    for row in rows:
        by_id[row["id"]].append(row["passed"])
        for key, value in row["diagnostics"].items():
            if value is not None:
                diagnostics[key].append(value)
    roles = defaultdict(list)
    for call in calls:
        roles[call["role"]].append(call)
    return dict(
        n=len(rows),
        prior_errors=retries,
        passed=wins,
        success=wins / len(rows),
        all_repeats=mean(all(item) for item in by_id.values()),
        any_repeat=mean(any(item) for item in by_id.values()),
        cost=total,
        cost_per_success=total / wins if total is not None and wins else None,
        mean_ms=mean(record["ms"] for record in rows)
        if all(record["ms"] is not None for record in rows)
        else None,
        tokens=usage,
        cached_fraction=usage["cached"] / usage["input"]
        if usage["input"] and usage["cached"] is not None
        else None,
        diagnostics={
            field: dict(mean=mean(field_value), n=len(field_value))
            for field, field_value in diagnostics.items()
        },
        failures=dict(Counter(record["reason"] for record in rows if not record["passed"])),
        roles={
            field: dict(
                calls=len(field_value),
                tokens=sums([tool_call["tokens"] for tool_call in field_value]),
                cost=sum(charge(tool_call, prices) for tool_call in field_value)
                if total is not None
                else None,
                returned=dict(Counter(tool_call["returned"] or "unknown" for tool_call in field_value)),
            )
            for field, field_value in roles.items()
        },
    )


def contrast(left, right, blocks):
    # 先合并同题重复，再以共享同一台账的项目为簇重采样。
    def scores(rows):
        values = defaultdict(list)
        for row in rows:
            values[row["id"]].append(row["passed"])
        return {key: mean(value) for key, value in values.items()}

    left_scores, right_scores = scores(left), scores(right)
    groups = defaultdict(list)
    for key in sorted(left_scores):
        groups[blocks[key]].append(right_scores[key] - left_scores[key])
    diffs = [value for values in groups.values() for value in values]
    ci = None
    if len(groups) >= 10:
        rng = random.Random(42)
        units = list(groups.values())
        draws = sorted(
            100 * mean(item for group in rng.choices(units, k=len(units)) for item in group)
            for _ in range(1000)
        )
        ci = [draws[24], draws[974]]
    return dict(
        delta_pp=100 * mean(diffs),
        improved=sum(value > 0 for value in diffs),
        regressed=sum(value < 0 for value in diffs),
        blocks=len(groups),
        bootstrap95_pp=ci,
    )


def report(root, manifest, rows, prices=None):
    prices = prices or {}
    plan = manifest["jobs"]
    if len(rows) != len(plan) or {record["uid"] for record in rows} != set(plan):
        raise ValueError("缺失或重复结果")
    arms = defaultdict(list)
    flat = []
    for record in sorted(rows, key=lambda current_row: current_row["uid"]):
        job = plan[record["uid"]]
        if any(record[field] != job[field] for field in ("id", "arm", "trial")) or record["error"]:
            raise ValueError("结果与实验配置不符或有请求错误")
        arms[record["arm"]].append(record)
        row = {field: record[field] for field in ("arm", "id", "trial", "passed", "reason", "ms")}
        row.update(pv.flat_versions(manifest))
        row.update(
            raw="results/" + record["uid"] + ".json",
            execution_path=" → ".join(call["role"] for call in record["calls"]),
            group=job["group"],
            suite_sha=manifest["suite"],
            max_tokens=manifest["maximum"],
        )
        if record.get("agent"):
            row.update(
                {
                    "agent_" + field: value
                    for field, value in pv.trial_columns(
                        record["agent"], "agent/" + record["uid"] + "/"
                    ).items()
                }
            )
        row.update(record["diagnostics"])
        row["first_in_block"] = job["first_in_block"]
        for role in sorted({call["role"] for call in record["calls"]}):
            calls = [call for call in record["calls"] if call["role"] == role]
            prefix = role + "_"
            costs = [charge(call, prices) for call in calls]
            row[prefix + "cost"] = sum(costs) if None not in costs else None
            row[prefix + "ms"] = sum(call["ms"] for call in calls) if calls[0]["ms"] is not None else None
            row[prefix + "calls"] = len(calls)
            row.update(
                {prefix + field: value for field, value in sums([call["tokens"] for call in calls]).items()}
            )
        flat.append(row)
    with (root / "decisions.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(dict.fromkeys(field for row in flat for field in row))
        )
        writer.writeheader()
        for row in flat:
            writer.writerow(
                {
                    field: "'" + value
                    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@"))
                    else value
                    for field, value in row.items()
                }
            )
    stats = {}
    for name, group in arms.items():
        summary = describe(group, prices)
        summary["templates"] = {
            task_group: describe(
                [current_row for current_row in group if current_row["group"] == task_group], prices
            )
            for task_group in sorted({current_row["group"] for current_row in group})
        }
        if manifest["study"] == "cache" and manifest["mode"] == "live":
            for first, key in ((True, "first"), (False, "subsequent")):
                subset = [
                    current_row
                    for current_row in group
                    if plan[current_row["uid"]]["first_in_block"] == first
                ]
                if subset:
                    summary[key] = describe(subset, prices)
        if any(len(info["returned"]) > 1 for info in summary["roles"].values()):
            raise ValueError("同组同角色出现不同的返回模型，请检查服务路由")
        stats[name] = summary
        print(
            name,
            f"{summary['passed']}/{summary['n']}",
            "Token",
            summary["tokens"]["total"],
            "费用估算",
            summary["cost"],
        )
    if all(step["cost"] is not None for step in stats.values()):
        for summary in stats.values():
            summary["pareto"] = not any(
                task["success"] >= summary["success"]
                and task["cost"] <= summary["cost"]
                and (task["success"] > summary["success"] or task["cost"] < summary["cost"])
                for task in stats.values()
            )
    paired = {
        f"{second_arm} minus {first_arm}": contrast(arms[first_arm], arms[second_arm], manifest["blocks"])
        for index, first_arm in enumerate(manifest["arms"])
        for second_arm in list(manifest["arms"])[index + 1 :]
    }
    result = dict(mode=manifest["mode"], prices=prices, arms=stats, contrasts=paired)
    atomic(root / "summary.json", result)
    return result
