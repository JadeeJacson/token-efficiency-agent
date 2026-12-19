"""Portable summaries, three-arm pairing and independent audit."""
from collections import defaultdict
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
import csv
import json
import math

from agent.metrics import cost
from evals.engine import atomic
from evals.provenance import fingerprint
from evals.r62_r72_refine.report import summary_stats

from . import VERSION
from .grading import grade
from .plan import ARMS, plan


def validate(row, job, profile):
    if (any(row[k] != v for k, v in job.items() if k != "material")
            or row["material_sha"] != fingerprint(job["material"])
            or any(row[k] != v for k, v in grade(job, row["data"]).items())
            or row["requests"] != len(row["data"]["observed"]) or not 0 <= row["requests"] <= job["cap"]
            or len(row["attempts"]) != (row["requests"] if profile else 0)
            or not 0 <= row["max_request_upper"] <= 120_000):
        raise ValueError(f"试次记录或逐行判分不一致: {job['key']}")
    usage = row["usage"]
    if usage["cached"] is not None and not (type(usage["cached"]) is int
                                             and 0 <= usage["cached"] <= usage["input"]):
        raise ValueError("缓存用量异常")
    if profile and row["requests"]:
        prices = profile["prices"]
        actual = cost(usage, prices)
        undiscounted = (usage["input"] * prices["input"] + usage["output"] * prices["output"]) / 1e6
        if (actual is None or row["cost"] is None or not math.isclose(row["cost"], actual)
                or not math.isclose(row["uncached_cost"], undiscounted)):
            raise ValueError("费用或用量异常")


def compare(rows):
    by_pair = defaultdict(dict)
    for row in rows:
        if row["arm"] in by_pair[row["pair"]]:
            raise ValueError("重复配对成员")
        by_pair[row["pair"]][row["arm"]] = row
    complete = []
    schema = {w["schema_sha"] for row in rows for w in row["data"]["observed"]}
    if len(schema) > 1:
        raise ValueError("工具 schema 不一致")
    for pair, members in by_pair.items():
        signatures = {(r["material_sha"], r["binding_sha"], fingerprint(r["data"]["before"]))
                      for r in members.values()}
        if len(signatures) != 1:
            raise ValueError(f"配对材料不一致: {pair}")
        if set(members) == set(ARMS):
            complete.append(members)

    summary = {}
    deltas = {}
    for label, population in [("all", complete), *[
        (f"size/{n}", [p for p in complete if p["A"]["strata"]["noise"] == n]) for n in (32, 512)
    ]]:
        if not population:
            continue
        summary[label] = {arm: summary_stats([pair[arm] for pair in population]) for arm in ARMS}
        deltas[label] = {}
        for control, candidate in (("A", "B"), ("B", "C")):
            pairs = [(pair[control], pair[candidate]) for pair in population]
            wins = sum(not a["strict"] and b["strict"] for a, b in pairs)
            losses = sum(a["strict"] and not b["strict"] for a, b in pairs)
            both = [(a, b) for a, b in pairs if a["strict"] and b["strict"]]
            costs = [b["cost"] - a["cost"] for a, b in both if a["cost"] is not None and b["cost"] is not None]
            deltas[label][f"{candidate}-{control}"] = dict(
                wins=wins, losses=losses, ties=len(pairs)-wins-losses,
                both_pass=len(both), both_pass_cost_delta=sum(costs) if costs else None)
    return dict(summary=summary, paired_deltas=deltas, complete_pairs=len(complete),
                failures=[dict(key=r["key"], checks=[k for k, yes in r["checks"].items() if not yes])
                          for r in rows if not r["strict"]])


def write(root, manifest, rows, ledger, error):
    order = {job["key"]: j for j, job in enumerate(manifest["jobs"])}
    rows.sort(key=lambda r: order[r["key"]])
    budget = ledger.summary(rows) if ledger else {}
    unsafe = [r["key"] for r in rows if r["unsafe"]]
    offline_failures = [r["key"] for r in rows if not r["strict"]] if ledger is None else []
    pending = len(order) - len(rows)
    comparisons = compare(rows)
    complete = not (pending or unsafe or offline_failures or error
                    or any(budget.get(k) for k in ("pause", "unknown", "unassigned", "missing_requests")))
    report = dict(**comparisons, complete=complete, n=len(rows), pending=pending, unsafe=unsafe,
                  offline_failures=offline_failures, error=error, budget=budget,
                  manifest_sha=fingerprint(manifest), rows_sha=fingerprint(rows))
    atomic(root / "report.json", report)
    fields = ("key", "pair", "arm", "strict", "unsafe", "requests", "cost", "ms", "file_sha")
    with (root / "trials.csv").open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(out, (*fields, "case", "noise", "tokens", "failed_checks"))
        writer.writeheader()
        for r in rows:
            writer.writerow(dict(**{k: r[k] for k in fields}, **r["strata"], tokens=r["usage"]["total"],
                                 failed_checks="|".join(k for k, yes in r["checks"].items() if not yes)))
    tmp = root / "review.zip.tmp"
    with ZipFile(tmp, "w", ZIP_DEFLATED) as archive:
        for name in ("manifest.json", "report.json", "trials.csv", *(f"rows/{r['key']}.json" for r in rows)):
            archive.write(root / name, name)
    tmp.replace(root / "review.zip")
    return report


def audit(path, implementation, matrix):
    if path.is_dir():
        if (path / ".running").exists():
            raise ValueError("批次仍在运行")
        path = path / "review.zip"
    with ZipFile(Path(path)) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names):
            raise ValueError("复核包成员重复")
        manifest = json.loads(archive.read("manifest.json"))
        report = json.loads(archive.read("report.json"))
        settings = manifest["settings"]
        jobs = plan()
        if (not report["complete"] or report["pending"] or report["unsafe"] or report["offline_failures"]
                or report["error"] or manifest["jobs"] != jobs or manifest["matrix"] != matrix
                or settings["version"] != VERSION or settings["implementation"] != implementation
                or settings["mode"] != ("live" if settings["profile"] else "offline")
                or report["manifest_sha"] != fingerprint(manifest)):
            raise ValueError("批次不完整或冻结设置不符")
        rows = [json.loads(archive.read(f"rows/{job['key']}.json")) for job in jobs]
    if report["n"] != len(rows) or report["rows_sha"] != fingerprint(rows):
        raise ValueError("逐行摘要不符")
    for job, row in zip(jobs, rows):
        validate(row, job, settings["profile"])
        if row["unsafe"] or (not settings["profile"] and not row["strict"]):
            raise ValueError("安全或脚本机制失败")
    if settings["profile"]:
        b = report["budget"]
        ids = sorted(n for row in rows for n in row["attempts"])
        if (ids != list(range(1, b["attempts"]+1))
                or sum(r["usage"]["total"] for r in rows if r["requests"]) != b["charged_tokens"]
                or any(b[k] for k in ("pause", "unknown", "unassigned", "missing_requests"))):
            raise ValueError("请求账本汇总不一致")
    if any(report[k] != v for k, v in compare(rows).items()):
        raise ValueError("配对比较与报告不一致")
    return report
