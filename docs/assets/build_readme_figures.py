"""Render bilingual repository figures and metric tables from checked-in evidence.

Run with Python 3.11+ from any directory. No plotting packages or API credentials.
"""

import csv
from dataclasses import dataclass
from html import escape
import json
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE.parents[1] / "eval-runs"
CC = ARCHIVE / "controlcode"
FIRST = CC / "round2-dev12-full-20261226"
RETEST = CC / "round2-tea-only-20261227"
INK, MUTED, LINE = "#142f44", "#435e70", "#d9e3e8"
TEAL, BLUE, RUST = "#007565", "#35639b", "#a44220"
BASE, PALE = "#7892ad", "#e9eff3"


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def total(rows, field):
    return sum(int(r[field]) for r in rows)


@dataclass(frozen=True)
class Score:
    n: int
    passed: int
    calls: int
    prompt: int
    cached: int
    output: int

    def __post_init__(self):
        if not (0 <= self.passed <= self.n and self.n > 0 and 0 <= self.cached <= self.prompt):
            raise ValueError(self)

    @property
    def tokens(self):
        return self.prompt + self.output

    @property
    def hit(self):
        return self.cached / self.prompt

    @property
    def result(self):
        return f"{self.passed}/{self.n}"

    @classmethod
    def trials(cls, rows):
        rc1 = "input_tokens" in rows[0]
        score = cls(
            total(rows, "trials") if "trials" in rows[0] else len(rows),
            total(rows, "strict" if "strict" in rows[0] else "passed"),
            total(rows, "requests"),
            total(rows, "input_tokens" if rc1 else "input"),
            total(rows, "cached"),
            total(rows, "output_tokens" if rc1 else "output"),
        )
        key = "tokens" if rc1 else "total"
        if key in rows[0] and total(rows, key) != score.tokens:
            raise ValueError("Token total does not match input + output")
        return score


def arms(rows, names, **where):
    selected = [r for r in rows if r.get("valid", "1") == "1" and all(r[k] == v for k, v in where.items())]
    return [Score.trials([r for r in selected if r["arm"] == a]) for a in names.split()]


def studies():
    report = json.loads((ARCHIVE / "recovery-memory/recovery-memory-20261219.json").read_bytes())

    def recovery(batch, names):
        values = report["batches"]["r62-r72.2/" + batch]["metrics"]["all"]
        return [
            Score(
                v["n"],
                v["strict"],
                v["requests"],
                v["usage"]["input"],
                v["usage"]["cached"],
                v["usage"]["output"],
            )
            for v in (values[name] for name in names.split())
        ]

    return [
        (
            "R4",
            "读取路由",
            "Read routing",
            "full → adaptive",
            arms(read(ARCHIVE / "scale-r4-live-20261217/trials.csv"), "full adaptive", stage="holdout"),
        ),
        (
            "R5A",
            "工具发现",
            "Tool discovery",
            "baseline → candidate",
            arms(read(ARCHIVE / "r5a-live-20261217/trials.csv"), "baseline candidate", stage="holdout"),
        ),
        (
            "R5A.5",
            "快照回查",
            "Snapshot access",
            "plain → gate_hint",
            arms(read(ARCHIVE / "r5a5-live-20261218/trials.csv"), "plain gate_hint", stage="snapshot"),
        ),
        (
            "R5B",
            "结束提醒",
            "Stop reminder",
            "off → end",
            arms(read(ARCHIVE / "r5b-dev-20261218/trials.csv"), "off end", stage="timing"),
        ),
        (
            "R5B.5",
            "交付检查",
            "Delivery checks",
            "off → candidate",
            arms(read(ARCHIVE / "r5b5-live-20261218/trials.csv"), "off candidate", stage="holdout"),
        ),
        (
            "R6.2",
            "中断恢复",
            "Recovery",
            "status-split-v2 → status-action",
            recovery("r62-holdout", "status-split-v2 status-action"),
        ),
        (
            "R7.2",
            "跨会话记忆",
            "Session memory",
            "all-valid → latest-schema-v2",
            recovery("r72-holdout", "all-valid latest-schema-v2"),
        ),
        (
            "RM512",
            "选择性加载",
            "Memory loading",
            "B → C",
            arms(read(ARCHIVE / "recovery-memory/rm512.csv"), "B C", panel="main"),
        ),
    ]


