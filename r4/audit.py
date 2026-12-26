"""Consume one R4 stage, including disjoint first/rest review packages. Never call a model."""

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import random
from statistics import median
from zipfile import ZipFile

from analysis.r3_diagnostics import compare, diagnose
from . import VERSION

DIMS = ("strict", "result", "compliant", "finished", "process")


def collect(paths):
    reference = None
    rows, seen, failures = [], set(), []
    for path in paths:
        with ZipFile(path / "review.zip" if path.is_dir() else path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            report = json.loads(archive.read("report.json"))
            if (manifest["version"], manifest["mode"]) != (VERSION, "live"):
                raise ValueError("只合并 R4 实测，离线回放不产生模型胜率")
            config = {
                field: manifest[field]
                for field in (
                    "stage",
                    "profile",
                    "implementation",
                    "window",
                    "policy",
                    "order_seed",
                    "max_tokens",
                    "headroom",
                )
            }
            if reference is not None and reference != config:
                raise ValueError("阶段、模型、路由或实现不同，请单独报告")
            reference = config
            jobs = {job["key"]: job for job in manifest["jobs"]}
            if not report["complete"] or report["pending"] or len(jobs) != len(manifest["jobs"]):
                raise ValueError("清单重复或批次未完成")
            interrupted = set(report["budget"]["interrupted_jobs"])
            accepted = {pair["key"] for pair in report["pairs"]}
            local = set()
            for name in archive.namelist():
                if not name.startswith("rows/") or not name.endswith(".json"):
                    continue
                current_report = json.loads(archive.read(name))
                key = current_report["key"]
                if (
                    key in seen
                    or key not in jobs
                    or any(current_report.get(field) != value for field, value in jobs[key].items())
                ):
                    raise ValueError("重复试次或清单不符 " + key)
                local.add(key)
                seen.add(key)
                current_report["paired"] = key in accepted
                current_report["valid"] = key not in interrupted and current_report["status"] in (
                    "pass",
                    "fail",
                )
                current_report["diag"] = (
                    diagnose(current_report) if current_report["valid"] else (None,) * len(DIMS)
                )
                rows.append(current_report)
            if local != set(jobs):
                raise ValueError("缺少试次行")
            if not report["all_measured"]:
                failures.append(dict(path=str(path), budget=report["budget"], invalid=report["invalid"]))
    return reference, rows, failures


def success_change(pairs):
    left, right = zip(*pairs)
    totals = []
    for side in (left, right):
        count = sum(row["passed"] for row in side)
        if not count or any(row["cost"] is None for row in side):
            return None
        totals.append(sum(row["cost"] for row in side) / count)
    return totals[1] / totals[0] - 1 if totals[0] else None


def bootstrap(groups):
    """Resample independent seed blocks, never individual model repetitions."""
    if len(groups) < 10:
        return None
    ordered = [groups[group] for group in sorted(groups)]
    rng = random.Random(42)
    costs, quality = [], []
    for _ in range(2000):
        sample = [pair for group in rng.choices(ordered, k=len(ordered)) for pair in group]
        quality.append(
            sum(int(candidate["passed"]) - int(baseline["passed"]) for baseline, candidate in sample)
            / len(sample)
        )
        delta = success_change(sample)
        if delta is not None:
            costs.append(delta)

    def interval(values):
        if len(values) != 2000:
            return None
        values.sort()
        return [values[49], values[1949]]

    return dict(success_cost=interval(costs), pass_delta=interval(quality))


def describe(pairs):
    out = compare(pairs)
    groups = defaultdict(list)
    for baseline, candidate in pairs:
        groups[baseline["seed"]].append((baseline, candidate))
    # Each group in a cell is one input with all eligible repeats.
    savings = [success_change(group) for group in groups.values()]
    spreads = []
    for block in groups.values():
        costs = [
            current_baseline["cost"]
            for current_baseline, _ in block
            if current_baseline["passed"] and current_baseline["cost"] is not None
        ]
        if len(costs) >= 2 and median(costs):
            spreads.append((max(costs) - min(costs)) / median(costs))
    latencies = [
        current_candidate["ms"] / current_baseline["ms"] - 1
        for current_baseline, current_candidate in pairs
        if current_baseline["passed"] and current_candidate["passed"] and current_baseline["ms"]
    ]
    out.update(
        inputs=len(groups),
        wins=sum(value is not None and value < 0 for value in savings),
        comparable=sum(value is not None for value in savings),
        median_time=median(latencies) if latencies else None,
        baseline_spread=median(spreads) if spreads else None,
        ci95=bootstrap(groups),
    )
    return out


def contrasts(rows):
    by_run = {
        (row["case"], row["condition"], row["seed"], row["repeat"], row["arm"]): row
        for row in rows
        if row["valid"]
    }
    groups = defaultdict(list)
    for (case, cond, seed, rep, arm), row in by_run.items():

        def match(other, baseline, label):
            current_baseline = by_run.get((case, other, seed, rep, baseline))
            if current_baseline is None:
                return
            if cond == other and current_baseline["task_sha"] != row["task_sha"]:
                raise ValueError("配对题目不一致")
            groups[case, label].append((current_baseline, row))

        if arm != "full" and row["paired"]:
            match(cond, "full", f"{cond} full → {arm}")
            if arm == "indexed" and row["stage"] == "boundary":
                match(cond, "preview", "preview → indexed")
            if arm == "inline":
                match(cond, "field", "field → inline")
            if arm == "cache_aware":
                match(cond, "late", "late → cache_aware")
            if arm == "adaptive":
                for fixed in ("indexed", "preview"):
                    match(cond, fixed, f"{fixed} → adaptive")
        if cond == "t12":
            match("t8", arm, f"{arm} 8 → 12")
        if cond == "explicit":
            match("original", arm, f"{arm} original → explicit")
    return [
        dict(case=case, contrast=label, **describe(pairs)) for (case, label), pairs in sorted(groups.items())
    ]


def pct(value):
    return "—" if value is None else f"{value:+.1%}"


def export(paths, folder):
    meta, rows, warnings = collect(paths)
    stats = contrasts(rows)
    totals = {
        name: [col.count(True), len(col) - col.count(None)]
        for name, col in zip(DIMS, zip(*(row["diag"] for row in rows)))
    }
    folder.mkdir(parents=True, exist_ok=False)
    result = dict(
        config=meta,
        warnings=warnings,
        totals=totals,
        contrasts=stats,
        status=Counter(row["status"] for row in rows),
        excluded=sum(not row["valid"] for row in rows),
    )
    (folder / "analysis.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    fields = [
        "key",
        "case",
        "condition",
        "point",
        "k",
        "variant",
        "rate",
        "count",
        "depth",
        "pos",
        "seed",
        "repeat",
        "slot",
        "arm",
        "status",
        "valid",
        *DIMS,
        "primary",
        "stop",
        "turn_cap",
        "main_turns",
        "length_stops",
        "peak_reservation",
        "cost",
        "ms",
        "requests",
        "raw_tokens",
        "cache_action",
        "delivery_mode",
        "required_reads_seen",
        "first_write_turn",
    ]
    with (folder / "trials.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fields, extrasaction="ignore")
        writer.writeheader()
        for row in sorted(rows, key=lambda item: item["key"]):
            writer.writerow({**row, **dict(zip(DIMS, row["diag"]))})
    lines = [
        f"# R4 · {meta['stage']}",
        "",
        f"共 {len(rows)} 条。排除 {result['excluded']} 条无效或中断运行。",
        "；".join(
            f"{key} {count}/{denominator}" if denominator else f"{key} 不适用"
            for key, (count, denominator) in totals.items()
        ),
        "",
        "按清单编号分层，箭头左边为对照。变化率为右侧相对左侧，负值表示减少。每成功成本含失败费用，"
        "耗时取双过的配对变化中位数。胜出按种子聚合后比较每成功成本。波幅为对照同题成功费用极差除以中位数，再跨题取中位数。",
        "",
        "|case|对照|配对|新增/丢失通过|每成功成本变化|耗时变化|胜出/可比输入|对照波幅|",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for step in stats:
        lines.append(
            f"|{step['case']}|{step['contrast']}|{step['n']}|{step['gained']}/{step['lost']}|"
            f"{pct(step['success_cost'])}|{pct(step['median_time'])}|{step['wins']}/{step['comparable']}|"
            f"{pct(step['baseline_spread'])}|"
        )
    lines.extend(["", "样本不足时不报区间。详见 analysis.json 的 ci95 和 warnings，原始严格结论保持不变。"])
    if warnings:
        lines.append("存在未完整计量的批次，请先核对原报告。")
    (folder / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(export(args.runs, args.out)["totals"])
