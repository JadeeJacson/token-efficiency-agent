"""Offline Dev12 comparison. Run with a new single-system results.zip."""

import csv
import io
import json
from decimal import Decimal as D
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
    return sum((D(r[key]) for r in rows), D(0))


def load(path, base=None):
    with ZipFile(path) as z:
        require(len(z.namelist()) == len(set(z.namelist())), "重复文件名")

        def rows(name):
            return list(csv.DictReader(io.StringIO(z.read(name + ".csv").decode("utf-8-sig"))))

        v = json.loads(z.read("versions.json"))
        cov = json.loads(z.read("coverage.json"))
        trials, rounds, req, bills = map(rows, ("trials", "rounds", "requests", "usage"))
    plan = v["plan"]
    cases = plan["cases"]
    expected = [(c["id"], sys) for c in cases for sys in c["system_order"]]
    require(
        len(expected) == len(set(expected)) == plan["planned_trials"]
        and len({c["id"] for c in cases}) == len(cases) > 0,
        "试次顺序",
    )
    require([(t["case"], t["system"]) for t in trials] == expected, "题目")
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
            cases=[dict(c, system_order=["tea"]) for c in prev["plan"]["cases"]],
        )
        require(
            cov["pack"] == base["pack"]
            and plan == target
            and all(v[k] == prev[k] for k in ("model", "prices", "reasoning_effort", "max_output_tokens")),
            "题序、模型、价格、配置",
        )
        flags = v["environment"].get("tea_flags", {})
        require(
            all(
                flags.get(k) is True
                for k in ("batch_reads", "verify_writes", "stable_history", "stable_requests")
            ),
            "新版开关",
        )
    else:
        require(all(set(c["system_order"]) == {"tea", "pi", "mcode", "dsh"} for c in cases), "四方基线")
    for table in rounds, req, bills:
        require(all((r["case"], r["system"]) in expected for r in table), "系统")
    trials, rounds, req, bills = (
        [r for r in table if r["system"] == "tea"] for table in (trials, rounds, req, bills)
    )
    meta = {c["id"]: c for c in cases}
    metrics = {}
    p = {k: D(a) for k, a in v["prices"].items()}
    for t in trials:
        c = t["case"]
        rr, qq, bb = ([r for r in table if r["case"] == c] for table in (rounds, req, bills))
        n = int(t["passed_turns"])
        require(
            t["group"] == meta[c]["group"]
            and t["split"] == "dev"
            and int(t["planned_turns"]) == meta[c]["rounds"]
            and t["reason"] in ("pass", "artifact_failed", "reply_failed", "budget")
            and not int(t["metric_errors"]),
            c,
        )
        require(
            0 < len(rr) == int(t["attempted_turns"]) <= int(t["planned_turns"])
            and [int(r["turn"]) for r in rr] == list(range(1, len(rr) + 1))
            and [r["status"] == "passed" for r in rr] == [True] * n + [False] * (len(rr) - n)
            and len(rr) - n in (0, 1)
            and all(r["write_scope"] == "True" for r in rr[:n])
            and int(t["passed"]) == int(t["reason"] == "pass") == int(n == int(t["planned_turns"])),
            c + " 判分",
        )
        require(
            len({b["seq"] for b in bb}) == len(bb) == int(t["requests"]) <= 80
            and total(bb, "amount") == D(t["cost"]) <= 1
            and all(total(bb, k) == D(t[k]) for k in ("total", "input", "output", "cached"))
            and int(t["total"]) <= (3600000 if t["group"].startswith("context_") else 1200000),
            c + " 账本",
        )
        for b in bb:
            i, h, o = (int(b[k]) for k in ("input", "cached", "output"))
            require(
                0 <= h <= i
                and o >= 0
                and i + o == int(b["total"])
                and (p["input"] * (i - h) + p["cached"] * h + p["output"] * o) / 1000000 == D(b["amount"]),
                c + " 费用",
            )
        task = {b["seq"]: b for b in bb if b["kind"] == "task"}
        require(len(qq) == len(task) and {r["seq"] for r in qq} == set(task), c + " 任务请求")
        for r in qq:
            b = task[r["seq"]]
            require(
                1 <= int(r["turn"]) <= len(rr)
                and D(r["cost"]) == D(b["amount"])
                and all(r[k] == b[k] for k in ("input", "output", "cached", "total")),
                c + " 逐请求用量",
            )
        metrics[c] = []
        for turn in rr:
            a = [r for r in qq if r["turn"] == turn["turn"]]
            counters = {}
            if base is not None and turn["status"] != "cli_failed":
                for k in COUNTERS:
                    require(turn.get(k, "").isdigit() and int(turn[k]) <= 1000000, c + " 计数")
                    counters[k] = int(turn[k])
            metrics[c].append(
                dict(
                    **counters,
                    requests=len(a),
                    tools=total(a, "tools"),
                    multi=sum(int(r["tools"]) > 1 for r in a),
                    repeats=total(a, "repeated_read_args"),
                    total=total(a, "total"),
                    output=total(a, "output"),
                    cost=total(a, "cost"),
                )
            )
    return dict(versions=v, pack=cov["pack"], trials=trials, turns=metrics)


