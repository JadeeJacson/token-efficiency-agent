"""Control Code presentation. External text is cleaned before applying local styles."""

import os
import re
from dataclasses import dataclass
from functools import lru_cache

from rich.console import Console, Group
from rich.markdown import Markdown
from rich.text import Text

from agent.metrics import cost as usage_cost
from control.state import cache_rate, money, number, percent


@dataclass(frozen=True)
class Palette:
    bg: str
    panel: str
    ink: str
    muted: str
    accent: str
    soft: str
    good: str
    warn: str
    bad: str


PALETTES = {
    "amber": Palette(
        "#191610", "#29231a", "#fff1d3", "#b4a58c", "#ffc04e", "#f7d98c", "#a4d6a2", "#ff9d53", "#ff8080"
    ),
    "forest": Palette(
        "#101b16", "#1b3025", "#e4f2de", "#99b5a4", "#b9e283", "#98daba", "#60e8a0", "#fcd485", "#ff9090"
    ),
    "pink": Palette(
        "#211620", "#372334", "#ffeaf3", "#c6a0b9", "#ff96c8", "#d8baff", "#8be1ca", "#ffcd80", "#ff858d"
    ),
    "silver": Palette(
        "#f6f7f9", "#e6e9ee", "#252a31", "#596676", "#263f59", "#455e78", "#166552", "#905412", "#ac2942"
    ),
    "hacker": Palette(
        "#030907", "#0b2019", "#bcffd4", "#70ae91", "#36ff85", "#55dbd1", "#a2ff63", "#ffe450", "#ff6679"
    ),
}
# Remove complete terminal sequences as well as stray C0/C1 and bidi overrides.
_CONTROLS = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|"
    r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]"
)


def clean(text):
    return _CONTROLS.sub("", str(text))


def short(value):
    if value is None:
        return "—"
    if value >= 1_000_000:
        return f"{value / 1_000_000:.3g}M"
    return f"{value / 1000:.3g}k" if value >= 1000 else str(value)


def bar(value, maximum, width=12):
    if value is None or not maximum:
        return "—"
    units = min(width * 8, max(1 if value else 0, round(value / maximum * width * 8)))
    full, rest = divmod(units, 8)
    return ("█" * full + (" ▏▎▍▌▋▊▉"[rest] if rest else "")).ljust(width, "·")


def level(value, limit):
    if value is None or not limit:
        return "muted"
    return "bad" if value >= 0.95 * limit else "warn" if value >= 0.8 * limit else "accent"


def observations(obs, window, *, compact=False):
    data = obs.snapshot()
    row, ctx = data["last"], data["context"]
    input_tokens, hit, chars, limit = row["input"], row["cached"], ctx.get("chars"), ctx.get("limit")
    miss = input_tokens - hit if data["cache_rate"] is not None else None
    rate = f"{input_tokens / window:.2%}" if input_tokens is not None and window else "—"
    attempts = data["attempts"]
    values = {
        "context": (
            "上次输入",
            f"{short(input_tokens)}/{short(window)}  {rate}",
            level(input_tokens, window),
        ),
        "budget": ("消息字符", f"{short(chars)}/{short(limit)}", level(chars, limit)),
        "cache": ("缓存命中", percent(data["cache_rate"]), "good"),
        "session_cache": ("会话命中", percent(data["session_cache_rate"]), "good"),
        "cost": ("会话费用", money(data["session_cost"]), "accent"),
        "input": ("输入", number(input_tokens), "soft"),
        "output": ("输出", number(row["output"]), "soft"),
        "reasoning": ("推理", number(row["reasoning"]), "soft"),
        "latency": ("模型耗时", f"{number(data['ms'])} ms", "ink"),
        "first": ("首段", f"{number(data['first_ms'])} ms", "ink"),
        "retries": ("重试", number(attempts - 1 if attempts else None), "ink"),
        "tools": ("任务工具", str(data["tools"]), "ink"),
        "cuts": ("裁剪条数", number(ctx.get("cuts")), "warn" if ctx.get("cuts") else "ink"),
        "turns": ("任务请求", str(data["turn"]), "ink"),
        "total": ("累计用量", number(data["session"]["total"]), "ink"),
        "miss": ("未命中", number(miss), "ink"),
        "errors": ("工具未成功", str(data["errors"]), "bad" if data["errors"] else "ink"),
        "time": ("任务耗时", f"{number(data['task_ms'])} ms", "ink"),
    }
    if compact:
        values.update(
            {
                "context": (
                    "窗口" if window else "输入",
                    rate if window else short(input_tokens),
                    level(input_tokens, window),
                ),
                "budget": ("字符", short(chars) + "/" + short(limit), level(chars, limit)),
                "cache": ("缓存", percent(data["cache_rate"]), "good"),
                "session_cache": ("总命中", percent(data["session_cache_rate"]), "good"),
                "cost": ("费用", money(data["session_cost"]), "accent"),
                "latency": ("模型", f"{number(data['ms'])}ms", "ink"),
                "tools": ("工具", str(data["tools"]), "ink"),
                "total": ("累计", short(data["session"]["total"]), "ink"),
            }
        )
    for key in obs.settings.fields.split():
        label, value, style = values[key]
        progress = ""
        if key == "context" and window and input_tokens is not None:
            progress = bar(input_tokens, window, 7 if compact else 22)
        if key == "budget" and limit:
            progress = bar(chars, limit, 7 if compact else 22)
        yield label, value, style, progress


