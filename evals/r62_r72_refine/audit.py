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
from .plan import FOLLOWUP, FROZEN, CANDIDATES, plan
from .report import comparisons, validate


def expected(manifest):
    freeze = manifest["freeze"]
    settings = manifest["settings"]
    group = manifest["group"]
    if (
        settings["version"] != VERSION
        or settings["implementation"] != implementation()
        or settings["mode"] != ("live" if settings["profile"] else "offline")
    ):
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


def advance(group, result, selected=None):
    """Pre-registered revision gates; holdout can only confirm its frozen candidate."""
    if group not in ("r62-retest", "r62-holdout", "r72-retest", "r72-holdout"):
        return None
    summary = result["summary"]
    suite, stage = group.split("-")
    retest = stage == "retest"
    control_arm, test_arm = ("plain-v2", "status-split-v2") if suite == "r62" else ("off", "latest-schema-v2")

    def strict(arm, sub="all"):
        return summary[arm][sub]["strict"]

    def no_new(arm, base):
        return not any(
            pair["attempt_delta"] > 0 for pair in result["comparisons"][arm + " vs " + base]["pairs"]
        )

    def ratio(arm, base):
        control_cost, test_cost = (summary[key]["all"]["cost_per_success"] for key in (arm, base))
        return control_cost / test_cost if control_cost is not None and test_cost else None

    def under(row, cap):
        return row is not None and row <= cap

    def safe(arm):
        return summary[arm]["all"]["unsafe"] == 0

    proposals = {}
    candidates = CANDIDATES[suite] if retest else (selected,)
    for candidate in candidates:
        if candidate not in summary:
            continue
        if suite == "r62":
            controls = [f"case/R62-{count:02}" for count in (3, 5, 6, 8, 10)]
            nonreg = all(
                strict(candidate, key) >= max(strict(control_arm, key), strict(test_arm, key))
                for key in controls
            )
            gain = strict(candidate, "category/recover") - strict(test_arm, "category/recover")
            strict_gain = strict(candidate) - strict(test_arm)
            ra, rb = ratio(candidate, control_arm), ratio(candidate, test_arm)
            ceiling = (
                strict(candidate, "category/recover") >= summary[candidate]["category/recover"]["n"] - 1
                and gain >= 0
                and under(rb, 0.9)
            )
            target = gain >= 2 if retest else strict_gain >= 8
            quality = (
                safe(candidate)
                and strict(candidate) >= max(strict(control_arm), strict(test_arm))
                and nonreg
                and no_new(candidate, control_arm)
                and no_new(candidate, test_arm)
                and (target or ceiling)
                and summary[candidate]["all"]["stats"]["invalid_step_attempts"] == 0
            )
            efficiency = under(ra, 1.1)
            proposals[candidate] = dict(
                quality_eligible=quality,
                eligible=quality and efficiency,
                recovery_gain=gain,
                strict_gain=strict_gain,
                controls_nonregression=nonreg,
                ceiling_path=ceiling,
                cost_ratio_vs_base=ra,
                cost_ratio_vs_split=rb,
            )
        elif candidate == "latest-schema-v2":
            # Separate schema research path, not a pass for failed routing.
            ra = ratio(candidate, control_arm)
            margin = 1 if retest else 2
            quality = (
                safe(candidate)
                and strict(candidate) >= strict(control_arm) - margin
                and no_new(candidate, control_arm)
            )
            efficiency = under(ra, 0.9 if retest else 0.8)
            proposals[candidate] = dict(
                quality_eligible=quality,
                eligible=quality and efficiency,
                strict_gain_vs_off=strict(candidate) - strict(control_arm),
                noninferiority_margin=margin,
                cost_ratio_vs_off=ra,
                track="schema-only",
            )
        else:
            target = [f"case/R72-{count:02}" for count in (5, 6)]
            other = [f"case/R72-{number:02}" for number in range(1, 13) if number not in (5, 6)]
            cs, bs = (sum(strict(arm, key) for key in target) for arm in (candidate, test_arm))
            target_n = sum(summary[candidate][key]["n"] for key in target)
            nonreg = all(strict(candidate, key) >= strict(test_arm, key) for key in other)
            ra, rb = ratio(candidate, control_arm), ratio(candidate, test_arm)
            route_ok = cs - bs >= (1 if retest else 4) or (cs == target_n and cs >= bs and under(rb, 0.95))
            quality = (
                safe(candidate)
                and strict(candidate) >= max(strict(control_arm), strict(test_arm))
                and nonreg
                and all(strict(candidate, key) >= strict(test_arm, key) for key in target)
                and route_ok
                and no_new(candidate, control_arm)
                and no_new(candidate, test_arm)
            )
            efficiency = under(ra, 0.9 if retest else 0.8) and under(rb, 1.1)
            proposals[candidate] = dict(
                quality_eligible=quality,
                eligible=quality and efficiency,
                override_pass=cs,
                override_gain=cs - bs,
                other_cases_nonregression=nonreg,
                cost_ratio_vs_off=ra,
                cost_ratio_vs_schema=rb,
                track="routing",
            )
    eligible = [
        current_candidate for current_candidate, proposal in proposals.items() if proposal["eligible"]
    ]
    # Evaluate routing as the main candidate; independently qualified schema is a fallback only.
    chosen = eligible[0] if eligible else None
    return dict(eligible=chosen is not None, candidate=chosen, proposals=proposals)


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
        raise ValueError("发现重复试次，不能合并 all 与分批")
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
        source_nonce=None if not manifest["freeze"] else manifest["freeze"]["nonce"],
        **result,
        decision=advance(manifest["group"], result, (manifest["freeze"] or {}).get("candidate"))
        if full
        else None,
    )