def runtime():
    data = read(ARCHIVE / "runtime-v1/panels.csv")
    for key, zh, en, names in (
        ("R", "双文件维护", "Two-file updates", "write choice"),
        ("C", "历史压缩", "History compression", "full reserve"),
        ("E", "精确编辑", "Targeted editing", "write choice"),
        ("F", "流程编排", "Orchestration", "batch flow"),
        ("P", "规划", "Planning", "direct board"),
        ("D", "委派", "Delegation", "solo cited"),
        ("H", "观测提示", "Observability", "local exception"),
        ("L", "配置过滤", "Config filtering", "all scoped"),
    ):
        yield (
            key,
            zh,
            en,
            names.replace(" ", " → "),
            arms(data, names, phase="holdout", group=key, bucket="paired"),
        )


def systems():
    base = read(FIRST / "trials.csv")
    for label, code in (
        ("Pi", "pi"),
        ("TEA", "tea"),
        ("DeepSeek Harness", "dsh"),
        ("MiniMax Code", "mcode"),
        ("TEA · original", "tea"),
    ):
        rows = read(RETEST / "trials.csv") if label == "TEA" else [r for r in base if r["system"] == code]
        yield label, rows, Score.trials(rows)


class Figure:
    def __init__(self, zh, tag, title, subtitle, height):
        self.zh = zh
        self.lines = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="1040" height="{height}" viewBox="0 0 1040 {height}" role="img">',
            f"<title>{escape(title)}</title><desc>{escape(subtitle)}</desc>",
            '<g font-family="Inter, Segoe UI, Arial, Noto Sans CJK SC, Microsoft YaHei, sans-serif" style="font-variant-numeric:tabular-nums">',
        ]
        self.box(1, 1, 1038, height - 2, "#f7fafb", 16, LINE)
        self.box(28, 27, 6, 49, TEAL, 3)
        self.text(49, 46, title, 26, INK, 700)
        self.text(49, 75, subtitle, 16, MUTED)
        self.text(1010, 43, tag, 15, TEAL, 700, "end")

    def box(self, x, y, w, h, fill, r=0, stroke="none"):
        self.lines.append(
            f'<rect x="{x}" y="{y}" width="{w:.2f}" height="{h}" rx="{r}" fill="{fill}" stroke="{stroke}"/>'
        )

    def text(self, x, y, value, size=18, color=INK, weight=400, anchor="start"):
        self.lines.append(
            f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" font-weight="{weight}" fill="{color}">{escape(str(value))}</text>'
        )

    def save(self, name):
        path = HERE / (name + (".zh" if self.zh else "") + ".svg")
        path.write_text("\n".join(self.lines + ["</g></svg>", ""]), encoding="utf-8", newline="\n")


def architecture(zh):
    tr = lambda cn, en: cn if zh else en
    f = Figure(
        zh,
        "TEA    /    01",
        tr("评测台如何运行一次实验", "How a trial runs"),
        tr(
            "同一组输入交给不同策略。执行端只看公开材料，验收端独立检查结果。",
            "Arms receive the same inputs. The runner sees public material while a separate grader checks delivery.",
        ),
        498,
    )
    for i, (title, items) in enumerate(
        [
            (
                tr("固定实验条件", "Freeze the plan"),
                [
                    tr("题面与初始文件", "Tasks and fixtures"),
                    tr("策略、种子与顺序", "Arms, seeds and order"),
                    tr("模型与预算上限", "Model and limits"),
                ],
            ),
            (
                tr("隔离执行", "Run in isolation"),
                [
                    tr("工作区与会话", "Workspace and session"),
                    tr("模型、工具与权限", "Model, tools and policy"),
                    tr("外部更新与故障", "Updates and faults"),
                ],
            ),
            (
                tr("逐轮验收", "Grade each turn"),
                [
                    tr("文件差异与语义", "Files and semantics"),
                    tr("写入范围与副作用", "Scope and side effects"),
                    tr("过程证据与停止原因", "Evidence and stops"),
                ],
            ),
            (
                tr("复核与比较", "Audit and compare"),
                [
                    tr("用量与请求对账", "Usage reconciliation"),
                    tr("同题配对与反例", "Pairs and regressions"),
                    tr("版本指纹与复算", "Versions and replay"),
                ],
            ),
        ]
    ):
        x = 28 + 253 * i
        f.box(x, 106, 225, 180, "#fff", 11, LINE)
        f.text(x + 15, 137, f"0{i + 1}", 15, TEAL, 700)
        f.text(x + 15, 168, title, 20, INK, 700)
        for j, value in enumerate(items):
            f.text(x + 15, 201 + 30 * j, value, 16, MUTED)
        if i < 3:
            f.text(x + 239, 204, "→", 23, TEAL, 700, "middle")
    f.box(28, 310, 984, 161, INK, 11)
    for j, (key, label, detail) in enumerate(
        [
            (
                "evals / lab",
                tr("共享执行循环", "Shared loop"),
                tr(
                    "Mini 与 Control Code · 文件任务和内存实验",
                    "Mini and Control Code on files or in-memory tasks",
                ),
            ),
            (
                "runtime_bench",
                tr("独立工程环境", "Runtime benchmark"),
                tr(
                    "独立工具、调度与判分 · 八个工程模块",
                    "Separate tools, scheduling and grading for eight modules",
                ),
            ),
            (
                "control_round2",
                tr("原生命令行", "Native CLI clients"),
                tr(
                    "四套系统保留各自工具 · 主持端统一计量与验收",
                    "Four native toolsets with host-side metering and grading",
                ),
            ),
        ]
    ):
        y = 347 + j * 51
        f.text(48, y, key, 17, "#7ce0ce", 700)
        f.text(245, y, label, 17, "#fff", 700)
        f.text(473, y, detail, 16, "#d7e6ef")
        if j < 2:
            f.box(48, y + 16, 940, 1, "#35556a")
    f.save("architecture")