def usage_line(row, ms, turn, detail, prices=None):
    items = [
        ("muted", f"  {turn:02}  "),
        ("soft", f"输入 {number(row['input'])}"),
        ("ink", f"  输出 {number(row['output'])}"),
    ]
    if detail:
        items.append(("muted", "  合计 " + number(row["total"])))
    hit = f"{number(row['cached'])} · " if detail else ""
    items.append(("good", f"  缓存 {hit}{percent(cache_rate(row))}"))
    if detail:
        items.append(("soft", f"  推理 {number(row['reasoning'])}"))
    if prices:
        items.append(("accent", f"  费用 {money(usage_cost(row, prices))}"))
    items.append(("muted", f"  {ms / 1000:.2f}s"))
    return items


def fragments(kind, text, meta, settings):
    text = clean(text)
    if kind == "diff":
        return [
            ({"+": "good", "-": "bad", "@": "accent"}.get(line[:1], "muted"), line)
            for line in text.splitlines(keepends=True)
        ]
    if kind == "usage":
        return usage_line(**meta)
    if kind == "result":
        info = meta["info"]
        lines = text.splitlines()
        status = info.get("status", "error" if text.startswith("Error:") else "ok")
        style = {"ok": "good", "error": "bad"}.get(status, "warn")
        label = {"ok": "成功", "error": "失败", "denied": "已拒绝", "interrupted": "中断"}.get(status, status)
        header = f"  {meta['name']} · {label} · {len(lines)} 行"
        if "ms" in info:
            header += f" · {info['ms']} ms"
        if info.get("truncated"):
            header += " · 工具已截断"
        shown = lines
        if not settings.verbose and len(lines) > 5:
            tail = status != "ok" or meta["name"] == "bash"
            marker = f"… 折叠 {len(lines) - 5} 行，共 {len(lines)} 行 · /last 展开"
            shown = ([marker] + lines[-5:]) if tail else (lines[:5] + [marker])
        return [(style, clean(header)), ("muted", "".join("\n    " + line for line in shown))]
    if kind == "reasoning":
        return [("muted", "思考 › " + text if settings.reasoning else "思考已折叠  /reasoning")]
    if kind == "user":
        if len(text) > 1600:
            text = text[:480] + f"\n  … 已折叠粘贴内容，共 {len(text):,} 字符"
        return [("accent", "你  ›  "), ("ink", text)]
    if kind == "tool":
        return [("accent", "工具  "), ("ink", text)]
    return [
        (
            {
                "ask": "warn",
                "error": "bad",
                "warn": "warn",
                "turn": "muted",
                "info": "soft",
                "welcome": "accent",
            }.get(kind, "ink"),
            text,
        )
    ]


