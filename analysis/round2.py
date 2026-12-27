"""从公开报表核对四方试跑、Dev12、TEA 复测和 Similar4，全程离线。

python -m analysis.round2
python -m analysis.round2 --csv eval-runs/local/overlap.csv
"""

import argparse
import csv
import io
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from zipfile import ZipFile

from evals.control_round2.pilot.compare import load, total

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "eval-runs" / "controlcode"
PILOT = "round2-pilot-20261226"
DEV = "round2-dev12-full-20261226"
RETEST = "round2-tea-only-20261227"
SIMILAR = "round2-similar4-20261227"
PRIMARY = {"repository", "execute_repair", "long_horizon", "large_data"}
SYSTEMS = {"tea": "TEA", "pi": "Pi", "dsh": "DeepSeek Harness", "mcode": "MiniMax Code"}


def read_rows(folder, name):
    with (folder / f"{name}.csv").open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def check(condition, message):
    if not condition:
        raise ValueError(message)


def by_trial(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["case"], row["system"]].append(row)
    return groups


def verify_bill(bill, prices):
    prompt, cached, output = (int(bill[key]) for key in ("input", "cached", "output"))
    check(0 <= cached <= prompt and output >= 0 and prompt + output == int(bill["total"]), "非法用量")
    amount = (prompt - cached) * prices["input"] + cached * prices["cached"] + output * prices["output"]
    check(amount / 1_000_000 == Decimal(bill["amount"]), "按分档单价复算与账本不符")


def verify_trial(row, rounds, requests, bills, prices):
    label = f"{row['case']} / {row['system']}"
    passed = int(row["passed_turns"])
    check([int(turn["turn"]) for turn in rounds] == list(range(1, int(row["attempted_turns"]) + 1)), label)
    check(len(rounds) - passed in (0, 1) and len(rounds) <= int(row["planned_turns"]), label)
    check(all((turn["status"] == "passed") == (index < passed) for index, turn in enumerate(rounds)), label)
    check(
        (passed == int(row["planned_turns"])) == bool(int(row["passed"])) == (row["reason"] == "pass"), label
    )
    check(int(row["metric_errors"]) == 0, label)
    # 账本含会话标题和供应商探测等辅助请求。操作诊断只关联任务请求。
    check(len({item["seq"] for item in bills}) == len(bills) == int(row["requests"]), label)
    for bill in bills:
        verify_bill(bill, prices)
    task = {bill["seq"]: bill for bill in bills if bill["kind"] == "task"}
    check(len(requests) == len(task) and {request["seq"] for request in requests} == set(task), label)
    for request in requests:
        bill = task[request["seq"]]
        check(1 <= int(request["turn"]) <= len(rounds), label)
        check(Decimal(request["cost"]) == Decimal(bill["amount"]), label)
        check(all(request[key] == bill[key] for key in ("input", "output", "cached", "total")), label)
    check(total(bills, "amount") == Decimal(row["cost"]), label)
    for key in ("input", "output", "cached", "total"):
        check(total(bills, key) == int(row[key]), label)


def summarize(rows):
    return {
        "n": len(rows),
        "success": int(total(rows, "passed")),
        "requests": int(total(rows, "requests")),
        "tokens": int(total(rows, "total")),
        "total_cost": total(rows, "cost"),
        "budget_stops": sum(row["reason"] == "budget" for row in rows),
        "requested_tools": int(total(rows, "requested_tools")),
    }


def verify_summary(rows, summaries):
    groups = defaultdict(list)
    for row in rows:
        scopes = ["ALL", row["group"]]
        if row["group"] in PRIMARY:
            scopes.append("PRIMARY")
        if row["requires_delete"] == "0":
            scopes.append("NO_DELETE")
        for scope in scopes:
            groups[scope, row["system"]].append(row)
    check(Counter((row["scope"], row["system"]) for row in summaries) == Counter(groups.keys()), "汇总覆盖")
    for summary in summaries:
        key = summary["scope"], summary["system"]
        stats = summarize(groups[key])
        check(all(Decimal(summary[field]) == value for field, value in stats.items()), f"汇总不符 {key}")
        if stats["success"]:
            check(
                stats["total_cost"] / stats["success"] == Decimal(summary["cost_per_success"]), "每成功费用"
            )