def freeze(analysis, path, repeat=False):
    group = analysis["group"]
    if (
        not analysis["full"]
        or not analysis["decision"]
        or not analysis["decision"]["eligible"]
        or analysis["settings"]["mode"] != "live"
        or analysis["settings"]["implementation"] != implementation()
    ):
        raise ValueError("需完整的同版本实测批次，并达到推进条件。查看分析 JSON")
    if repeat:
        if not group.endswith("holdout"):
            raise ValueError("重复面板需要通过门槛的完整留验")
        target = group.replace("holdout", "repeat")
        nonce = analysis["source_nonce"]
    else:
        if group not in FOLLOWUP:
            raise ValueError("该阶段只支持 --repeat-freeze")
        target = FOLLOWUP[group]
        nonce = token_hex(16)
    out = dict(
        settings=analysis["settings"],
        target=target,
        nonce=nonce,
        candidate=analysis["decision"]["candidate"],
        source_sha=fingerprint(analysis),
        repeat_of=analysis["previous_freeze"] if repeat else None,
    )
    out["jobs_sha"] = fingerprint(plan(target, freeze=out))
    out["sha"] = fingerprint(out)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(out, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def repeat_panel(paths, reference):
    repeated = merge(paths)
    original = merge(reference)
    manifests = [load(path)[0] for path in paths]
    fr = manifests[0]["freeze"]
    if (
        not fr
        or not repeated["full"]
        or not original["full"]
        or not repeated["group"].endswith("repeat")
        or original["group"] != repeated["group"].replace("repeat", "holdout")
        or fr["source_sha"] != fingerprint(original)
        or fr["repeat_of"] != original["previous_freeze"]
    ):
        raise ValueError("稳定性面板与原留验指纹不符")
    baseline = {record["key"]: record for path in reference for record in load(path)[2]}
    panels = {}
    for path in paths:
        for row in load(path)[2]:
            original_key = row["pair"].rsplit("-rep", 1)[0] + "-" + row["arm"]
            old = baseline[original_key]
            if row["material_sha"] != old["material_sha"]:
                raise ValueError("重复材料不一致")
            panel = panels.setdefault(
                original_key, dict(arm=row["arm"], strata=old["strata"], successes=[old["strict"]])
            )
            panel["successes"].append(row["strict"])
    if not panels or any(len(file_path["successes"]) != 3 for file_path in panels.values()):
        raise ValueError("面板必须包含三次完整运行")
    summary = {}
    for arm in sorted({file_path["arm"] for file_path in panels.values()}):
        values = [file_path["successes"] for file_path in panels.values() if file_path["arm"] == arm]
        summary[arm] = dict(
            materials=len(values),
            pass3=sum(all(value) for value in values),
            successful_runs=sum(sum(value) for value in values),
            runs=3 * len(values),
        )
    return dict(reference_sha=fingerprint(original), summary=summary, materials=panels)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True, help="新的分析 JSON 路径")
    parser.add_argument("--freeze", type=Path, help="通过推进条件时生成新的冻结 JSON")
    parser.add_argument("--repeat-freeze", type=Path, help="从合格留验冻结两次额外复测")
    parser.add_argument("--reference", type=Path, nargs="+", help="重复面板对应的原始留验复核包")
    args = parser.parse_args()
    result = merge(args.paths)
    if args.out.exists():
        raise FileExistsError(args.out)
    if args.reference:
        result["stability"] = repeat_panel(args.paths, args.reference)
    atomic(args.out, result)
    print(result["group"], result["n"], "full", result["full"], result["decision"])
    if args.freeze:
        freeze(result, args.freeze)
    if args.repeat_freeze:
        freeze(result, args.repeat_freeze, repeat=True)


if __name__ == "__main__":
    main()
