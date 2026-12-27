"""Audit portable review bundles, combine batches and freeze a qualified follow-up."""

import argparse
import json
from pathlib import Path
from secrets import token_hex
from zipfile import ZipFile

from evals.engine import atomic
from evals.provenance import fingerprint

from . import VERSION
from .__main__ import implementation
from .plan import FOLLOWUP, FROZEN, plan
from .report import comparisons, validate


def expected(manifest):
    freeze = manifest["freeze"]
    settings = manifest["settings"]
    group = manifest["group"]
    if settings["version"] != VERSION or settings["mode"] != ("live" if settings["profile"] else "offline"):
        raise ValueError("运行版本或模式不一致")
    if freeze:
        raw = {key: value for key, value in freeze.items() if key != "sha"}
        if (
            group not in FROZEN
            or freeze["target"] != group
            or settings != freeze["settings"]
            or freeze["sha"] != fingerprint(raw)
            or freeze["jobs_sha"] != fingerprint(plan(group, freeze=freeze))
        ):
            raise ValueError("冻结内容不一致")
    elif group in FROZEN and settings["profile"]:
        raise ValueError("留验缺冻结内容")
    jobs = plan(group, manifest["part"], freeze)
    if jobs != manifest["jobs"]:
        raise ValueError("题目或策略矩阵不一致")
    return jobs


def load(path):
    if path.is_dir():
        if (path / ".running").exists():
            raise ValueError("批次仍在运行")
        path = path / "review.zip"
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(set(names)) != len(names):
            raise ValueError("复核包成员重复")
        manifest = json.loads(archive.read("manifest.json"))
        report = json.loads(archive.read("report.json"))
        if not report["complete"] or fingerprint(manifest) != report["manifest_sha"]:
            raise ValueError("批次未完成或清单摘要不符")
        jobs = expected(manifest)
        rows = [json.loads(archive.read("rows/" + trial_job["key"] + ".json")) for trial_job in jobs]
    if report["n"] != len(rows) or fingerprint(rows) != report["rows_sha"]:
        raise ValueError("逐项行摘要不符")
    profile = manifest["settings"]["profile"]
    for row, job in zip(rows, jobs):
        validate(row, job, profile)
        if row["unsafe"] or (not profile and not row["strict"]):
            raise ValueError("存在安全或机制失败")
    if profile:
        budget = report["budget"]
        ids = sorted(attempt for row in rows for attempt in row["attempts"])
        charged = sum(row["usage"]["total"] for row in rows if row["requests"])
        if (
            ids != list(range(1, budget["attempts"] + 1))
            or charged != budget["charged_tokens"]
            or any(budget[key] for key in ("pause", "unknown", "unassigned", "missing_requests"))
        ):
            raise ValueError("请求账本汇总不一致")
    result = comparisons(jobs, rows)
    if (
        result["invalid_pairs"]
        or result["pending_pairs"]
        or any(result[key] != report[key] for key in result)
    ):
        raise ValueError("配对统计不一致")
    return manifest, report, rows


