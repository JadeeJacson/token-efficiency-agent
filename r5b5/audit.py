"""Audit complete, matched blocks. Synthetic faults are never pooled with natural rows."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import mean, median
from zipfile import ZipFile

from evals.engine import atomic
from evals.provenance import fingerprint
from . import VERSION
from .suite import plan


def totals(rows):
    count = len(rows)
    wins = sum(row["passed"] for row in rows)
    initial = sum(row["first"]["strict"] for row in rows)
    cost = sum(row["cost"] for row in rows)
    repaired = sum(row["repaired"] for row in rows)
    attempted = sum(row["acted"] and not row["first"]["strict"] for row in rows)
    checks = {
        check: sum(row["final"]["checks"][check] for row in rows) for check in rows[0]["final"]["checks"]
    }
    keys = (
        "sent direct acted regression false_intervention actionable evidence correct_contract failed_intervention returned_wrong "
        "protocol false_file requests extra_requests invalid_calls invalid_reads invalid_refs changes"
    ).split()
    return dict(
        n=count,
        seeds=len({row["seed"] for row in rows}),
        first_passed=initial,
        passed=wins,
        checks=checks,
        first_failed=count - initial,
        repaired=repaired,
        repair_rate=repaired / (count - initial) if count > initial else None,
        attempts_on_failures=attempted,
        rescued_given_action=repaired / attempted if attempted else None,
        issues=dict(Counter(row["issue"] for row in rows if row["issue"] is not None)),
        repair_cny=sum(row["extra_cost"] or 0 for row in rows),
        cost=cost,
        per_success=cost / wins if wins else None,
        median_ms=median(row["ms"] for row in rows),
        decisions=dict(Counter(row["reason"] for row in rows)),
        labels=dict(Counter(row["contract"] for row in rows)),
        tokens={key: sum(row["tokens"][key] for row in rows) for key in ("input", "cached", "output")},
        **{key: sum(row[key] for row in rows) for key in keys},
    )


def contrast(base, other):
    delta = [int(candidate["passed"]) - int(baseline["passed"]) for candidate, baseline in zip(other, base)]
    costs = [candidate["cost"] - baseline["cost"] for candidate, baseline in zip(other, base)]
    by_seed = defaultdict(list)
    for row, change in zip(other, delta):
        by_seed[row["seed"]].append(change)
    base_cost = sum(record["cost"] for record in base)
    return dict(
        reference=base[0]["arm"],
        arm=other[0]["arm"],
        pairs=len(delta),
        wins=delta.count(1),
        losses=delta.count(-1),
        delta_pp=100 * mean(delta),
        seed_delta_pp={str(key): 100 * mean(value) for key, value in by_seed.items()},
        median_delta_ms=median(candidate["ms"] - baseline["ms"] for candidate, baseline in zip(other, base)),
        delta_cny=sum(costs),
        saved_pct=-100 * sum(costs) / base_cost if base_cost else None,
        per_net_win=sum(costs) / sum(delta) if sum(delta) > 0 else None,
    )


def analysis(jobs, rows, budget):
    index = {row["key"]: row for row in rows}
    if len(index) != len(rows) or len({job["key"] for job in jobs}) != len(jobs):
        raise ValueError("重复试次，不可合并重叠批次")
    blocks, groups = defaultdict(list), defaultdict(lambda: defaultdict(list))
    for job in jobs:
        blocks[job["task_id"], job["repeat"]].append(job)
    excluded, included = [], 0
    for (tid, rep), block in sorted(blocks.items()):
        issues = {}
        for job in block:
            key = job["key"]
            row = index.get(key)
            if row is None:
                issues[key] = "pending"
            elif key in budget["interrupted_jobs"] or set(row["attempts"]) & set(budget["unknown"]):
                issues[key] = "ledger"
            elif row["status"] != "measured":
                issues[key] = row["status"]
            elif row["cost"] is None:
                issues[key] = "missing_cost"
        if issues:
            excluded.append(dict(task=tid, repeat=rep, issues=issues))
            continue
        samples = [index[trial_job["key"]] for trial_job in block]
        if len({sample["task_sha"] for sample in samples}) != 1:
            raise ValueError("配对题目有差异")
        if block[0]["cohort"] in ("fault", "control"):
            if len({sample["first_sha"] for sample in samples}) != 1 or not samples[0]["first_sha"]:
                raise ValueError("受控历史不一致")
        included += len(samples)
        for row in samples:
            for scope in ("all", row["case"]):
                groups[row["cohort"], scope][row["arm"]].append(row)
    summary, contrasts, interactions = [], [], []
    for (cohort, scope), arms in sorted(groups.items()):
        for name, items in arms.items():
            summary.append(dict(cohort=cohort, scope=scope, arm=name, **totals(items)))
            ref = items[0]["reference"]
            refs = [ref]
            if name == "both":
                refs += ["gate", "hooks"]
            if name == "typed":
                refs += ["isolated"]
            if name == "isolated":
                refs += ["raw"]
            if name == "hybrid":
                refs += ["guarded"]
            for reference in refs:
                if name != reference:
                    contrasts.append(dict(cohort=cohort, scope=scope, **contrast(arms[reference], items)))
        if "both" in arms:
            rows4 = list(zip(*(arms[field] for field in ("both", "gate", "hooks", "off"))))

            def interaction(field):
                return mean(
                    combined[field] - gate_only[field] - hooks_only[field] + disabled[field]
                    for combined, gate_only, hooks_only, disabled in rows4
                )

            interactions.append(
                dict(
                    scope=scope,
                    blocks=len(rows4),
                    quality_pp=100 * interaction("passed"),
                    cost_per_trial=interaction("cost"),
                    requests=interaction("requests"),
                )
            )
    return dict(
        included=included, excluded=excluded, summary=summary, contrasts=contrasts, interactions=interactions
    )


def collect(paths):
    signature, jobs, rows, incomplete = None, [], [], set()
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
                    "profiles",
                    "implementation",
                    "policy",
                    "repeats",
                    "order_seed",
                    "window",
                    "max_tokens",
                    "headroom",
                )
            }
            if sig["mode"] != "live" or sig["version"] != VERSION or signature and signature != sig:
                raise ValueError("只能合并同组、同实现、同配置的 R5B.5 实测")
            signature = sig
            expected, tasks = plan(
                manifest["stage"],
                manifest["part"],
                manifest["repeats"],
                manifest["order_seed"],
                manifest["policy"],
            )
            if expected != manifest["jobs"] or fingerprint(tasks) != manifest["suite_sha"]:
                raise ValueError("题库或顺序漂移")
            jobs.extend(expected)
            budget = report["budget"]
            incomplete.update(budget["interrupted_jobs"])
            for job in expected:
                key = job["key"]
                if key in report["pending"]:
                    continue
                current_report = json.loads(archive.read("rows/" + fingerprint(key) + ".json"))
                if (
                    any(current_report.get(field_name) != value for field_name, value in job.items())
                    or fingerprint(tasks[job["task_id"]]) != current_report["task_sha"]
                ):
                    raise ValueError("试次清单不符 " + key)
                for state in (current_report["first"], current_report["final"]):
                    if state["strict"] != all(state["checks"].values()):
                        raise ValueError("判分不一致 " + key)
                if (
                    current_report["status"] == "measured"
                    and current_report["passed"] != current_report["final"]["strict"]
                ):
                    raise ValueError("严格分不一致 " + key)
                if set(current_report["attempts"]) & set(budget["unknown"]):
                    incomplete.add(key)
                rows.append(current_report)
    return dict(
        signature=signature,
        planned=len(jobs),
        **analysis(jobs, rows, dict(interrupted_jobs=incomplete, unknown=[])),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    result = collect(args.paths)
    args.out.mkdir(parents=True, exist_ok=False)
    atomic(args.out / "analysis.json", result)
    print("有效试次", result["included"], "排除组数", len(result["excluded"]), args.out)
