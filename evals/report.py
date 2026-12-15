"""聚合与配对比较。任务等权，区分模型失败和基础设施错误。"""
import json
import math
from collections import defaultdict
from statistics import mean

from agent.metrics import cost as usage_cost, sums
from .tasks import dimensions


def group_by(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[row[field]].append(row)
    return groups


def summary(rows, prices=None):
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
    # 维度聚合：每个维度只统计有适用 check 的 trial，不适用的不进分母。
    dims = {}
    cross = {"difficulty": {}, "family": {}, "layer": {}}
    for row in valid:
        row_dims = row.get("dimensions") or dimensions(row.get("checks", {}))
        for name, ok in row_dims.items():
            dims.setdefault(name, [0, 0])
            dims[name][0] += ok
            dims[name][1] += 1
            for axis in cross:
                key = row.get(axis)
                if key:
                    bucket = cross[axis].setdefault(key, {}).setdefault(name, [0, 0])
                    bucket[0] += ok
                    bucket[1] += 1
    usage = sums([r["tokens"] for r in valid])
    cached_fraction = (usage["cached"] / usage["input"]
                       if usage["cached"] is not None and usage["input"] else None)
    # 有效成本：缓存命中按 cached 单价折算，输出按 output 单价。
    # prices 未声明或 usage 不完整时为 None，不拿猜测填充。
    cost = usage_cost(usage, prices)
    latencies = sorted(r["ms"] for r in valid)
    return dict(trials=len(rows), errors=len(rows)-len(valid), tasks=len(tasks),
                passed=wins, success=wins/len(valid) if valid else None,
                rates=rates, tokens=usage,
                tokens_per_success=usage["total"]/wins if wins and usage["total"] is not None else None,
                cached_fraction=cached_fraction, cost=cost,
                cost_per_success=cost/wins if wins and cost is not None else None,
                p50_ms=latencies[math.ceil(.50*len(valid))-1] if valid else None,
                p95_ms=latencies[math.ceil(.95*len(valid))-1] if valid else None,
                mean_turns=mean(r["turns"] for r in valid) if valid else None,
                mean_main_turns=(mean(r["main_turns"] for r in valid)
                                 if valid and all("main_turns" in r for r in valid) else None),
                summary_calls=sum(r.get("summary_calls", 0) for r in valid),
                role_tokens={role: sums([r["role_tokens"][role] for r in valid
                                         if r.get("role_tokens", {}).get(role)])
                             for role in ("main", "summary", "child")},
                policy={key: sum(r.get("policy", {}).get(key, 0) or 0 for r in valid)
                        for key in ("result_original_chars", "result_visible_chars",
                                    "result_omitted_chars", "preview_refs", "fetch_calls",
                                    "fetch_success", "search_calls", "search_hits",
                                    "summary_generations", "summary_fallbacks")},
                by_difficulty={g: {"passed": sum(t["passed"] for t in ts), "valid": len(ts)}
                               for g, ts in group_by([r for r in valid if r.get("difficulty")],
                                                     "difficulty").items()},
                by_family={g: {"passed": sum(t["passed"] for t in ts), "valid": len(ts)}
                           for g, ts in group_by([r for r in valid if r.get("family")],
                                                 "family").items()},
                by_layer={g: {"passed": sum(t["passed"] for t in ts), "valid": len(ts)}
                          for g, ts in group_by([r for r in valid if r.get("layer")],
                                                "layer").items()},
                cross_dimensions={axis: {key: {d: {"passed": p, "valid": v}
                                               for d, (p, v) in values.items()}
                                         for key, values in groups.items()}
                                  for axis, groups in cross.items()},
                mean_tools=mean(r["tools"] for r in valid) if valid else None,
                repeated_trials=sum(bool(r.get("repeated_turns")) for r in valid),
                warnings=sum(r.get("warnings", 0) for r in valid),
                denied=sum(r.get("denied", 0) for r in valid),
                truncated=sum(r.get("truncated", 0) for r in valid),
                by_group={g: {"passed": sum(t["passed"] for t in ts), "valid": len(ts)}
                          for g, ts in group_by(valid, "group").items()},
                dimensions={d: {"passed": p, "valid": v} for d, (p, v) in dims.items()})


def show(stats):
    total = stats["tokens"]["total"]
    cost = stats["tokens_per_success"]
    average = "?" if cost is None else f"{cost:,.1f}"
    print(f"通过 {stats['passed']}/{stats['trials']-stats['errors']} · 运行错误 {stats['errors']} · "
          f"Token {total if total is not None else '?'} · 每次成功摊销 {average} · P95 {stats['p95_ms']} ms")
    print(f"重复调用的任务尝试 {stats['repeated_trials']} · 触发提醒 {stats['warnings']} · "
          f"拒绝 {stats['denied']} · 工具截断 {stats['truncated']}")
    print("  ".join(f"{key} {value:.1%}" for key, value in stats["rates"].items()))
    if stats.get("cached_fraction") is not None:
        line = f"缓存命中 {stats['cached_fraction']:.1%}"
        if stats.get("cost") is not None:
            line += f" · 成本 ¥{stats['cost']:.4f}"
            if stats.get("cost_per_success") is not None:
                line += f" · 每次成功 ¥{stats['cost_per_success']:.4f}"
        print(line)
    if stats.get("dimensions"):
        print("维度 " + "  ".join(f"{d} {v['passed']}/{v['valid']}"
                                  for d, v in stats["dimensions"].items()))


def controls(cfg):
    """Keep effective settings, flatten nested options and omit display-only labels."""
    ignored = {"created", "experiment", "tags"}
    def walk(items, prefix=""):
        for key, value in items.items():
            if not prefix and key in ignored:
                continue
            if isinstance(value, dict):
                yield from walk(value, prefix + key + ".")
            else:
                yield prefix + key, value
    return dict(walk(cfg))


def compare(left, right, vary=None):
    def read(path):
        return json.loads((path / "report.json").read_text(encoding="utf-8"))
    from .provenance import check_versions
    a, b = read(left), read(right)
    check_versions(a["config"], b["config"])
    for key in ("suite_sha", "grader_sha", "ids", "repeat", "offline"):
        if a["config"][key] != b["config"][key]:
            raise ValueError(f"{key} 不一致，不能直接比较")
    for report in (a, b):
        if report["summary"]["errors"] or not report["complete"]:
            raise ValueError("存在运行错误或缺失的 trial，请先查看报告并复测")
        cfg = report["config"]
        expected = {(key, i) for key in cfg["ids"] for i in range(1, cfg["repeat"]+1)}
        actual = [(r["id"], r["trial"]) for r in report["trials"]]
        if set(actual) != expected or len(actual) != len(expected) or any(r.get("error") for r in report["trials"]):
            raise ValueError("有重复、缺失或无效的 trial")
        for row in report["trials"]:
            checks = row.get("checks", {})
            if None in checks.values() and row["passed"] != all(ok is not False for ok in checks.values()):
                raise ValueError(f"{row['id']} 的历史判分与不适用项口径不符，请先复核")
    if any(a["config"].get(k) != b["config"].get(k) for k in
           ("core_sha", "toolset_sha", "runner_sha", "policy_sha", "environment", "agent_version")):
        print("实现或环境不同，仅作描述性对照，请核对实验变量")
    left_cfg, right_cfg = controls(a["config"]), controls(b["config"])
    missing = object()
    changed = {k for k in left_cfg.keys() | right_cfg.keys()
               if left_cfg.get(k, missing) != right_cfg.get(k, missing)}
    print("配置差异")
    for key in sorted(changed):
        print(f"  {key}  {left_cfg.get(key)} → {right_cfg.get(key)}")
    if vary and changed != set(vary):
        raise ValueError("实际变化与 --vary 声明不符，实际为 " + (", ".join(sorted(changed)) or "无变化"))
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