def paired(zh, rows, engineering):
    tr = lambda cn, en: cn if zh else en
    title = (
        tr("工程留验  ·  八种运行时取舍", "Eight runtime trade-offs")
        if engineering
        else tr("策略对照  ·  从文件读取到记忆恢复", "From file reads to memory and recovery")
    )
    f = Figure(
        zh,
        "TEA    /    03" if engineering else "TEA    /    02",
        title,
        tr(
            "每行上方是基线，下方是候选。条长表示严格通过率，右侧显示整组用量。",
            "Each row shows baseline above candidate. Bars show strict pass rate. Usage covers all trials.",
        ),
        170 + len(rows) * 77,
    )
    for x, label in [
        (40, tr("模块与策略", "Study and arms")),
        (326, tr("严格通过", "Strict passes")),
        (673, tr("总 Token", "Total tokens")),
        (829, tr("请求", "Requests")),
        (985, tr("缓存命中", "Cache hit")),
    ]:
        f.text(x, 116, label, 16, MUTED, 600, "start" if x < 500 else "end")
    for i, (key, cn, en, policy, scores) in enumerate(rows):
        y = 127 + i * 77
        a, b = scores
        if a.n != b.n:
            raise ValueError("Unequal arm sizes")
        f.box(27, y, 986, 73, "#fff" if i % 2 == 0 else "#edf3f6", 6)
        f.text(40, y + 29, key + "   " + tr(cn, en), 18, INK, 700)
        f.text(40, y + 55, policy, 15, MUTED)
        for j, s in enumerate(scores):
            top = y + 18 + 28 * j
            color = (RUST if b.passed < a.passed else TEAL) if j else BASE
            f.box(326, top, 139, 11, PALE, 4)
            f.box(326, top, 139 * s.passed / s.n, 11, color, 4)
            for x, v in [(536, s.result), (673, f"{s.tokens:,}"), (829, s.calls), (985, f"{s.hit:.1%}")]:
                f.text(x, top + 12, v, 17, INK if j else MUTED, 700 if j else 400, "end")
    f.text(
        40,
        149 + len(rows) * 77,
        tr(
            "橙色表示候选通过数下降。缓存命中率按输入 Token 加权，各行题集独立。",
            "Orange marks a drop in passes. Cache hit rate is token-weighted. Compare within rows only.",
        ),
        15,
        MUTED,
    )
    f.save("runtime" if engineering else "efficiency")


