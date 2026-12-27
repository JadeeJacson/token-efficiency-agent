"""Regenerate README SVGs from the published, source-pinned evidence summary.

Run from any directory: python docs/assets/build_readme_figures.py
No plotting package, model call or network access required.
"""

import csv
from decimal import Decimal
from html import escape
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = json.loads((HERE / "readme-evidence.json").read_text(encoding="utf-8"))

BG, SURFACE, INK, MUTED, RULE = "#f8f5ef", "#ffffff", "#222b36", "#516171", "#d6dbe0"
AMBER, AMBER_PALE, SLATE, BLUE = "#b45d23", "#f8e7cd", "#7d8c9c", "#385f7b"
FONT = "Inter, Noto Sans CJK SC, Microsoft YaHei, Segoe UI, Arial, sans-serif"


def svg(width, height, title):
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img">',
        f"<title>{escape(title)}</title>",
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L10 5L0 10Z" fill="#8795a4"/></marker></defs>',
        f'<rect width="{width}" height="{height}" rx="20" fill="{BG}"/>',
        f'<g font-family="{FONT}" fill="{INK}">',
    ]


def rect(out, x, y, width, height, *, fill=SURFACE, stroke=RULE, radius=12):
    out.append(
        f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="{radius}" fill="{fill}" stroke="{stroke}" stroke-width="1.2"/>'
    )


def text(out, x, y, content, *, size=19, color=INK, weight=400, anchor="start"):
    out.append(
        f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" font-weight="{weight}" fill="{color}">{escape(str(content))}</text>'
    )


def line(out, x1, y1, x2, y2, *, arrow=False, dashed=False, color="#8795a4"):
    marker = ' marker-end="url(#arrow)"' if arrow else ""
    dash = ' stroke-dasharray="5 5"' if dashed else ""
    out.append(
        f'<path d="M{x1} {y1}L{x2} {y2}" fill="none" stroke="{color}" stroke-width="2"{marker}{dash}/>'
    )


def headline(out, title, subtitle):
    text(out, 34, 44, title, size=29, weight=700)
    text(out, 34, 70, subtitle, size=16, color=MUTED)


def finish(out, name, zh):
    out += ["</g>", "</svg>"]
    suffix = ".zh.svg" if zh else ".svg"
    (HERE / (name + suffix)).write_text("\n".join(out) + "\n", encoding="utf-8")


def architecture(zh):
    tr = lambda cn, en: cn if zh else en
    out = svg(1040, 514, tr("TEA 架构", "TEA architecture"))
    headline(
        out,
        tr(
            "同一个 Agent 循环，不同的使用与验证方式",
            "One agent loop, distinct hosts and evaluation pathways",
        ),
        tr(
            "运行权限由各宿主提供，评测读取独立的终态和过程证据。",
            "Authority belongs to the host. Evaluation reads independent outcomes and trace evidence.",
        ),
    )
    for x, title in [
        (36, tr("宿主适配", "Host adapters")),
        (350, tr("共享执行内核", "Shared runtime")),
        (730, tr("观测与评测", "Observation and grading")),
    ]:
        text(out, x, 111, title, size=17, weight=700, color=BLUE)
    for y, title, sub in [
        (
            127,
            tr("Mini / ControlCode", "Mini / ControlCode"),
            tr("真实工作目录 · 交互确认", "Real workspace · confirmations"),
        ),
        (
            221,
            tr("文件任务评测", "File-task evaluation"),
            tr("临时目录 · 固定读写权限", "Temp directory · fixed scope"),
        ),
        (
            315,
            tr("Lab 策略矩阵", "Lab strategy matrix"),
            tr("独立内存环境 · 故障注入", "Isolated memory · fault injection"),
        ),
    ]:
        rect(out, 34, y, 264, 76)
        text(out, 48, y + 30, title, weight=700)
        text(out, 48, y + 55, sub, size=14, color=MUTED)
        line(out, 298, y + 38, 350, y + 38, arrow=True)
    rect(out, 350, 127, 329, 264, fill="#fff7e8", stroke="#d7bf9b")
    text(out, 515, 158, "Agent.run", size=23, weight=700, anchor="middle")
    for y, title, sub in [
        (176, tr("模型协议", "Model adapter"), tr("直连 HTTP · 流式回复", "HTTP · streaming replies")),
        (
            244,
            tr("权限与工具", "Policy and tools"),
            tr("读写编辑 · 结果交付", "Read/write/edit · result delivery"),
        ),
        (
            312,
            tr("上下文与会话", "Context and session"),
            tr("快照引用 · JSONL 事件", "Snapshot references · JSONL events"),
        ),
    ]:
        rect(out, 367, y, 295, 57, fill=SURFACE, stroke="#e3d5be", radius=9)
        text(out, 382, y + 23, title, size=17, weight=700)
        text(out, 382, y + 44, sub, size=13, color=MUTED)
    for y, title, sub in [
        (
            127,
            tr("工具与模型事件", "Tool and model events"),
            tr("请求 / Token / 缓存 / 时延", "Requests / tokens / cache / latency"),
        ),
        (
            221,
            tr("实际工作区状态", "Actual workspace state"),
            tr("文件差异 / 合规 / 过程", "File changes / scope / process"),
        ),
        (
            315,
            tr("独立判分与归档", "Grading and archive"),
            tr("题集 / 策略 / 版本指纹", "Dataset / strategy / source fingerprints"),
        ),
    ]:
        rect(out, 730, y, 276, 76)
        text(out, 744, y + 30, title, size=17, weight=700)
        text(out, 744, y + 55, sub, size=13, color=MUTED)
        line(out, 679, y + 38, 730, y + 38, arrow=True)
    rect(out, 34, 416, 972, 65, fill="#e9edf0", stroke="#c5cfd7")
    text(
        out,
        49,
        441,
        tr("独立运行的 Runtime 工程评测", "Separate execution boundary: Runtime engineering benchmark"),
        size=18,
        weight=700,
    )
    text(
        out,
        49,
        464,
        tr(
            "复用模型接口与计量，独立工具、调度及 oracle，不与主循环成绩直接混算。",
            "Reuses model adapter and accounting, with separate tools, scheduler and oracle. Results are not pooled with loop evaluations.",
        ),
        size=14,
        color=MUTED,
    )
    finish(out, "architecture", zh)


