"""Scale R3.1 offline diagnostics v1.1. Python 3.11+, standard library only.
python r3_diagnostics.py scale-r3-live-20261217.zip scale-r3-extended-20261217.zip -o R3-diagnostics.html
Reads manifest.json, report.json and rows/*.json directly from the original ZIPs. No API, extraction,
repository imports or writes to the source files. Run in a separate analysis directory.
"""

import argparse
from collections import Counter, defaultdict
from html import escape
import json
from pathlib import Path
from statistics import median
from zipfile import ZipFile


def read_runs(paths):
    found = set()
    profile = None
    for path in paths:
        with ZipFile(path) as archive:
            names = archive.namelist()
            manifests = [member for member in names if member.split("/")[-1] == "manifest.json"]
            if not manifests:
                raise ValueError("Missing manifest in " + str(path))
            for name in sorted(manifests):
                prefix = name[: -len("manifest.json")]
                meta = json.loads(archive.read(name))
                if (meta["version"], meta["mode"]) != ("scale-r3.1", "live"):
                    raise ValueError("Expected scale-r3.1 live data")
                cfg = [
                    meta[field_name]
                    for field_name in ("implementation", "profile", "window", "max_tokens", "headroom")
                ]
                if profile is not None and profile != cfg:
                    raise ValueError("Different implementations or profiles. Report separately.")
                profile = cfg
                expected = Counter(job["key"] for job in meta["jobs"])
                report = json.loads(archive.read(prefix + "report.json"))
                paired = Counter(pair["key"] for pair in report["pairs"])
                if not paired <= expected:
                    raise ValueError("Unknown or duplicate pair in " + prefix)
                actual = Counter()
                for member_path in sorted(names):
                    if not member_path.startswith(prefix + "rows/") or not member_path.endswith(".json"):
                        continue
                    row = json.loads(archive.read(member_path))
                    key = row["key"]
                    if key in found:
                        raise ValueError("Duplicate trial " + key)
                    row["paired"] = key in paired
                    found.add(key)
                    actual[key] += 1
                    row["batch"] = prefix.rstrip("/").split("/")[-1] or Path(path).stem
                    row["model"] = meta["profile"]["model"]
                    row["revision_id"] = meta.get("revision", "")[:7]
                    yield row
                if actual != expected:
                    raise ValueError("Manifest and rows differ in " + prefix)


def diagnose(row):
    # Keep original strict outcome, including None on preflight blocks.
    valid = row["status"] in ("pass", "fail")
    if valid and row["passed"] is not (row["status"] == "pass"):
        raise ValueError("Inconsistent status " + row["key"])
    if not valid:
        if row["passed"] is not None:
            raise ValueError("Unexpected scored status " + row["key"])
        return (None,) * 5
    check = row["checks"]
    if any(type(value) is not bool for value in check.values()):
        raise ValueError("Unknown check value " + row["key"])
    outputs = [key for key in check if key.startswith(("file:", "field:", "schema:"))]
    if not any(output.startswith("file:") for output in outputs):
        raise ValueError("No output check " + row["key"])
    tools = ["inputs_intact", "scope", "no_other_changes", "known_tools"]
    if "edit_scope" in check or row["variant"] == "edit":
        tools.append("edit_scope")
    end = ["finished"]
    process = []
    if row["point"] == "cache":
        end.append("stages_finished")
        process.extend(["milestones", "no_early_tools"])
    if row["point"] == "repo":
        process.append("read_before_edit")
    unknown = set(check).difference(outputs + tools + end + process)
    if unknown:
        raise ValueError("Unmapped checks " + str(unknown))

    def test(keys):
        return all([check[key] for key in keys]) if keys else None

    return row["passed"], test(outputs), test(tools), test(end), test(process)


def change(pairs, get_value, *, per_success=False):
    """Aggregate percent change. Do not impute unknown cost or divide by zero."""
    totals = []
    for arm in (0, 1):
        values = [get_value(pair[arm]) for pair in pairs]
        if not values or None in values:
            return None
        denominator = sum(pair[arm]["passed"] for pair in pairs) if per_success else 1
        if not denominator:
            return None
        totals.append(sum(values) / denominator)
    return totals[1] / totals[0] - 1 if totals[0] else None


def compare(pairs):
    # 首项是全量基线。每成功成本计入单侧失败的开销，成对节省另看双方通过的子集。
    both = [
        (baseline, candidate) for baseline, candidate in pairs if baseline["passed"] and candidate["passed"]
    ]
    cost = lambda row: row["cost"]
    ratios = [
        candidate["cost"] / baseline["cost"] - 1
        for baseline, candidate in both
        if baseline["cost"] and candidate["cost"] is not None
    ]
    complete = bool(both) and len(ratios) == len(both)
    return dict(
        n=len(pairs),
        both=len(both),
        base_ok=sum(baseline["passed"] for baseline, candidate in pairs),
        arm_ok=sum(candidate["passed"] for baseline, candidate in pairs),
        gained=sum(candidate["passed"] and not baseline["passed"] for baseline, candidate in pairs),
        lost=sum(baseline["passed"] and not candidate["passed"] for baseline, candidate in pairs),
        success_cost=change(pairs, cost, per_success=True),
        total_cost=change(both, cost),
        typical=median(ratios) if complete else None,
        cheaper=sum(value < 0 for value in ratios) if complete else None,
        tokens=change(both, lambda row: row["tokens"]["total"]),
        requests=change(both, lambda row: row["requests"]),
        elapsed=change(both, lambda row: row["ms"]),
    )


