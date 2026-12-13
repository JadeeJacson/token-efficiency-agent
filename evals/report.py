"""聚合与配对比较。任务等权，区分模型失败和基础设施错误。"""
import json
import math
from collections import defaultdict
from statistics import mean

from agent.metrics import sums


def group_by(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return groups


def summary(rows):
    valid = [r for r in rows if r["status"] != "error"]
    tasks = group_by(valid, "id")
    wins = sum(r["passed"] for r in valid)
    # 同一道题有 n 次独立尝试，其中 c 次成功。无放回抽 k 次。
    rates = {}
    if tasks:
        n_min = min(map(len, tasks.values()))
        for k in sorted({1, 3, 5, n_min}):
            if k > n_min:
                continue
            any_k, all_k = [], []
            for trials in tasks.values():
                n = len(trials)
                c = sum(t["passed"] for t in trials)
                any_k.append(1 - math.comb(n - c, k) / math.comb(n, k))
                all_k.append(math.comb(c, k) / math.comb(n, k))
            rates[f"pass@{k}"] = mean(any_k)
            rates[f"pass^{k}"] = mean(all_k)
    usage = sums([r["tokens"] for r in valid])
    latencies = sorted(r["ms"] for r in valid)
    return dict(trials=len(rows), errors=len(rows)-len(valid), tasks=len(tasks),
                passed=wins, success=wins/len(valid) if valid else None,
                rates=rates, tokens=usage,
                tokens_per_success=usage["total"]/wins if wins and usage["total"] is not None else None,
                p95_ms=latencies[math.ceil(.95*len(valid))-1] if valid else None,
                mean_turns=mean(r["turns"] for r in valid) if valid else None,
                mean_tools=mean(r["tools"] for r in valid) if valid else None,
                repeated_trials=sum(bool(r.get("repeated_turns")) for r in valid),
                warnings=sum(r.get("warnings", 0) for r in valid),
                denied=sum(r.get("denied", 0) for r in valid),
                truncated=sum(r.get("truncated", 0) for r in valid),
                by_group={g: {"passed": sum(t["passed"] for t in ts), "valid": len(ts)}
                          for g, ts in group_by(valid, "group").items()})


def show(stats):
    total = stats["tokens"]["total"]
    cost = stats["tokens_per_success"]
    average = "?" if cost is None else f"{cost:,.1f}"
    print(f"通过 {stats['passed']}/{stats['trials']-stats['errors']} · 运行错误 {stats['errors']} · "
          f"Token {total if total is not None else '?'} · 每次成功摊销 {average} · P95 {stats['p95_ms']} ms")
    print(f"重复调用的任务尝试 {stats['repeated_trials']} · 触发提醒 {stats['warnings']} · "
          f"拒绝 {stats['denied']} · 工具截断 {stats['truncated']}")
    print("  ".join(f"{key} {value:.1%}" for key, value in stats["rates"].items()))


def compare(left, right):
    def read(path):
        return json.loads((path / "report.json").read_text(encoding="utf-8"))
    a, b = read(left), read(right)
    for key in ("suite_sha", "grader_sha", "ids", "repeat", "offline"):
        if a["config"][key] != b["config"][key]:
            raise ValueError(f"{key} 不一致，不能直接比较")
    for report in (a, b):
        if report["summary"]["errors"] or not report["complete"]:
            raise ValueError("存在运行错误或缺失的 trial，请先查看报告并复测")
    print("配置差异")
    for k, v in a["config"].items():
        if v != b["config"].get(k):
            print(f"  {k}  {v} → {b['config'].get(k)}")
    for name, report in ((left, a), (right, b)):
        print(name)
        show(report["summary"])
    changes = {}
    x, y = [group_by(r["trials"], "id") for r in (a, b)]
    for key in x:
        delta = mean(t["passed"] for t in y[key]) - mean(t["passed"] for t in x[key])
        if delta:
            changes[key] = delta
            print(f"{key:22s} {delta:+.1%}")
    print(f"改善 {sum(d>0 for d in changes.values())}  退化 {sum(d<0 for d in changes.values())}"
          f"  持平 {len(x)-len(changes)}  （按题统计，非显著性检验）")
    return changes
