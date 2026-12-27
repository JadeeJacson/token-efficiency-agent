"""离线核对 Dev12 单组复测包，按旧版通过的轮次对齐成本和操作次数。"""

import csv
import io
import json
from decimal import Decimal
from pathlib import Path
import argparse
from zipfile import ZipFile

COUNTERS = {
    "read_batches": "纯读取批次",
    "verified_writes": "写后字节核对通过",
    "unverified_writes": "写后状态未知",
    "unchanged_writes": "无变化写入",
    "rereads_after_write": "同轮写后同版本重读",
    "version_conflicts": "版本冲突",
}


def require(ok, what):
    if not ok:
        raise ValueError("结果核验不通过，检查 " + what)


def total(rows, key):
    return sum((Decimal(row[key]) for row in rows), Decimal(0))


def load(path, base=None):
    with ZipFile(path) as archive:
        require(len(archive.namelist()) == len(set(archive.namelist())), "重复文件名")

        def rows(name):
            return list(csv.DictReader(io.StringIO(archive.read(name + ".csv").decode("utf-8-sig"))))

        versions = json.loads(archive.read("versions.json"))
        cov = json.loads(archive.read("coverage.json"))
        trials, rounds, requests, bills = map(rows, ("trials", "rounds", "requests", "usage"))
    plan = versions["plan"]
    cases = plan["cases"]
    expected = [(case["id"], sys) for case in cases for sys in case["system_order"]]
    require(
        len(expected) == len(set(expected)) == plan["planned_trials"]
        and len({case["id"] for case in cases}) == len(cases) > 0,
        "试次顺序",
    )
    require([(trial["case"], trial["system"]) for trial in trials] == expected, "题目")
    require(
        cov["status"] == "complete"
        and not cov["pilot"]
        and not cov["diagnostic"]
        and not cov["unsettled"]
        and cov["planned"] == cov["settled"] == len(expected),
        "覆盖与结算",
    )
    if base is not None:
        prev = base["versions"]
        target = dict(
            prev["plan"],
            planned_trials=len(prev["plan"]["cases"]),
            cases=[dict(case, system_order=["tea"]) for case in prev["plan"]["cases"]],
        )
        require(
            cov["pack"] == base["pack"]
            and plan == target
            and all(
                versions[key] == prev[key]
                for key in ("model", "prices", "reasoning_effort", "max_output_tokens")
            ),
            "题序、模型、价格、配置",
        )
        flags = versions["environment"].get("tea_flags", {})
        require(
            all(
                flags.get(key) is True
                for key in ("batch_reads", "verify_writes", "stable_history", "stable_requests")
            ),
            "新版开关",
        )
    else:
        require(all(set(case["system_order"]) == {"tea", "pi", "mcode", "dsh"} for case in cases), "四方基线")
    for table in rounds, requests, bills:
        require(all((row["case"], row["system"]) in expected for row in table), "系统")
    trials, rounds, requests, bills = (
        [row for row in table if row["system"] == "tea"] for table in (trials, rounds, requests, bills)
    )
    meta = {case["id"]: case for case in cases}
    metrics = {}
    prices = {key: Decimal(price) for key, price in versions["prices"].items()}
    for trial in trials:
        case_id = trial["case"]
        trial_rounds, task_requests, charges = (
            [row for row in table if row["case"] == case_id] for table in (rounds, requests, bills)
        )
        passed_turns = int(trial["passed_turns"])
        require(
            trial["group"] == meta[case_id]["group"]
            and trial["split"] == "dev"
            and int(trial["planned_turns"]) == meta[case_id]["rounds"]
            and trial["reason"] in ("pass", "artifact_failed", "reply_failed", "budget")
            and not int(trial["metric_errors"]),
            case_id,
        )
        require(
            0 < len(trial_rounds) == int(trial["attempted_turns"]) <= int(trial["planned_turns"])
            and [int(row["turn"]) for row in trial_rounds] == list(range(1, len(trial_rounds) + 1))
            and [row["status"] == "passed" for row in trial_rounds]
            == [True] * passed_turns + [False] * (len(trial_rounds) - passed_turns)
            and len(trial_rounds) - passed_turns in (0, 1)
            and all(row["write_scope"] == "True" for row in trial_rounds[:passed_turns])
            and int(trial["passed"])
            == int(trial["reason"] == "pass")
            == int(passed_turns == int(trial["planned_turns"])),
            case_id + " 判分",
        )
        require(
            len({bill["seq"] for bill in charges}) == len(charges) == int(trial["requests"]) <= 80
            and total(charges, "amount") == Decimal(trial["cost"]) <= 1
            and all(
                total(charges, key) == Decimal(trial[key]) for key in ("total", "input", "output", "cached")
            )
            and int(trial["total"]) <= (3600000 if trial["group"].startswith("context_") else 1200000),
            case_id + " 账本",
        )
        for bill in charges:
            input_tokens, cached_tokens, output_tokens = (
                int(bill[key]) for key in ("input", "cached", "output")
            )
            require(
                0 <= cached_tokens <= input_tokens
                and output_tokens >= 0
                and input_tokens + output_tokens == int(bill["total"])
                and (
                    prices["input"] * (input_tokens - cached_tokens)
                    + prices["cached"] * cached_tokens
                    + prices["output"] * output_tokens
                )
                / 1000000
                == Decimal(bill["amount"]),
                case_id + " 费用",
            )
        task = {charge["seq"]: charge for charge in charges if charge["kind"] == "task"}
        require(
            len(task_requests) == len(task) and {row["seq"] for row in task_requests} == set(task),
            case_id + " 任务请求",
        )
        for row in task_requests:
            bill = task[row["seq"]]
            require(
                1 <= int(row["turn"]) <= len(trial_rounds)
                and Decimal(row["cost"]) == Decimal(bill["amount"])
                and all(row[key] == bill[key] for key in ("input", "output", "cached", "total")),
                case_id + " 逐请求用量",
            )
        metrics[case_id] = []
        for turn in trial_rounds:
            turn_requests = [request for request in task_requests if request["turn"] == turn["turn"]]
            counters = {}
            if base is not None and turn["status"] != "cli_failed":
                for key in COUNTERS:
                    require(turn.get(key, "").isdigit() and int(turn[key]) <= 1000000, case_id + " 计数")
                    counters[key] = int(turn[key])
            metrics[case_id].append(
                dict(
                    **counters,
                    requests=len(turn_requests),
                    tools=total(turn_requests, "tools"),
                    multi=sum(int(task_request["tools"]) > 1 for task_request in turn_requests),
                    repeats=total(turn_requests, "repeated_read_args"),
                    total=total(turn_requests, "total"),
                    output=total(turn_requests, "output"),
                    cost=total(turn_requests, "cost"),
                )
            )
    return dict(versions=versions, pack=cov["pack"], trials=trials, turns=metrics)