def delivery(zh):
    tr = lambda cn, en: cn if zh else en
    f = Figure(
        zh,
        "TEA    /    04",
        tr(
            "Control Code  ·  核验和补读能多交付几次？",
            "Control Code  ·  Does verification improve delivery?",
        ),
        tr(
            "RC1 开发回归，每组 14 题 × 3 次采样。条长分别表示通过率和整组 Token。",
            "RC1 development regression. Each arm ran 14 tasks three times. Bars show pass rate and total tokens.",
        ),
        342,
    )
    scores = arms(read(CC / "round1-release-live.csv"), "control verified direct")
    for x, label in [
        (43, tr("策略", "Arm")),
        (257, tr("严格通过", "Strict passes")),
        (556, tr("总 Token", "Total tokens")),
        (935, tr("请求", "Requests")),
    ]:
        f.text(x, 120, label, 16, MUTED, 600)
    for i, (name, s) in enumerate(
        zip(
            [
                tr("原版", "Original"),
                tr("仅核验", "Verify only"),
                tr("核验 + 直接补读", "Verify + direct read"),
            ],
            scores,
        )
    ):
        y = 137 + 56 * i
        f.box(28, y, 984, 51, "#fff" if i < 2 else "#e2f3ef", 7)
        f.text(43, y + 33, name, 18, INK, 600)
        for x, ratio, value, color in [
            (257, s.passed / s.n, s.result, TEAL),
            (556, s.tokens / max(a.tokens for a in scores), f"{s.tokens:,}", BLUE),
        ]:
            f.box(x, y + 19, 184, 13, PALE, 5)
            f.box(x, y + 19, 184 * ratio, 13, color, 5)
            f.text(x + 201, y + 32, value, 18, INK, 700)
        f.text(981, y + 32, s.calls, 18, INK, 600, "end")
    f.text(
        43,
        325,
        tr("每组独立统计。每个成功试次分摊的 Token 依次为", "Tokens per success, including failed attempts")
        + "   "
        + "    /    ".join(f"{s.tokens / s.passed:,.0f}" for s in scores),
        16,
        MUTED,
    )
    f.save("rc1")


GROUPS = ["repository", "execute_repair", "large_data", "long_horizon", "boundary", "context_pressure"]


def dev12(zh, results):
    tr = lambda cn, en: cn if zh else en
    f = Figure(
        zh,
        "TEA    /    05",
        tr("Dev12  ·  哪些任务拉开了差距？", "Dev12  ·  Where did the systems differ?"),
        tr(
            "每格一题，每类两题。四方同批后仅复测 TEA，图中采用复测成绩。",
            "Two tasks per group. Only TEA ran again after the four-way trial. Its row shows the retest.",
        ),
        404,
    )
    labels = tr(
        ["仓库", "执行", "数据", "长流程", "边界", "长消息"],
        ["Repo", "Repair", "Data", "Long", "Scope", "Stress"],
    )
    for i, label in enumerate(labels):
        f.text(288 + 67 * i, 123, label, 15, MUTED, 600, "middle")
    f.text(44, 123, tr("系统", "System"), 16, MUTED, 600)
    f.text(721, 123, tr("整题通过", "Passed"), 16, MUTED, 600, "end")
    f.text(770, 123, tr("总 Token", "Total tokens"), 16, MUTED, 600)
    limit = max(s.tokens for _, _, s in results)
    for i, (name, rows, s) in enumerate(results):
        y = 137 + 53 * i
        f.box(28, y, 984, 48, "#e2f3ef" if name == "TEA" else "#fff", 6)
        f.text(44, y + 31, name, 19, INK, 700)
        for j, g in enumerate(GROUPS):
            tasks = sorted((r for r in rows if r["group"] == g), key=lambda r: r["case"])
            if len(tasks) != 2:
                raise ValueError(g)
            for k, task in enumerate(tasks):
                x = 263 + j * 67 + k * 27
                f.box(
                    x,
                    y + 12,
                    23,
                    24,
                    {"pass": TEAL, "budget": "#bd651c", "artifact_failed": RUST}[task["reason"]],
                    4,
                )
                if task["reason"] != "pass":
                    f.text(
                        x + 11.5,
                        y + 30,
                        "!" if task["reason"] == "budget" else "×",
                        18,
                        "#fff",
                        700,
                        "middle",
                    )
        f.text(721, y + 31, s.result, 19, INK, 700, "end")
        f.box(770, y + 18, 138, 12, PALE, 5)
        f.box(770, y + 18, 138 * s.tokens / limit, 12, BLUE, 5)
        f.text(996, y + 30, f"{s.tokens / 1e6:.2f}M", 17, INK, 700, "end")
    for i, (code, label, color) in enumerate(
        [
            ("", tr("通过", "Passed"), TEAL),
            ("×", tr("产物未通过", "Artifact failed"), RUST),
            ("!", tr("预算停止", "Budget stop"), "#bd651c"),
        ]
    ):
        x = 44 + i * 200
        f.box(x, 363, 21, 21, color, 4)
        f.text(x + 10.5, 379, code, 16, "white", 700, "middle")
        f.text(x + 30, 379, label, 16, MUTED)
    f.text(996, 379, tr("同类内按题号排列", "Task ID order within each group"), 15, MUTED, 400, "end")
    f.save("dev12")


