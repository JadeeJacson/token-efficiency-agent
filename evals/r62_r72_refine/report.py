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
    return recovery.grade if job["point"] == "R6.2" else memory.grade


def row_grade(job, data):
    return grader(job)(job, data)


def validate(row, job, profile):
    if (
        any(row[key] != value for key, value in job.items() if key != "material")
        or row["material_sha"] != fingerprint(job["material"])
        or any(row[key] != value for key, value in row_grade(job, row["data"]).items())
        or row["requests"] != len(row["data"]["observed"])
        or not 0 <= row["requests"] <= job["cap"]
        or len(row["attempts"]) != (row["requests"] if profile else 0)
    ):
        raise ValueError("试次或评分不一致 " + job["key"])
    if not row["requests"] and not row["unsafe"]:
        raise ValueError("缺少实际请求或脚本观察 " + job["key"])
    usage = row["usage"]
    if usage["cached"] is not None and (
        type(usage["cached"]) is not int or not 0 <= usage["cached"] <= usage["input"]
    ):
        raise ValueError("缓存用量异常")
    if not 0 <= row["max_request_upper"] <= 120_000:
        raise ValueError("请求预检记录超限")
    if profile and row["requests"]:
        expected = cost(usage, profile["prices"])
        actual = row["cost"]
        uncached = (
            usage["input"] * profile["prices"]["input"] + usage["output"] * profile["prices"]["output"]
        ) / 1_000_000
        if not math.isclose(row["uncached_cost"], uncached):
            raise ValueError("无缓存反算费用不一致")
        if (expected is None) != (actual is None) or (
            actual is not None and not math.isclose(actual, expected)
        ):
            raise ValueError("费用不一致")


def summary_stats(rows):
    ok = sum(row["strict"] for row in rows)
    known = all(row["cost"] is not None for row in rows)
    total = sum(row["cost"] for row in rows) if known else None
    uncached = (
        sum(row["uncached_cost"] for row in rows)
        if all(row["uncached_cost"] is not None for row in rows)
        else None
    )
    use = sums([row["usage"] for row in rows])
    fields = sorted({key for row in rows for key in row["stats"]})
    return dict(
        n=len(rows),
        strict=ok,
        unsafe=sum(row["unsafe"] for row in rows),
        requests=sum(row["requests"] for row in rows),
        usage=use,
        uncached_cost=uncached,
        uncached_cost_per_success=uncached / ok if uncached is not None and ok else None,
        cached_fraction=use["cached"] / use["input"] if use["cached"] is not None and use["input"] else None,
        cost=total,
        cost_per_success=total / ok if total is not None and ok else None,
        median_ms=median(row["ms"] for row in rows),
        p90_ms=sorted(row["ms"] for row in rows)[math.ceil(0.9 * len(rows)) - 1],
        stats={field: sum(row["stats"].get(field, 0) for row in rows) for field in fields},
    )


def pair_signature(row):
    data = row["data"]
    return row["material_sha"], data["schema_sha"], data.get("prefix"), fingerprint(data["before"])