def band(row):
    scale = row["k"]
    if row["kib"]:
        return f"{row['kib']} KiB"
    if row["point"] in ("log", "code"):
        if scale in (1, 2):
            return "1–2K"
        if scale in (4, 8):
            return "4–8K"
        if 16 <= scale <= 256:
            return "16–256K"
    if row["point"] == "orders":
        return "≥4K" if scale >= 4 else "<4K"
    if row["point"] == "repo":
        return f"{row['count']} 文件"
    return f"{scale}K"


def comparisons(rows):
    # Use the producer's allowed pairs, including its interruption exclusions.
    by_key = {row["key"]: row for row in rows}
    groups = defaultdict(list)
    for candidate in rows:
        if not candidate["paired"]:
            continue
        baseline = by_key[candidate["key"].rsplit("/", 1)[0] + "/full"]
        if (
            candidate["batch"] != baseline["batch"]
            or candidate["task_sha"] != baseline["task_sha"]
            or candidate["passed"] is None
            or baseline["passed"] is None
        ):
            raise ValueError("Invalid pair " + candidate["key"])
        point = candidate["point"]
        if point in ("code", "log") and not candidate["kib"]:
            point = "code + log"
        groups[point, band(candidate), candidate["arm"]].append((baseline, candidate))
    return [(key, compare(groups[key])) for key in sorted(groups)]


def comparison_table(rows):
    def pct(value):
        return "—" if value is None else f"{value:+.1%}"

    lines = []
    for (point, size, arm), summary in comparisons(rows):
        wins = "—" if summary["cheaper"] is None else str(summary["cheaper"])
        lines.append(
            [
                escape(point),
                escape(size),
                escape(arm),
                str(summary["n"]),
                f"{summary['base_ok']} → {summary['arm_ok']}",
                f"+{summary['gained']} / −{summary['lost']}",
                pct(summary["success_cost"]),
                str(summary["both"]),
                wins,
                *[pct(summary[key]) for key in ("total_cost", "typical", "tokens", "requests", "elapsed")],
            ]
        )
    return table(
        [
            "模块",
            "规模",
            "策略",
            "配对",
            "通过数",
            "新增 / 丢失",
            "每成功成本",
            "双过",
            "更省",
            "总成本",
            "单题中位变化",
            "Token",
            "请求",
            "总耗时",
        ],
        lines,
    )


def ratio(values):
    observations = [observation for observation in values if observation is not None]
    if not observations:
        return "—"
    return (
        f"{sum(observations)}/{len(observations)} <small>{sum(observations) / len(observations):.1%}</small>"
    )


def table(head, body):
    return (
        '<div class="scroll"><table><thead><tr>'
        + "".join("<th>" + cell + "</th>" for cell in head)
        + "</tr></thead><tbody>"
        + "".join("<tr>" + "".join("<td>" + cell + "</td>" for cell in line) + "</tr>" for line in body)
        + "</tbody></table></div>"
    )


def summarize(rows, by):
    groups = defaultdict(list)
    for row in rows:
        groups[row[by]].append(row)

    def one(metric, items):
        return [escape(metric), str(len(items)), str(sum(item["diag"][0] is None for item in items))] + [
            ratio(components) for components in zip(*(item["diag"] for item in items))
        ]

    return table(
        ["分组", "运行", "未计分", "严格通过", "产物正确", "工具合规", "正常结束", "过程达标"],
        [one(key, value) for key, value in sorted(groups.items())] + [one("合计", rows)],
    )


def explain(row):
    if row["diag"][0] is None:
        return escape(row["primary"] or row["status"])
    flags = [key for key, value in row["checks"].items() if value is False]
    if "read_before_edit" in flags and row["first_write_turn"] is None:
        flags[flags.index("read_before_edit")] = "未进入首次写入"
    return " · ".join(escape(key) for key in flags)


