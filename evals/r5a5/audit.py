"""Paired comparisons using complete blocks only, with an explicit exclusion list."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import statistics
from zipfile import ZipFile

from evals.engine import atomic
from evals.provenance import fingerprint
from evals.r5a.measure import summarize
from . import VERSION
from .suite import plan


def totals(rows):
    steps = [step for row in rows for step in row["diagnostics"]["steps"]]
    finds = [step for step in steps if step["first_hit"] is not None]
    passed = sum(row["passed"] for row in rows)
    price = sum(row["cost"] for row in rows)
    return dict(
        trials=len(rows),
        passed=passed,
        cost=price,
        per_success=price / passed if passed else None,
        requests=sum(row["requests"] for row in rows),
        input=sum(row["tokens"]["input"] for row in rows),
        cached=sum(row["tokens"]["cached"] for row in rows),
        output=sum(row["tokens"]["output"] for row in rows),
        invalid_recovery=sum(row["diagnostics"]["invalid_recovery"] for row in rows),
        invalid_invoke=sum(row["diagnostics"]["invalid_invoke"] for row in rows),
        targets=len(steps),
        searches=len(finds),
        first_hits=sum(event["first_hit"] for event in finds),
        correct_calls=sum(step["correct_call"] for step in steps),
        wrong_copy=sum(step["correct_call"] and not step["answer_ok"] for step in steps),
        shadow_gains=sum(event["joined_hit"] and not event["raw_hit"] for event in finds),
        shadow_losses=sum(event["raw_hit"] and not event["joined_hit"] for event in finds),
    )


def analysis(jobs, rows, interrupted):
    blocks = defaultdict(list)
    for job in jobs:
        blocks[job["task_id"], job["repeat"]].append(job)
    index = {row["key"]: row for row in rows}
    if len(index) != len(rows) or len({trial_job["key"] for trial_job in jobs}) != len(jobs):
        raise ValueError("重复试次，请勿将 all 和 first/rest 合并")
    clean, excluded = [], []
    for (tid, rep), group in sorted(blocks.items()):
        reasons = {}
        for job in group:
            key = job["key"]
            row = index.get(key)
            if not row:
                reasons[key] = "pending"
            elif key in interrupted:
                reasons[key] = "interrupted"
            elif row["status"] != "measured":
                reasons[key] = row["status"]
            elif row["cost"] is None or row["tokens"]["cached"] is None:
                reasons[key] = "missing_usage"
        if reasons:
            excluded.append(dict(task_id=tid, repeat=rep, reasons=reasons))
            continue
        valid = [index[trial_job["key"]] for trial_job in group]
        if len({record["task_sha"] for record in valid}) != 1:
            raise ValueError("题目指纹不一致")
        clean.extend(valid)
    summary, pairs = summarize(clean)
    groups = defaultdict(list)
    for row in clean:
        for scope in ("all", str(row["scale"]), row["case"]):
            groups[scope, row["arm"]].append(row)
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
    if [(item["task_id"], item["repeat"]) for item in items] != [
        (item["task_id"], item["repeat"]) for item in controls
    ]:
        raise ValueError("配对键不匹配")
    base, test = totals(controls), totals(items)
    diffs = [int(task["passed"]) - int(baseline["passed"]) for task, baseline in zip(items, controls)]
    by_seed = defaultdict(list)
    for row, delta in zip(items, diffs):
        by_seed[row["seed"]].append(delta)
    return dict(
        scope=scope,
        arm=arm,
        reference=reference,
        candidate=test,
        baseline=base,
        pairs=len(items),
        inputs=len({item["task_id"] for item in items}),
        wins=diffs.count(1),
        losses=diffs.count(-1),
        delta_pp=100 * statistics.mean(diffs),
        seed_delta_pp={str(step): 100 * statistics.mean(value) for step, value in by_seed.items()},
        saved_pct=100 * (1 - test["cost"] / base["cost"]) if base["cost"] else None,
        median_delta_ms=statistics.median(
            task["ms"] - baseline["ms"] for task, baseline in zip(items, controls)
        ),
    )


def collect(paths):
    signature, rows, jobs, bad = None, [], [], set()
    for path in paths:
        with ZipFile(path / "review.zip" if path.is_dir() else path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            report = json.loads(archive.read("report.json"))
            sig = {
                key: manifest[key]
                for key in (
                    "version",
                    "stage",
                    "mode",
                    "profile",
                    "implementation",
                    "order_seed",
                    "max_tokens",
                    "window",
                    "headroom",
                    "repeats",
                )
            }
            if manifest["version"] != VERSION or manifest["mode"] != "live" or signature and signature != sig:
                raise ValueError("请提供同一阶段、版本和模型配置的 R5A.5 实测")
            signature = sig
            scheduled, tasks = plan(
                manifest["stage"],
                manifest["part"],
                manifest["order_seed"],
                manifest["sizes"] or None,
                manifest["repeats"],
            )
            if scheduled != manifest["jobs"] or fingerprint(tasks) != manifest["suite_sha"]:
                raise ValueError("当前题单与归档不一致")
            jobs.extend(scheduled)
            budget = report["budget"]
            bad.update(budget["interrupted_jobs"])
            for job in scheduled:
                path_in_zip = "rows/" + fingerprint(job["key"]) + ".json"
                if path_in_zip not in archive.namelist():
                    if job["key"] not in report["pending"]:
                        raise ValueError("结果行缺失")
                    continue
                current_report = json.loads(archive.read(path_in_zip))
                if (
                    any(current_report.get(key) != value for key, value in job.items())
                    or current_report["task_sha"] != fingerprint(tasks[job["task_id"]])
                    or current_report["status"] == "measured"
                    and current_report["passed"] != all(current_report["checks"].values())
                ):
                    raise ValueError("试次或判分不一致")
                if set(current_report["attempts"]) & set(budget["unknown"]):
                    bad.add(current_report["key"])
                rows.append(current_report)
    return dict(signature=signature, scheduled=len(jobs), **analysis(jobs, rows, bad))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    data = collect(args.paths)
    args.out.mkdir(parents=True, exist_ok=False)
    atomic(args.out / "analysis.json", data)
    print("纳入试次", data["included"], "排除组数", len(data["excluded"]), args.out)