def render(base, run):
    versions = run["versions"]
    metrics = run["turns"]
    old, new = (
        {trial_result["case"]: trial_result for trial_result in data["trials"]} for data in (base, run)
    )
    baseline_env = base["versions"]["environment"]
    env = versions["environment"]
    print("# Dev12 · TEA 单组复测与历史对照\n")
    print(
        "每题一次。历史环境",
        baseline_env["backend"],
        "，本轮",
        env["backend"],
        "。运行时和模型波动都可能影响差异。",
    )
    print("\n本轮代码指纹", env["code"])
    print("\n|题号|通过轮数 旧 → 新|新结果|计费请求 旧 → 新|费用 旧 → 新（元）|\n|---|---|---|---|---|")
    for case_id, previous in old.items():
        current = new[case_id]
        print(
            f"|{case_id}|{previous['passed_turns']} → {current['passed_turns']} / {previous['planned_turns']}|{current['reason']}|{previous['requests']} → {current['requests']}|{previous['cost']} → {current['cost']}|"
        )
    for name, index in (("旧版", old), ("新版", new)):
        trials = index.values()
        print(
            f"\n{name}通过 {total(trials, 'passed')}/{len(old)}，计费请求 {total(trials, 'requests')} 次，消耗 {total(trials, 'total'):,} Token，费用 {total(trials, 'cost')} 元。"
        )
    for label, before_value, after_value in (("新增通过", 0, 1), ("原通过题回退", 1, 0)):
        print(
            "\n" + label,
            "、".join(
                trial_id
                for trial_id in old
                if int(old[trial_id]["passed"]) == before_value
                and int(new[trial_id]["passed"]) == after_value
            )
            or "无",
        )
    print(
        "\n## 对齐旧版通过轮次\n\n只计任务请求。新版未通过对应轮次时，整组不报节省率。重复读参可能有必要，多工具回复也可能包含写操作。"
    )
    windows = [
        ("长流程", [trial_id for trial_id, trial in old.items() if trial["group"] == "long_horizon"]),
        (
            "历史未完成的压力题",
            [
                trial_id
                for trial_id, trial in old.items()
                if trial["group"] == "context_pressure" and not int(trial["passed"])
            ],
        ),
        ("旧版通过轮次", list(old)),
    ]
    for name, cases in windows:
        # 固定旧版已通过的前缀。新版少完成一轮也不能按更短路径计算节省。
        length = sum(int(old[trial_id]["passed_turns"]) for trial_id in cases)
        if not length:
            continue
        print(f"\n### {name} · {length} 轮")
        if any(int(new[trial_id]["passed_turns"]) < int(old[trial_id]["passed_turns"]) for trial_id in cases):
            print("\n未达到历史进度。")
            continue
        previous, current = (
            [row for trial_id in cases for row in data[trial_id][: int(old[trial_id]["passed_turns"])]]
            for data in (base["turns"], metrics)
        )
        print("\n|指标|旧|新|变化|\n|---|---:|---:|---:|")
        for label, key in zip(
            ("模型请求", "工具调用", "多工具回复", "同轮重复读参", "总 Token", "输出 Token", "费用（元）"),
            ("requests", "tools", "multi", "repeats", "total", "output", "cost"),
        ):
            before_value, after_value = total(previous, key), total(current, key)
            delta = f"{after_value / before_value - 1:+.1%}" if before_value else "—"
            print(f"|{label}|{before_value}|{after_value}|{delta}|")

    observed = [turn_stats for turns in metrics.values() for turn_stats in turns]
    measured = [row for row in observed if "read_batches" in row]
    print(f"\n## 新版客户端诊断\n\n有计数的轮次 {len(measured)}/{len(observed)}。缺失轮次不计入合计。")
    if measured:
        for key, label in COUNTERS.items():
            print(f"\n- {label} {total(measured, key)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--baseline", type=Path, default=Path(__file__).with_name("baseline.json"))
    args = parser.parse_args()
    base = load(args.baseline) if args.baseline.suffix == ".zip" else json.loads(args.baseline.read_bytes())
    render(base, load(args.results, base))