def render(base, run):
    v = run["versions"]
    metrics = run["turns"]
    old, new = ({t["case"]: t for t in data["trials"]} for data in (base, run))
    oldenv = base["versions"]["environment"]
    env = v["environment"]
    print("# Dev12 · TEA 单组复测与历史对照\n")
    print(
        "每题一次。历史环境", oldenv["backend"], "，本轮", env["backend"], "。运行时和模型波动都可能影响差异。"
    )
    print("\n本轮代码指纹", env["code"])
    print("\n|题号|通过轮数 旧 → 新|新结果|计费请求 旧 → 新|费用 旧 → 新（元）|\n|---|---|---|---|---|")
    for c, a in old.items():
        b = new[c]
        print(
            f"|{c}|{a['passed_turns']} → {b['passed_turns']} / {a['planned_turns']}|{b['reason']}|{a['requests']} → {b['requests']}|{a['cost']} → {b['cost']}|"
        )
    for name, index in (("旧版", old), ("新版", new)):
        t = index.values()
        print(
            f"\n{name}通过 {total(t, 'passed')}/{len(old)}，计费请求 {total(t, 'requests')} 次，消耗 {total(t, 'total'):,} Token，费用 {total(t, 'cost')} 元。"
        )
    for label, x, y in (("新增通过", 0, 1), ("原通过题回退", 1, 0)):
        print(
            "\n" + label,
            "、".join(c for c in old if int(old[c]["passed"]) == x and int(new[c]["passed"]) == y) or "无",
        )
    print(
        "\n## 对齐旧版通过轮次\n\n只计任务请求。新版未通过对应轮次时，整组不报节省率。重复读参可能有必要，多工具回复也可能包含写操作。"
    )
    windows = [
        ("长流程", [c for c, t in old.items() if t["group"] == "long_horizon"]),
        (
            "历史未完成的压力题",
            [c for c, t in old.items() if t["group"] == "context_pressure" and not int(t["passed"])],
        ),
        ("旧版通过轮次", list(old)),
    ]
    for name, cases in windows:
        length = sum(int(old[c]["passed_turns"]) for c in cases)
        if not length:
            continue
        print(f"\n### {name} · {length} 轮")
        if any(int(new[c]["passed_turns"]) < int(old[c]["passed_turns"]) for c in cases):
            print("\n未达到历史进度。")
            continue
        a, b = (
            [r for c in cases for r in data[c][: int(old[c]["passed_turns"])]]
            for data in (base["turns"], metrics)
        )
        print("\n|指标|旧|新|变化|\n|---|---:|---:|---:|")
        for label, k in zip(
            ("模型请求", "工具调用", "多工具回复", "同轮重复读参", "总 Token", "输出 Token", "费用（元）"),
            ("requests", "tools", "multi", "repeats", "total", "output", "cost"),
        ):
            x, y = total(a, k), total(b, k)
            delta = f"{y / x - 1:+.1%}" if x else "—"
            print(f"|{label}|{x}|{y}|{delta}|")

    observed = [r for turns in metrics.values() for r in turns]
    measured = [r for r in observed if "read_batches" in r]
    print(f"\n## 新版客户端诊断\n\n有计数的轮次 {len(measured)}/{len(observed)}。缺失轮次不计入合计。")
    if measured:
        for k, label in COUNTERS.items():
            print(f"\n- {label} {total(measured, k)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("--baseline", type=Path, default=Path(__file__).with_name("baseline.json"))
    args = parser.parse_args()
    base = load(args.baseline) if args.baseline.suffix == ".zip" else json.loads(args.baseline.read_bytes())
    render(base, load(args.results, base))