def per_success(row):
    return Decimal(row["model_fee_cny"]) / row["passed"]


def percent_change(candidate, baseline):
    return float((candidate / baseline - 1) * 100)


def bar(out, x, y, width, height, fraction, fill):
    rect(out, x, y, width, height, fill="#e8ecee", stroke="#e8ecee", radius=height / 2)
    if fraction:
        rect(out, x, y, width * fraction, height, fill=fill, stroke=fill, radius=height / 2)


def efficiency(zh):
    tr = lambda cn, en: cn if zh else en
    out = svg(1040, 450, tr("每次严格成功的模型费用", "Model fee per strict success"))
    headline(
        out,
        tr("实验选型：在合格交付前提下比较费用", "Strategy selection under a strict delivery requirement"),
        tr(
            "两个独立的真实模型留出实验，各自以全文或全量基线为 100%。",
            "Two independent real-model holdouts, each normalized to its own baseline = 100%.",
        ),
    )
    studies = [
        (
            "r4",
            "full",
            "adaptive",
            tr("R4 · 文件结果路由", "R4 · file-result routing"),
            tr("全文", "Full"),
            tr("动态路由", "Adaptive"),
            tr("2K 多数更贵 · 配对耗时 +7.8%", "Most 2K cases cost more · paired latency +7.8%"),
        ),
        (
            "rm512",
            "B",
            "C",
            tr("RM512 · 选择性记忆", "RM512 · selective memory"),
            tr("全量加载", "Full memory"),
            tr("选择性加载", "Selective"),
            tr("512 条有效设置 · 主字段已知", "512 valid settings · known primary field"),
        ),
    ]
    for i, (study, a, b, title, al, bl, note) in enumerate(studies):
        x = 34 + i * 495
        rect(out, x, 94, 477, 312)
        text(out, x + 18, 127, title, size=19, weight=700)
        base, candidate = (DATA[study]["arms"][k] for k in (a, b))
        v0, v1 = per_success(base), per_success(candidate)
        ratio = float(v1 / v0)
        text(out, x + 18, 176, f"{percent_change(v1, v0):+.2f}%", size=32, weight=700, color=AMBER)
        text(out, x + 190, 175, tr("每成功模型费用", "fee per strict success"), size=14, color=MUTED)
        for y, row, label, v, color in [(209, base, al, 1, SLATE), (293, candidate, bl, ratio, AMBER)]:
            text(out, x + 18, y, label, size=16, weight=600)
            text(
                out,
                x + 459,
                y,
                f"{row['passed']}/{row['trials']}  |  {v * 100:.1f}%",
                size=16,
                anchor="end",
                weight=600,
            )
            bar(out, x + 18, y + 12, 441, 15, v, color)
            text(
                out,
                x + 18,
                y + 45,
                f"¥{float(per_success(row)):.5f} / " + tr("严格成功", "strict success"),
                size=13,
                color=MUTED,
            )
        text(out, x + 18, 385, note, size=13, color=MUTED)
    text(
        out,
        34,
        431,
        tr(
            "费用按各自实验价表估算，包含计分失败。",
            "Estimated fees include failed trials at the archived model rates.",
        ),
        size=14,
        color=MUTED,
    )
    finish(out, "efficiency", zh)