def audit(folder):
    version = json.loads((folder / "versions.json").read_bytes())
    coverage = json.loads((folder / "coverage.json").read_bytes())
    plan = version["plan"]
    trials = read_rows(folder, "trials")
    expected = [(case["id"], system) for case in plan["cases"] for system in case["system_order"]]
    check(coverage["status"] == "complete" and not coverage["unsettled"], "批次尚未结算")
    check(
        len(set(expected))
        == len(expected)
        == plan["planned_trials"]
        == coverage["planned"]
        == coverage["settled"],
        "试次覆盖",
    )
    check([(row["case"], row["system"]) for row in trials] == expected, "题序")
    rounds, requests, bills = (
        by_trial(read_rows(folder, table)) for table in ("rounds", "requests", "usage")
    )
    check(all(set(groups) <= set(expected) for groups in (rounds, requests, bills)), "计划外记录")
    prices = {key: Decimal(value) for key, value in version["prices"].items()}
    for key, row in zip(expected, trials, strict=True):
        verify_trial(row, rounds[key], requests[key], bills[key], prices)
    verify_summary(trials, read_rows(folder, "summary"))
    return trials


def dev12(folder, baseline=None):
    """复用随评测包发布的对比器，按原条件检查题序、题库、价格、预算和策略开关。"""
    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        for member in (
            "versions.json",
            "coverage.json",
            "trials.csv",
            "rounds.csv",
            "requests.csv",
            "usage.csv",
        ):
            archive.writestr(member, (folder / member).read_bytes())
    return load(buffer, baseline)


def overlap(old, new):
    """补充描述性窗口。只取两版都通过的连续前缀，不用它替代原定的旧版进度门槛。"""
    for previous, current in zip(old["trials"], new["trials"], strict=True):
        case_id = previous["case"]
        check(current["case"] == case_id, "跨版本顺序不符")
        count = min(int(previous["passed_turns"]), int(current["passed_turns"]))
        row = dict(case=case_id, group=previous["group"], common_turns=count)
        for label, trial, result in (("old", previous, old), ("new", current, new)):
            row[f"{label}_passed"] = int(trial["passed"])
            row[f"{label}_turns"] = int(trial["passed_turns"])
            row[f"{label}_billed"] = int(trial["requests"])
            slice_rows = result["turns"][case_id][:count]
            for field in ("requests", "tools", "multi", "repeats", "total", "cost"):
                row[f"{label}_{field}"] = total(slice_rows, field)
        yield row


def windows(pairs):
    """不同窗口回答不同问题，不跨窗口拼接费用与质量。"""
    for name, subset in (
        ("共同通过前缀", pairs),
        ("长流程共同前缀", [row for row in pairs if row["group"] == "long_horizon"]),
        ("均完成整题", [row for row in pairs if row["old_passed"] and row["new_passed"]]),
    ):
        yield (
            name,
            {
                key: total(subset, key)
                for key in (
                    "common_turns",
                    "old_requests",
                    "new_requests",
                    "old_cost",
                    "new_cost",
                    "old_repeats",
                    "new_repeats",
                )
            },
        )


def review():
    trials = {name: audit(DATA / name) for name in (PILOT, DEV, RETEST, SIMILAR)}
    old = dev12(DATA / DEV)
    new = dev12(DATA / RETEST, old)
    return trials, list(overlap(old, new))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, help="将 12 题的补充对齐表写入新文件")
    args = parser.parse_args()
    trials, pairs = review()
    for name, rows in trials.items():
        info = summarize(rows)
        print(
            f"{name}   {info['success']}/{info['n']}   {info['requests']} 次计费请求   ¥{info['total_cost']:.7f}"
        )
    for name, stats in windows(pairs):
        print(
            f"{name}   {stats['common_turns']} 轮   {stats['old_requests']} → {stats['new_requests']} 次任务请求   ¥{stats['old_cost']:.7f} → ¥{stats['new_cost']:.7f}"
        )
    if args.csv:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(pairs[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(pairs)


if __name__ == "__main__":
    main()
