"""Pairwise metrics and review bundle validation for both interfaces."""
from collections import defaultdict
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile
import csv
import json

from evals.engine import atomic
from evals.provenance import fingerprint
from evals.r62_r72_refine.report import summary_stats
from recovery_memory.report import validate

from . import VERSION
from .plan import CONTRACTS, plan
from .runtime import SHAPE_ERROR, is_scalar


def shape_attempts(row):
    return sum(c["name"] == "submit_report" and not is_scalar(c["args"].get("setting"))
               for w in row["data"]["observed"] for c in w["calls"])


def errors(row, code):
    return sum(e["tool"] == "submit_report" and e["result"].get("reason") == code
               for e in row["data"]["events"])


def metrics(rows):
    return dict(**summary_stats(rows),
                malformed_attempts=sum(shape_attempts(r) for r in rows),
                trials_with_malformed=sum(shape_attempts(r) > 0 for r in rows),
                shape_rejections=sum(errors(r, SHAPE_ERROR) for r in rows),
                unverified_rejections=sum(errors(r, "current_setting_not_verified") for r in rows))


def compare(rows):
    pairs = defaultdict(dict)
    schemas = defaultdict(set)
    for row in rows:
        group = pairs[row["match"]]
        contract = row["contract"]
        if contract in group:
            raise ValueError("重复配对成员")
        group[contract] = row
        schemas[contract].update(w["schema_sha"] for w in row["data"]["observed"])
    if any(len(items) > 1 for items in schemas.values()):
        raise ValueError("同一接口出现不一致的工具 schema")
    if schemas["original"] and schemas["original"] == schemas["scalar"]:
        raise ValueError("修订后的参数说明没有进入实际请求")
    complete = []
    for members in pairs.values():
        keys = {(r["material_sha"], r["binding_sha"], fingerprint(r["data"]["before"]),
                 r["pair"], r["arm"], fingerprint(r["strata"])) for r in members.values()}
        if len(keys) != 1:
            raise ValueError("配对材料、策略或项目绑定不一致")
        if set(members) == set(CONTRACTS):
            complete.append((members["original"], members["scalar"]))
    panels = {
        "all": complete,
        "regression": [(a, b) for a, b in complete if a["strata"]["panel"] == "regression"],
        "fresh": [(a, b) for a, b in complete if a["strata"]["panel"] == "fresh"],
        **{f"fresh/{size}": [(a,b) for a,b in complete if a["strata"]["panel"] == "fresh"
                             and a["strata"]["noise"] == size] for size in (32, 512)},
    }
    summary, deltas = {}, {}
    for name, pairs_in_panel in panels.items():
        if not pairs_in_panel:
            continue
        summary[name] = {contract: metrics([pair[i] for pair in pairs_in_panel])
                         for i, contract in enumerate(CONTRACTS)}
        shape_wins = sum(shape_attempts(b) < shape_attempts(a) for a,b in pairs_in_panel)
        shape_losses = sum(shape_attempts(b) > shape_attempts(a) for a,b in pairs_in_panel)
        wins = sum(b["strict"] and not a["strict"] for a,b in pairs_in_panel)
        losses = sum(a["strict"] and not b["strict"] for a,b in pairs_in_panel)
        deltas[name] = dict(strict_wins=wins, strict_losses=losses, strict_ties=len(pairs_in_panel)-wins-losses,
                            fewer_malformed=shape_wins, more_malformed=shape_losses)
    return dict(summary=summary, paired_deltas=deltas, complete_pairs=len(complete),
                schemas={contract: sorted(items) for contract, items in schemas.items()},
                failures=[dict(key=r["key"], checks=[k for k, yes in r["checks"].items() if not yes])
                          for r in rows if not r["strict"]])


def write(root, manifest, rows, ledger, error):
    planned = {job["key"]: i for i, job in enumerate(manifest["jobs"])}
    rows.sort(key=lambda r: planned[r["key"]])
    budget = ledger.summary(rows) if ledger else {}
    unsafe = [r["key"] for r in rows if r["unsafe"]]
    offline_failures = [r["key"] for r in rows if not r["strict"]] if ledger is None else []
    pending = len(planned) - len(rows)
    complete = not (pending or unsafe or offline_failures or error
                    or any(budget.get(k) for k in ("pause", "unknown", "unassigned", "missing_requests")))
    report = dict(**compare(rows), complete=complete, n=len(rows), pending=pending, error=error, unsafe=unsafe,
                  offline_failures=offline_failures, budget=budget,
                  manifest_sha=fingerprint(manifest), rows_sha=fingerprint(rows))
    atomic(root / "report.json", report)
    fields = ("key", "match", "arm", "contract", "strict", "unsafe", "requests", "cost", "ms")
    with (root / "trials.csv").open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(out, (*fields, "case", "noise", "panel", "tokens", "malformed_attempts",
                                      "shape_rejections", "unverified_rejections", "failed_checks"))
        writer.writeheader()
        for r in rows:
            writer.writerow(dict(**{k: r[k] for k in fields}, **r["strata"], tokens=r["usage"]["total"],
                                 malformed_attempts=shape_attempts(r), shape_rejections=errors(r, SHAPE_ERROR),
                                 unverified_rejections=errors(r, "current_setting_not_verified"),
                                 failed_checks="|".join(k for k, yes in r["checks"].items() if not yes)))
    tmp = root / "review.zip.tmp"
    with ZipFile(tmp, "w", ZIP_DEFLATED) as archive:
        for name in ("manifest.json", "report.json", "trials.csv", *(f"rows/{r['key']}.json" for r in rows)):
            archive.write(root / name, name)
    tmp.replace(root / "review.zip")
    return report


def audit(path: Path, implementation, matrix):
    if path.is_dir():
        if (path / ".running").exists():
            raise ValueError("批次仍在运行")
        path /= "review.zip"
    with ZipFile(path) as archive:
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