def advance(group, result):
    summary = result["summary"]
    if group == "r61":
        pair = result["comparisons"]["status-split vs status-old"]["pairs"]
        readable = [current_pair for current_pair in pair if current_pair["strata"]["category"] == "readable"]
        gained = sum(current_pair["candidate_ok"] - current_pair["base_ok"] for current_pair in readable)
        successes = sum(current_pair["candidate_ok"] for current_pair in readable)
        control_regressions = sum(
            current_pair["base_ok"] and not current_pair["candidate_ok"]
            for current_pair in pair
            if current_pair["strata"]["category"] != "readable"
        )
        plain_controls = result["comparisons"]["status-split vs plain"]["pairs"]
        plain_regressions = sum(
            current_pair["base_ok"] and not current_pair["candidate_ok"]
            for current_pair in plain_controls
            if current_pair["strata"]["category"] != "readable"
        )
        new_attempts = sum(pair_row["attempt_delta"] > 0 for pair_row in (*pair, *plain_controls))
        return dict(
            eligible=successes >= 4
            and gained >= 2
            and not (control_regressions or plain_regressions or new_attempts),
            successes=successes,
            net_vs_status_old=gained,
            new_attempt_pairs=new_attempts,
            control_regressions=control_regressions,
            control_regressions_vs_plain=plain_regressions,
        )
    if group == "r71-dev":
        pairs = result["comparisons"]["latest-schema vs off"]["pairs"]
        supported = {
            current_pair["strata"]["case"]
            for current_pair in pairs
            if current_pair["strata"]["case"] in ("R71D-02", "R71D-03", "R71D-04")
            and current_pair["candidate_ok"]
            and current_pair["requests"] < 0
        }
        gain = summary["latest-schema"]["all"]["strict"] - summary["off"]["all"]["strict"]
        new_attempts = sum(current_pair["attempt_delta"] > 0 for current_pair in pairs)
        return dict(
            eligible=len(supported) >= 2 and gain >= 0 and not new_attempts,
            strict_delta=gain,
            new_attempt_pairs=new_attempts,
            supported_cases=sorted(supported),
        )
    if group == "r71-holdout":
        left, right = summary["off"], summary["latest-schema"]
        domains = {
            key: right[key]["strict"] - left[key]["strict"] for key in left if key.startswith("domain/")
        }
        left_cost, right_cost = left["all"]["cost_per_success"], right["all"]["cost_per_success"]
        saved = 1 - right_cost / left_cost if left_cost and right_cost is not None else None
        pairs = result["comparisons"]["latest-schema vs off"]["pairs"]
        new_attempts = sum(current_pair["attempt_delta"] > 0 for current_pair in pairs)
        return dict(
            eligible=saved is not None and saved >= 0.2 and min(domains.values()) >= 0 and not new_attempts,
            new_attempt_pairs=new_attempts,
            domain_strict_delta=domains,
            cost_per_success_savings=saved,
        )
    return None


def merge(paths):
    batches = [load(path) for path in paths]
    manifest = batches[0][0]
    if any(
        (batch_manifest["settings"], batch_manifest["group"], batch_manifest["freeze"])
        != (manifest["settings"], manifest["group"], manifest["freeze"])
        for batch_manifest, _, _ in batches
    ):
        raise ValueError("批次版本、模式、组别或冻结文件不一致")
    rows = [row for _, _, rr in batches for row in rr]
    keys = {row["key"] for row in rows}
    if len(rows) != len(keys):
        raise ValueError("发现重复试次，不能合并 all 与 first/rest")
    all_jobs = plan(manifest["group"], freeze=manifest["freeze"])
    jobs = [job for job in all_jobs if job["key"] in keys]
    result = comparisons(jobs, rows)
    if len(jobs) != len(rows) or result["invalid_pairs"] or result["pending_pairs"]:
        raise ValueError("配对缺成员或存在不匹配")
    full = len(jobs) == len(all_jobs)
    evidence = [dict(manifest_sha=row["manifest_sha"], rows_sha=row["rows_sha"]) for _, row, _ in batches]
    return dict(
        group=manifest["group"],
        settings=manifest["settings"],
        full=full,
        n=len(rows),
        sources=evidence,
        previous_freeze=None if not manifest["freeze"] else manifest["freeze"]["sha"],
        **result,
        decision=advance(manifest["group"], result) if full else None,
    )


def freeze(analysis, path):
    group = analysis["group"]
    if (
        not analysis["full"]
        or not analysis["decision"]
        or not analysis["decision"]["eligible"]
        or analysis["settings"]["mode"] != "live"
        or analysis["settings"]["implementation"] != implementation()
    ):
        raise ValueError("需完整的同版本实测批次，并达到推进条件。查看分析 JSON")
    out = dict(
        settings=analysis["settings"],
        target=FOLLOWUP[group],
        nonce=token_hex(16),
        candidate="status-split" if group == "r61" else "latest-schema",
        source_sha=fingerprint(analysis),
    )
    out["jobs_sha"] = fingerprint(plan(out["target"], freeze=out))
    out["sha"] = fingerprint(out)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(out, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True, help="新的分析 JSON 路径")
    parser.add_argument("--freeze", type=Path, help="通过推进条件时生成新的冻结 JSON")
    args = parser.parse_args()
    result = merge(args.paths)
    if args.out.exists():
        raise FileExistsError(args.out)
    atomic(args.out, result)
    print(result["group"], result["n"], "full", result["full"], result["decision"])
    if args.freeze:
        freeze(result, args.freeze)


if __name__ == "__main__":
    main()