def tables(zh, modules, engineering, results):
    tr = lambda cn, en: cn if zh else en
    lines = [
        tr("# 评测指标明细", "# Evaluation metrics"),
        "",
        tr(
            "[首页](../README.md) · [证据目录](../eval-runs/README.md) · [图表源码](assets/build_readme_figures.py)",
            "[Home](../README.en.md) · [Evidence](../eval-runs/README.md) · [Renderer](assets/build_readme_figures.py)",
        ),
        "",
        tr(
            "按实验原始分母汇总，失败消耗保留。总 Token = 输入 + 输出。命中输入属于输入，命中率 = 命中输入合计 ÷ 输入合计。每成功 Token = 总 Token ÷ 严格通过数，取整。",
            "Each study retains its own denominator. Total tokens equal input plus output. Cached input is part of input. Hit rate divides total cached input by total input. Tokens per success include failed attempts and are rounded to whole tokens.",
        ),
        "",
    ]

    def table(headers, values):
        lines.extend(["| " + " | ".join(headers) + " |", "|---|" + "---:|" * (len(headers) - 1)])
        for row in values:
            lines.append("| " + " | ".join(map(str, row)) + " |")
        lines.append("")

    def counts(label, s):
        return [
            label,
            s.result,
            s.calls,
            f"{s.prompt:,}",
            f"{s.cached:,}",
            f"{s.hit:.2%}",
            f"{s.output:,}",
            f"{s.tokens:,}",
            f"{s.tokens / s.passed:,.0f}" if s.passed else "—",
        ]

    fields = tr(
        ["实验 / 策略", "通过", "请求", "输入", "命中输入", "命中率", "输出", "总 Token", "每成功 Token"],
        ["Arm", "Pass", "Calls", "Input", "Cached", "Hit rate", "Output", "Tokens", "Per pass"],
    )
    for title, items in [
        (tr("策略实验", "Strategy studies"), modules),
        (tr("Runtime v1 工程留验", "Runtime v1 holdout"), engineering),
    ]:
        lines.extend(["## " + title, ""])
        table(
            fields,
            [
                counts(key + " · " + arm, s)
                for key, _, _, names, scores in items
                for arm, s in zip(names.split(" → "), scores, strict=True)
            ],
        )
    lines.extend(
        [
            tr(
                "R5A.5 使用 snapshot 面板，R5B 使用 timing 开发组，其余策略行使用各组留验。Runtime v1 仅计 holdout / paired，按规模合并相同组和策略。",
                "R5A.5 uses the snapshot panel. R5B uses the timing development group. Other studies use their respective holdouts. Runtime v1 pools sizes only within the same group and arm of the paired holdout.",
            ),
            "",
            "## Control Code RC1",
            "",
        ]
    )
    table(
        fields,
        [
            counts(name, s)
            for name, s in zip(
                ("control", "verified", "direct"),
                arms(read(CC / "round1-release-live.csv"), "control verified direct"),
                strict=True,
            )
        ],
    )
    lines.extend(
        [
            "## Selfset Dev12",
            "",
            tr(
                "TEA 表示单组复测，TEA · original 为原批次参照。用量含服务探测和会话标题等辅助调用。",
                "TEA denotes the separate retest. TEA · original ran alongside the three other systems. Usage includes auxiliary calls for probes and titles.",
            ),
            "",
        ]
    )
    table(fields, [counts(label, s) for label, _, s in results])
    by_group = []
    times = []
    calls = []
    task_metrics = []
    for label, rows, s in results:

        def passes(group):
            tasks = [r for r in rows if r["group"] in group]
            return f"{total(tasks, 'passed')}/{len(tasks)}"

        by_group.append([label, passes(GROUPS[:4]), *(passes([g]) for g in GROUPS), s.result])
        ms = [int(r["wall_ms"]) for r in rows]
        times.append(
            [
                label,
                total(rows, "planned_turns"),
                total(rows, "attempted_turns"),
                total(rows, "passed_turns"),
                sum(r["reason"] == "budget" for r in rows),
                sum(r["reason"] == "artifact_failed" for r in rows),
                f"{median(ms) / 1000:.1f}",
                f"{max(ms) / 1000:.1f}",
            ]
        )
        folder = RETEST if label == "TEA" else FIRST
        requests = [r for r in read(folder / "requests.csv") if r["system"] == rows[0]["system"]]
        task = len(requests)
        first = [r for r in requests if r["first"] == "True"]
        rest = [r for r in requests if r["first"] == "False"]
        if len(first) != total(rows, "attempted_turns") or len(first) + len(rest) != task:
            raise ValueError(f"Inconsistent turn boundaries for {label}")
        task_metrics.append(
            [
                label,
                f"{total(first, 'cached') / total(first, 'input'):.2%}",
                f"{total(rest, 'cached') / total(rest, 'input'):.2%}",
                sum(int(r["tools"]) > 1 for r in requests),
                f"{total(requests, 'tool_result_bytes'):,}",
                f"{sum(float(r['api_ms']) for r in requests) / 1000:,.1f}",
            ]
        )
        repeated = total(rows, "repeated_reads") if all(r["repeated_reads"] for r in rows) else "—"
        calls.append(
            [
                label,
                task,
                s.calls - task,
                total(rows, "requested_tools"),
                repeated,
                f"{s.prompt - s.cached:,}",
                f"{max(int(r['peak_input']) for r in rows):,}",
            ]
        )
    table(
        tr(
            ["系统", "工程合计", "仓库", "执行", "大数据", "长流程", "边界", "长消息", "全部"],
            ["System", "Engineering", "Repo", "Repair", "Data", "Long", "Scope", "Stress", "All"],
        ),
        by_group,
    )
    table(
        tr(
            ["系统", "计划轮", "尝试轮", "通过轮", "预算停", "产物失败", "P50 秒", "P95 秒"],
            [
                "System",
                "Planned turns",
                "Attempted",
                "Passed",
                "Budget stops",
                "Artifact failures",
                "P50 s",
                "P95 s",
            ],
        ),
        times,
    )
    table(
        tr(
            ["系统", "任务请求", "辅助请求", "顶层工具调用", "重复读路径", "未命中输入", "单请求输入峰值"],
            [
                "System",
                "Task calls",
                "Aux calls",
                "Tool calls",
                "Path rereads",
                "Uncached input",
                "Peak input",
            ],
        ),
        calls,
    )
    table(
        tr(
            ["系统", "轮首命中率", "轮内后续命中率", "多工具回复", "工具结果字节", "API 累计秒"],
            [
                "System",
                "First call hit",
                "Later call hit",
                "Multi-tool replies",
                "Tool result bytes",
                "API sum (s)",
            ],
        ),
        task_metrics,
    )
    lines.extend(
        [
            tr(
                "最后一表仅计任务请求。按 requests.csv 中的 first 区分每轮首请求和后续请求。工具结果字节按请求累加，同一段历史可能反复出现。API 时长之和与工作区实际经过时间分别报告。",
                "The last table uses task calls only. The first flag in requests.csv identifies the first call of each turn. Tool bytes count context on each request, including repeated history. Summed API time differs from wall time.",
            ),
            "",
            tr(
                "工程合计为前四类之和。首次失败后不再执行后续轮次。预算停与产物失败按题计，时延使用单题 wall_ms，12 题的最近秩 P95 等于最大值。",
                "Engineering covers the first four groups. Runs stop at the first failed turn. Stop counts are per task. Latency uses wall_ms per task. With 12 observations the nearest-rank P95 is the maximum.",
            ),
            "",
            tr(
                "一次命令可执行多步，顶层工具次数无法直接衡量工作量。重复读路径按题统计，缺失写作 —。不同轮次可能需要重新核实同一路径。",
                "A single command can perform several operations. Tool counts are top-level calls. Path rereads are per task and can include necessary rechecks. A dash indicates unavailable telemetry.",
            ),
            "",
            tr(
                "[策略与数据来源](research-index.md) · [四方计量口径](controlcode/protocol.md)",
                "[Studies and sources](research-index.md) · [System protocol](controlcode/protocol.md)",
            ),
            "",
        ]
    )
    return "\n".join(lines)


def main():
    modules = studies()
    engineering = list(runtime())
    results = list(systems())
    for zh in (True, False):
        architecture(zh)
        paired(zh, modules, False)
        paired(zh, engineering, True)
        delivery(zh)
        dev12(zh, results[:4])
        path = HERE.parent / ("metrics.md" if zh else "metrics.en.md")
        path.write_text(tables(zh, modules, engineering, results), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