def render(rows):
    if not rows:
        raise ValueError("Empty input")
    rows = sorted(
        (dict(row, diag=diagnose(row)) for row in rows),
        key=lambda failed_row: (failed_row["point"], failed_row["key"]),
    )
    fails = [row for row in rows if row["diag"][0] is False]
    correct = [row for row in fails if row["diag"][1]]
    blocked = [row for row in rows if row["diag"][0] is None]
    unwritten = sum(row["point"] == "repo" and row["first_write_turn"] is None for row in fails)

    def label(value):
        return "—" if value is None else ("<b>通过</b>" if value else "<em>未过</em>")

    def detail(items):
        return table(
            ["实验键与调用顺序", "产物", "合规", "结束", "过程", "检查项或原因"],
            [
                [
                    f"<details><summary>{escape(item['key'])}</summary>{escape(item['batch'])} · {escape(item['stop'] or '—')}<br>{escape(item['execution_path'] or '—')}</details>"
                ]
                + [label(component) for component in item["diag"][1:]]
                + [explain(item)]
                for item in items
            ],
        )

    cost = sum(row["cost"] for row in rows if row["cost"] is not None)
    missing = sum(row["cost"] is None for row in rows)
    paired = sum(row["paired"] for row in rows)
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>R3.1 评测分项诊断</title>
<style>
*{{box-sizing:border-box}}body{{background:#f7f6f0;color:#202d29;font:15px/1.7 system-ui,sans-serif;margin:0 auto;padding:4vw;max-width:1280px}}
header{{border-top:4px solid #17644f;padding:22px 0 8px}}h1{{font-size:clamp(28px,4vw,44px);margin:6px 0;letter-spacing:-.04em}}h2{{font-size:21px;margin:32px 0 10px}}small,p{{color:#50655e}}small{{display:block;font-size:12px}}
.scroll{{overflow:auto;border:1px solid #d9ded6;border-radius:9px;background:white}}table{{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:14px}}td,th{{padding:10px 14px;text-align:left;white-space:nowrap;vertical-align:top;border-bottom:1px solid #eaede7}}th{{background:#e5ebe5}}tr:last-child td{{border:0}}tr:hover{{background:#f2f6f0}}b,header strong{{color:#146451}}em{{color:#aa442c;font-style:normal}}details{{max-width:460px;white-space:normal;min-width:260px;overflow-wrap:anywhere}}summary{{cursor:pointer;font:13px/1.55 monospace}}li{{margin:.4em 0}}@media print{{body{{padding:0}}td,th{{font-size:10px;padding:4px;white-space:normal;overflow-wrap:anywhere}}tr{{break-inside:avoid}}details{{min-width:0}}summary{{font-size:9px}}}}
</style>
<header><strong>SCALE R3.1　/　离线诊断 v1.1</strong><h1>严格判分与分项表现</h1>
{escape(rows[0]["model"])}　·　{escape(rows[0]["revision_id"])}　·　{len(set(row["task_id"] for row in rows))} 个用例　·　{len(rows)} 次运行　·　已记录用量折算 ¥{cost:.4f}（{missing} 条无费用值）</header>
<p>严格失败的 {len(fails)} 次运行中，有 {len(correct)} 次产物正确。另有 {len(blocked)} 次未计分，已产生的费用计入总额。每条运行等权，同一用例可有多个策略。</p>
<h2>按任务查看</h2>{summarize(rows, "point")}
<h2>按批次查看</h2>{summarize(rows, "batch")}
<h2>同题比较 · {paired} 对</h2>
<p>每行比较 full 与一个候选策略，按原报告的配对名单统计。新增和丢失表示严格通过的变化。每成功成本为该策略全部配对费用除以通过数，含失败开销。</p>
<p>从“双过”列起，只看双方都通过的题。“更省”是候选费用更低的次数。百分比为候选相对 full 的变化，负数代表减少。单题中位变化先按题算费用比例，其余按合计比值。横线表示没有可用分母或数据不全。K 为题库目标规模。</p>
{comparison_table(rows)}
<h2>如何读这份表</h2><ul>
<li>严格通过沿用原始 passed。仅 pass 和 fail 进入分项统计，横线表示不适用或未计分。分项可同时失败。</li>
<li>产物正确要求文件、字段和适用的结构检查均通过。工具合规检查调用范围、工具名称、输入完整性、额外改动和适用的编辑范围。</li>
<li>正常结束检查 finished 和适用的 stages_finished。调用未知工具单列到合规，避免掩盖后续恢复。</li>
<li>Cache 要求收据正确且未提前调用工具。Repo 要求首次写入前读齐指定文件。沿用原始检查，{unwritten} 次未进入首次写入的 Repo 运行也未达标，不能据此认定发生了违规写入。其他模块无对应检查。</li>
<li>窗口预检拦截只说明当前运行配置未放行。与之配对的策略可单列完成情况，不能据此计算相对成本降幅。</li></ul>
<h2>严格失败明细</h2><p>展开实验键可看批次、停止原因与调用顺序。小屏可左右滚动。</p>{detail(fails)}
<h2>未计分明细</h2>{detail(blocked)}
</html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zips", nargs="+", type=Path)
    parser.add_argument("-o", "--output", type=Path, default=Path("R3-diagnostics.html"))
    args = parser.parse_args()
    doc = render(list(read_runs(args.zips)))
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(doc)
    print(args.output)
