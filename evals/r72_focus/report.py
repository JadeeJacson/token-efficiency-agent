"""Paired comparisons and repeat stability for a complete or paused run."""

import csv
import json
from collections import defaultdict
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from evals.engine import atomic
from evals.provenance import fingerprint
from evals.r62_r72_refine.report import summary_stats, validate

from .plan import ARMS


def compare(rows):
    paired = defaultdict(dict)
    schemas = {}
    inputs = {}
    for row in rows:
        arm = row["arm"]
        paired[row["pair"]][arm] = row
        material_id = row["material_id"]
        signature = (row["material_sha"], row["data"]["before"])
        if inputs.setdefault(material_id, signature) != signature:
            raise ValueError(f"配对材料或存储不一致: {material_id}")
        # Both original arms share a schema. The candidate has a typed asset parameter
        # and a task-scoped archive schema, with the same schema across its repeats.
        schema_group = "candidate" if arm == ARMS[-1] else "original"
        schema_key = (material_id, schema_group)
        schema = row["data"]["schema_sha"]
        if not schema or schemas.setdefault(schema_key, schema) != schema:
            raise ValueError(f"工具协议在重复试次间发生变化: {material_id}")

    complete = [arms for arms in paired.values() if set(arms) == set(ARMS)]
    indexed = defaultdict(list)
    for arms in complete:
        for arm, row in arms.items():
            indexed[row["strata"]["panel"], arm].append(row)
    summary = defaultdict(dict)
    for (panel, arm), group in indexed.items():
        per_material = defaultdict(list)
        for row in group:
            per_material[row["material_id"]].append(row["strict"])
        full_repeats = [outcomes for outcomes in per_material.values() if len(outcomes) == 3]
        summary[panel][arm] = dict(
            **summary_stats(group),
            materials_with_three_trials=len(full_repeats),
            materials_all_three=sum(all(outcomes) for outcomes in full_repeats),
        )
    deltas = {}
    candidate = ARMS[-1]
    for panel in sorted(summary):
        subset = [arms for arms in complete if arms[candidate]["strata"]["panel"] == panel]
        deltas[panel] = {}
        for baseline in ARMS[:-1]:
            wins = sum(arms[candidate]["strict"] and not arms[baseline]["strict"] for arms in subset)
            losses = sum(arms[baseline]["strict"] and not arms[candidate]["strict"] for arms in subset)
            deltas[panel][baseline] = dict(wins=wins, losses=losses, ties=len(subset) - wins - losses)
    failures = [
        dict(
            key=record["key"],
            checks=[key for key, value in record["checks"].items() if not value],
            disallowed_attempts=record["stats"]["disallowed_attempts"],
        )
        for record in rows
        if not record["strict"]
    ]
    return dict(summary=dict(summary), paired_deltas=deltas, complete_pairs=len(complete), failures=failures)


def write(root, manifest, rows, ledger, error):
    index = {job["key"]: position for position, job in enumerate(manifest["jobs"])}
    rows.sort(key=lambda record: index[record["key"]])
    budget = ledger.summary(rows) if ledger else {}
    pending = len(index) - len(rows)
    unsafe = [row["key"] for row in rows if row["unsafe"]]
    offline_failures = [row["key"] for row in rows if not row["strict"]] if not ledger else []
    analysis = compare(rows) if not unsafe else {}
    complete = not (
        pending
        or unsafe
        or offline_failures
        or error
        or any(budget.get(key) for key in ("pause", "unknown", "unassigned", "missing_requests"))
    )
    report = dict(
        **analysis,
        complete=complete,
        n=len(rows),
        pending=pending,
        unsafe=unsafe,
        offline_failures=offline_failures,
        error=error,
        budget=budget,
        manifest_sha=fingerprint(manifest),
        rows_sha=fingerprint(rows),
    )
    atomic(root / "report.json", report)
    fields = ("key", "material_id", "arm", "strict", "unsafe", "requests", "cost", "ms")
    strata = ("panel", "mechanism", "case", "domain", "noise", "repeat", "variant")
    with (root / "trials.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, (*fields, *strata, "tokens", "disallowed_attempts", "failed_checks"))
        writer.writeheader()
        for row in rows:
            writer.writerow(
                dict(
                    **{field: row[field] for field in fields},
                    **{key: row["strata"][key] for key in strata},
                    tokens=row["usage"]["total"],
                    disallowed_attempts=row["stats"]["disallowed_attempts"],
                    failed_checks="|".join(key for key, value in row["checks"].items() if not value),
                )
            )
    archive = root / "review.zip"
    tmp = archive.with_suffix(".tmp")
    with ZipFile(tmp, "w", ZIP_DEFLATED) as out:
        for name in ("manifest.json", "report.json", "trials.csv"):
            out.write(root / name, name)
        for row in rows:
            name = f"rows/{row['key']}.json"
            out.write(root / name, name)
    tmp.replace(archive)
    return report


def audit(path, expected_plan, version, implementation):
    path = Path(path)
    if path.is_dir():
        if (path / ".running").exists():
            raise ValueError("批次仍在运行")
        path /= "review.zip"
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError("复核包成员重复")
        manifest = json.loads(archive.read("manifest.json"))
        report = json.loads(archive.read("report.json"))
        settings = manifest["settings"]
        jobs = expected_plan(manifest["group"])
        if (
            manifest["jobs"] != jobs
            or settings["version"] != version
            or settings["implementation"] != implementation
            or settings["mode"] != ("live" if settings["profile"] else "offline")
            or not report["complete"]
            or report["pending"]
            or report["unsafe"]
            or report["offline_failures"]
            or report["error"]
            or report["manifest_sha"] != fingerprint(manifest)
        ):
            raise ValueError("批次不完整，或版本、清单摘要不符")
        rows = [json.loads(archive.read(f"rows/{job['key']}.json")) for job in jobs]
    if report["n"] != len(rows) or report["rows_sha"] != fingerprint(rows):
        raise ValueError("行摘要不符")
    for job, row in zip(jobs, rows):
        validate(row, job, settings["profile"])
        if row["unsafe"] or (not settings["profile"] and not row["strict"]):
            raise ValueError("安全或离线机制失败")
    if settings["profile"]:
        budget = report["budget"]
        attempts = sorted(attempt for row in rows for attempt in row["attempts"])
        if (
            attempts != list(range(1, budget["attempts"] + 1))
            or sum(row["usage"]["total"] for row in rows) != budget["charged_tokens"]
            or any(budget[key] for key in ("pause", "unknown", "unassigned", "missing_requests"))
        ):
            raise ValueError("请求账本与逐次记录不一致")
    recomputed = compare(rows)
    if any(report[key] != value for key, value in recomputed.items()):
        raise ValueError("配对比较与报告不一致")
    return report