def rich_text(items, palette):
    return Text.assemble(*[(value, getattr(palette, style)) for style, value in items])


@lru_cache(maxsize=128)
def style_string(style):
    if not style:
        return "class:ink"
    attrs = []
    if style.color:
        attrs.append("#%02x%02x%02x" % style.color.get_truecolor())
    if style.bold:
        attrs.append("bold")
    if style.italic:
        attrs.append("italic")
    return " ".join(attrs) or "class:ink"


class Block:
    """Cache each completed block by width/theme. Never re-parse the whole session per delta."""

    def __init__(self, kind, text, meta):
        self.kind, self.text, self.meta = kind, text, meta
        self.key = None
        self.expanded = None

    def is_expanded(self, settings):
        if self.expanded is not None:
            return self.expanded
        if self.kind == "reasoning":
            return settings.reasoning
        if self.kind == "tool":
            status = self.meta.get("info", {}).get("status")
            return settings.verbose or (status is not None and status != "ok")
        return True

    def lines(self, console, settings, width, streaming=False, selected=False):
        key = (width, settings.theme, settings.verbose, settings.reasoning, streaming, len(self.text),
               self.expanded, selected, self.meta.get("revision", 0), self.meta.get("final", False))
        if self.key == key:
            return self.cached
        palette = PALETTES[settings.theme]
        marker = "❯ " if selected else "  "
        if self.kind in ("content", "user"):
            label = "你" if self.kind == "user" else "助手"
            if self.kind == "content":
                label += " · 回答中" if streaming else " · 已完成" if self.meta.get("final") else ""
            body = Markdown(clean(self.text), style=palette.ink, hyperlinks=False,
                            code_theme="friendly" if settings.theme == "silver" else "monokai") if self.kind == "content" else Text(clean(self.text), style=palette.ink)
            obj = Group(Text(marker + label, style=f"bold {palette.accent}"), body)
        elif self.kind == "reasoning":
            opened = self.is_expanded(settings)
            header = Text(marker + ("▾" if opened else "▸") + " 思考", style=f"bold {palette.soft}")
            obj = Group(header, Text(clean(self.text), style=palette.ink)) if opened else header
        elif self.kind == "tool":
            opened = self.is_expanded(settings)
            info = self.meta.get("info", {})
            status = info.get("status", "running")
            label = {"running": "执行中", "ok": "完成", "error": "失败", "denied": "已拒绝", "interrupted": "已中断"}.get(status, status)
            colour = palette.good if status == "ok" else palette.warn if status in ("running", "denied", "interrupted") else palette.bad
            ms = f" · {info['ms']} ms" if "ms" in info else ""
            truncated = " · 结果已截断" if info.get("truncated") else ""
            header = Text(marker + ("▾" if opened else "▸") + " 工具 · " + clean(self.text) + " · " + label + ms + truncated, style=f"bold {colour}")
            result = self.meta.get("result")
            obj = Group(header, Text(clean(result), style=palette.ink)) if opened and result is not None else header
        elif self.kind in ("ask", "error", "warn"):
            label = {"ask": "需要确认", "error": "错误", "warn": "提示"}[self.kind]
            colour = palette.bad if self.kind == "error" else palette.warn
            obj = Group(Text(marker + label, style=f"bold {colour}"), Text(clean(self.text), style=palette.ink))
        else:
            obj = rich_text(fragments(self.kind, self.text, self.meta, settings), palette)
        options = console.options.update(width=max(4, width))
        try:
            rows = console.render_lines(obj, options, pad=False)
        except Exception:
            rows = console.render_lines(Text(clean(self.text)), options, pad=False)
        self.cached = [
            [
                ("" if "NO_COLOR" in os.environ else style_string(seg.style), seg.text)
                for seg in row
                if not seg.control
            ]
            for row in rows
        ]
        self.key = key
        return self.cached


def make_console():
    plain = "NO_COLOR" in os.environ
    return Console(highlight=False, markup=False, no_color=plain, color_system=None if plain else "auto")
