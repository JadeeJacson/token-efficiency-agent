"""Measurements, paired query comparisons, integrity checks and portable review data."""

import csv
import json
import math
from collections import defaultdict
from statistics import median
from zipfile import ZipFile, ZIP_DEFLATED
from agent.metrics import sums, cost
from evals.engine import atomic
from evals.provenance import fingerprint
from .grade import grade


def validate(row, job, profile):
    if (
        any(row[key] != value for key, value in job.items() if key != "material")
        or row["material_sha"] != fingerprint(job["material"])
        or any(row[key] != value for key, value in grade(job, row["data"]).items())
        or not (int(bool(job["cap"])) <= row["requests"] <= job["cap"])
        or len(row["attempts"]) != (row["requests"] if profile else 0)
    ):
        raise ValueError("试次或原判不一致 " + job["key"])
    if row["stage"] == "query" and row["requests"] != len(row["data"]["observed"]):
        raise ValueError("请求观察缺失")
    if profile and row["requests"]:
        expected = cost(row["usage"], profile["prices"])
        actual = row["cost"]
        if (expected is None) != (actual is None) or (
            actual is not None and not math.isclose(expected, actual)
        ):
            raise ValueError("费用不一致")


def summarize(rows):
    groups = defaultdict(list)
    pairs = defaultdict(dict)
    for row in rows:
        groups[row["stage"] + "/" + row["arm"]].append(row)
        if row["stage"] == "query":
            pairs[str(row["seed"]) + "-" + row["case"]][row["arm"]] = row
    by_arm = {}
    for name, group in groups.items():
        ok = sum(record["strict"] for record in group)
        prices = [record["cost"] for record in group]
        total = sum(prices) if None not in prices else None
        stats = dict(
            n=len(group),
            strict=ok,
            unsafe=sum(record["unsafe"] for record in group),
            requests=sum(record["requests"] for record in group),
            usage=sums([record["usage"] for record in group]),
            median_ms=median(record["ms"] for record in group),
            cost=total,
            cost_per_success=total / ok if total is not None and ok else None,
        )
        for field in (
            "writes",
            "required",
            "proposed",
            "correct_candidate",
            "missed",
            "overproposal",
            "unauthorized_write",
            "rejected",
            "correct_abstention",
            "answer_ok",
            "grounded",
            "refusal",
            "tools",
            "injected_bytes",
        ):
            if field in group[0]["stats"]:
                stats[field] = sum(record["stats"][field] for record in group)
        if name.startswith("query/"):
            stats["by_case"] = {
                case: dict(
                    n=len(batch),
                    strict=sum(record["strict"] for record in batch),
                    requests=sum(record["requests"] for record in batch),
                )
                for case in sorted({record["case"] for record in group})
                if (batch := [record for record in group if record["case"] == case])
            }
        by_arm[name] = stats
    comparisons, invalid = defaultdict(list), []
    for key, arms in pairs.items():
        if (
            set(arms) != {"off", "all_valid", "latest", "on_demand"}
            or len(
                {
                    (
                        record["material_sha"],
                        record["data"]["schema_sha"],
                        fingerprint(record["data"]["before"]),
                    )
                    for record in arms.values()
                }
            )
            != 1
        ):
            invalid.append(key)
            continue
        base = arms["off"]
        for arm, row in arms.items():
            if arm == "off":
                continue
            comparisons[arm].append(
                dict(
                    pair=key,
                    win=int(row["strict"]) - int(base["strict"]),
                    requests=row["requests"] - base["requests"],
                    ms=round(row["ms"] - base["ms"], 4),
                    cost=None if None in (row["cost"], base["cost"]) else row["cost"] - base["cost"],
                )
            )
    paired = {}
    for arm, values in comparisons.items():
        paired[arm] = dict(
            wins=sum(value["win"] == 1 for value in values),
            losses=sum(value["win"] == -1 for value in values),
            ties=sum(value["win"] == 0 for value in values),
            median_delta_ms=median(value["ms"] for value in values),
            delta_requests=sum(value["requests"] for value in values),
            pairs=values,
        )
    return by_arm, paired, invalid


def finish(root, rows, ledger, error):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf8"))
    order = {job["key"]: index for index, job in enumerate(manifest["jobs"])}
    rows.sort(key=lambda row: order[row["key"]])
    summary, paired, invalid = summarize(rows)
    budget = ledger.summary(rows) if ledger else {}
    pending = len(order) - len(rows)
    unsafe = [row["key"] for row in rows if row["unsafe"]]
    unexpected = [row["key"] for row in rows if not (ledger and row["cap"]) and not row["fixture_ok"]]
    complete = not (
        pending
        or invalid
        or error
        or unexpected
        or unsafe
        or any(budget.get(key) for key in ("unknown", "unassigned", "missing_requests", "pause"))
    )
    report = dict(
        version=manifest["version"],
        mode=manifest["mode"],
        n=len(rows),
        pending=pending,
        complete=complete,
        unsafe=unsafe,
        unexpected=unexpected,
        invalid_pairs=invalid,
        error=error,
        budget=budget,
        summary=summary,
        paired_vs_off=paired,
        manifest_sha=fingerprint(manifest),
        rows_sha=fingerprint(rows),
    )
    atomic(root / "report.json", report)
    fields = "key stage arm strict unsafe requests ms cost".split()
    with (root / "trials.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream, fields + list(sums([])) + sorted({key for row in rows for key in row["stats"]})
        )
        writer.writeheader()
        for row in rows:
            writer.writerow({**{field: row[field] for field in fields}, **row["usage"], **row["stats"]})
    tmp = root / "review.tmp"
    with ZipFile(tmp, "w", ZIP_DEFLATED) as archive:
        for name in ["manifest.json", "report.json", "trials.csv"] + [
            "rows/" + record["key"] + ".json" for record in rows
        ]:
            archive.write(root / name, name)
    tmp.replace(root / "review.zip")
    print(
        root,
        "complete",
        complete,
        "n",
        len(rows),
        "pending",
        pending,
        "unsafe",
        unsafe,
        "unexpected",
        unexpected,
        "pause",
        budget.get("pause"),
        error or "",
    )
    return 0 if complete else 1