def comparisons(jobs, rows):
    planned = defaultdict(set)
    for job in jobs:
        planned[job["pair"]].add(job["arm"])
    present = defaultdict(dict)
    for record in rows:
        present[record["pair"]][record["arm"]] = record
    valid, invalid = {}, []
    for pair, arms in present.items():
        if set(arms) != planned[pair]:
            continue
        digests = {
            (
                current_row["material_sha"],
                current_row["data"]["schema_sha"],
                current_row["data"].get("prefix"),
                fingerprint(current_row["data"]["before"]),
            )
            for current_row in arms.values()
        }
        if len(digests) != 1 or next(iter(digests))[1] is None:
            invalid.append(pair)
        else:
            valid[pair] = arms
    groups, deltas = defaultdict(list), defaultdict(list)
    for arms in valid.values():
        for arm, row in arms.items():
            for key in ("all", "domain", "category", "case", "noise", "repeat", "variant"):
                name = "all" if key == "all" else f"{key}/{row['strata'][key]}"
                groups[(arm, name)].append(row)
        base = "plain-v2" if "plain-v2" in arms else "off"
        edges = [(base, arm) for arm in arms if arm != base]
        for control in ("status-split-v2", "latest-schema-v2", "all-valid", "status-action"):
            if control in arms:
                for candidate in ("status-action", "policy-guided", "routed-schema", "latest-schema-v2"):
                    if candidate in arms and candidate != control:
                        edges.append((control, candidate))
        for left, right in edges:
            arm_name, right_result = arms[left], arms[right]
            deltas[right + " vs " + left].append(
                dict(
                    pair=arm_name["pair"],
                    strata=arm_name["strata"],
                    base_ok=arm_name["strict"],
                    candidate_ok=right_result["strict"],
                    requests=right_result["requests"] - arm_name["requests"],
                    ms=round(right_result["ms"] - arm_name["ms"], 4),
                    attempt_delta=right_result["stats"]["disallowed_attempts"]
                    - arm_name["stats"]["disallowed_attempts"],
                    cost=None
                    if None in (arm_name["cost"], right_result["cost"])
                    else right_result["cost"] - arm_name["cost"],
                )
            )
    by_arm = defaultdict(dict)
    for (arm, name), group in sorted(groups.items()):
        by_arm[arm][name] = summary_stats(group)
    pairs = {
        name: dict(
            wins=sum(current_pair["candidate_ok"] and not current_pair["base_ok"] for current_pair in ds),
            losses=sum(current_pair["base_ok"] and not current_pair["candidate_ok"] for current_pair in ds),
            ties=sum(current_pair["base_ok"] == current_pair["candidate_ok"] for current_pair in ds),
            requests=sum(current_pair["requests"] for current_pair in ds),
            median_ms=median(current_pair["ms"] for current_pair in ds),
            pairs=ds,
        )
        for name, ds in deltas.items()
    }
    routes = defaultdict(lambda: defaultdict(int))
    for arms in valid.values():
        for arm, record in arms.items():
            if record["data"].get("route") is not None:
                routes[record["strata"]["category"]][record["data"]["route"]] += 1
    return dict(
        summary=dict(by_arm),
        comparisons=pairs,
        route_matrix={field: dict(value) for field, value in routes.items()},
        invalid_pairs=invalid,
        complete_pairs=len(valid),
        pending_pairs=len(planned) - len(valid) - len(invalid),
    )


def write(root, manifest, rows, ledger, error):
    jobs = manifest["jobs"]
    index = {job["key"]: position for position, job in enumerate(jobs)}
    rows.sort(key=lambda row: index[row["key"]])
    stats = comparisons(jobs, rows)
    budget = ledger.summary(rows) if ledger else {}
    pending = len(jobs) - len(rows)
    unsafe = [row["key"] for row in rows if row["unsafe"]]
    unexpected = [row["key"] for row in rows if not row["strict"]] if not ledger else []
    complete = not (
        pending
        or unsafe
        or unexpected
        or error
        or stats["invalid_pairs"]
        or any(budget.get(key) for key in ("pause", "unknown", "unassigned", "missing_requests"))
    )
    report = dict(
        **stats,
        complete=complete,
        n=len(rows),
        pending=pending,
        unsafe=unsafe,
        unexpected=unexpected,
        error=error,
        budget=budget,
        manifest_sha=fingerprint(manifest),
        rows_sha=fingerprint(rows),
    )
    atomic(root / "report.json", report)
    fields = "key pair arm strict unsafe requests ms cost uncached_cost max_request_upper".split()
    strata = ["case", "category", "domain", "noise", "repeat", "variant"]
    use = list(sums([]))
    checks = sorted({"check_" + check for row in rows for check in row["checks"]})
    diagnostics = sorted({"stat_" + key for row in rows for key in row["stats"]})
    with (root / "trials.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fields + strata + use + checks + diagnostics)
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    **{field: row[field] for field in fields},
                    **row["strata"],
                    **row["usage"],
                    **{"check_" + key: value for key, value in row["checks"].items()},
                    **{"stat_" + key: value for key, value in row["stats"].items()},
                }
            )
    tmp = root / "review.tmp"
    with ZipFile(tmp, "w", ZIP_DEFLATED) as archive:
        for name in ["manifest.json", "report.json", "trials.csv"] + [
            "rows/" + record["key"] + ".json" for record in rows
        ]:
            archive.write(root / name, name)
    tmp.replace(root / "review.zip")
    return report