def rc1(zh):
    tr = lambda cn, en: cn if zh else en
    out = svg(1040, 412, tr("ControlCode RC1 开发回归实测", "ControlCode RC1 development regression"))
    headline(
        out,
        tr("ControlCode RC1 · 交付质量与整次成本", "ControlCode RC1 · delivery quality and cost"),
        tr(
            "14 道开发回归题，每组采样 3 遍，共 42 次。",
            "14 development cases × 3 independent samples per arm. Each arm has 42 trials.",
        ),
    )
    rect(out, 34, 94, 972, 251)
    text(out, 48, 124, tr("策略", "Arm"), size=17, weight=700, color=BLUE)
    text(out, 264, 124, tr("严格通过 · 0–100%", "Strict pass · 0–100%"), size=17, weight=700, color=BLUE)
    text(
        out,
        646,
        124,
        tr("每成功模型费用 · 基线=100", "Fee per strict success · base=100"),
        size=17,
        weight=700,
        color=BLUE,
    )
    data = DATA["rc1"]["arms"]
    base = per_success(data["control"])
    rows = [
        ("control", tr("原版 Control", "Original Control"), SLATE),
        ("verified", tr("仅核验", "Verify only"), BLUE),
        ("direct", tr("核验 + 直接补读", "Verify + direct read"), AMBER),
    ]
    for idx, (key, label, color) in enumerate(rows):
        y = 152 + idx * 61
        row = data[key]
        pct = row["passed"] / row["trials"]
        fee = per_success(row)
        costratio = float(fee / base)
        text(out, 48, y + 18, label, size=17, weight=600)
        bar(out, 264, y, 236, 17, pct, color)
        text(out, 510, y + 15, f"{row['passed']}/{row['trials']}", size=16, weight=700)
        text(out, 264, y + 39, f"{pct:.1%}", size=14, color=MUTED)
        bar(out, 646, y, 218, 17, costratio / 1.3, color)
        line(out, 646 + 218 / 1.3, y - 2, 646 + 218 / 1.3, y + 19, dashed=True, color="#444d55")
        text(out, 983, y + 15, f"{costratio * 100:.1f}", size=16, weight=700, anchor="end")
        text(
            out, 646, y + 39, f"¥{float(fee):.6f} / " + tr("严格成功", "strict success"), size=14, color=MUTED
        )
    text(
        out,
        34,
        369,
        tr(
            "组合相对仅核验费用/成功 −7.09%，相对原版 +14.17%。多文件题 C2 仍为 1/3。",
            "Combined arm: fee/success −7.09% vs verify-only, +14.17% vs original. Multi-file C2 still 1/3.",
        ),
        size=15,
        color=INK,
        weight=600,
    )
    text(
        out,
        34,
        392,
        tr("Qwen3.8 Flash · low · RC1 开发回归", "Qwen3.8 Flash · low · RC1 development regression"),
        size=14,
        color=MUTED,
    )
    finish(out, "rc1", zh)


def dev12(zh):
    tr = lambda cn, en: cn if zh else en
    data = HERE.parents[1] / "eval-runs" / "controlcode"

    def totals(batch):
        with (data / batch / "summary.csv").open(encoding="utf-8-sig", newline="") as f:
            return {r["system"]: r for r in csv.DictReader(f) if r["scope"] == "ALL"}

    original = totals("round2-dev12-full-20261226")
    latest = totals("round2-tea-only-20261227")
    rows = [
        ("Pi", original["pi"], BLUE),
        (tr("TEA · 新版", "TEA · retest"), latest["tea"], AMBER),
        ("DeepSeek Harness", original["dsh"], BLUE),
        ("MiniMax Code", original["mcode"], BLUE),
        (tr("TEA · 旧版", "TEA · original"), original["tea"], SLATE),
    ]
    out = svg(1040, 420, tr("Dev12 整题通过与模型费用", "Dev12 task success and model cost"))
    headline(
        out,
        tr("Dev12   /   整题通过与模型费用", "Dev12   /   Task success and model cost"),
        tr(
            "同一模型与预算，每题运行一次。四方首测后，仅新版 TEA 单独复测。",
            "Same model and budget, one attempt per task. Only the new TEA configuration was retested.",
        ),
    )
    rect(out, 34, 92, 972, 267)
    for x, label in [
        (52, tr("系统", "System")),
        (268, tr("整题通过", "Tasks passed")),
        (584, tr("整批费用估算（元）", "Estimated total (CNY)")),
        (910, tr("请求", "Requests")),
    ]:
        text(out, x, 123, label, size=16, weight=700, color=MUTED)
    for i, (name, row, color) in enumerate(rows):
        y = 157 + i * 43
        cost = Decimal(row["total_cost"])
        text(out, 52, y, name, size=18, color=color, weight=700)
        for k in range(int(row["n"])):
            fill = color if k < int(row["success"]) else "#e8ecee"
            rect(out, 268 + k * 16, y - 15, 11, 16, fill=fill, stroke=fill, radius=2)
        text(out, 477, y, row["success"] + "/" + row["n"], size=17, weight=600)
        bar(out, 584, y - 14, 196, 13, float(cost) / 2, color)
        text(out, 855, y, f"¥{cost:.4f}", size=17, weight=600, anchor="end")
        text(out, 975, y, row["requests"], size=17, weight=600, anchor="end")
    text(
        out,
        34,
        392,
        tr(
            "失败与提前停止均计费。新版完成两道原预算停止题，在 S-H02 第 4 轮回退。",
            "Costs include failed attempts. TEA recovered two budget stops and regressed on turn 4 of S-H02.",
        ),
        size=16,
        color=MUTED,
    )
    finish(out, "dev12", zh)


if __name__ == "__main__":
    for language in (False, True):
        architecture(language)
        efficiency(language)
        rc1(language)
        dev12(language)
