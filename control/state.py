"""Interface shared by the CLI and future desktop views. No terminal dependencies."""

import difflib
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from threading import Event

from agent.metrics import cost as usage_cost, sums, tokens

THEMES = ("amber", "forest", "pink", "silver", "hacker")
PANELS = ("auto", "rail", "bottom", "off")
FIELDS = (
    "context",
    "budget",
    "cache",
    "session_cache",
    "cost",
    "input",
    "output",
    "reasoning",
    "latency",
    "first",
    "retries",
    "tools",
    "cuts",
    "turns",
    "total",
    "miss",
    "errors",
    "time",
)
PRESETS = {
    "normal": ("compact", False, False, "context budget cache cost latency tools total"),
    "learn": ("detail", True, True, "context budget input output reasoning cache first latency tools cuts"),
    "eval": (
        "detail",
        False,
        False,
        "context cache cost miss input output first latency retries tools errors time",
    ),
}


@dataclass
class Settings:
    theme: str = "amber"
    mode: str = "normal"
    usage: str = "compact"
    reasoning: bool = False
    verbose: bool = False
    fields: str = PRESETS["normal"][3]
    panel: str = "auto"
    folded: str = "bottom"
    mascot: bool = True
    animation: bool = True

    def set_panel(self, placement):
        if placement == "toggle":
            placement = self.folded if self.panel == "auto" else "auto"
        if placement not in PANELS:
            raise ValueError("可选布局 " + " / ".join(PANELS))
        if placement in ("rail", "bottom"):
            self.folded = placement
        self.panel = placement

    def preset(self, mode):
        if mode not in PRESETS:
            raise ValueError("可选模式 " + " / ".join(PRESETS))
        self.usage, self.reasoning, self.verbose, self.fields = PRESETS[mode]
        self.mode = mode

    def select(self, raw):
        names = raw.replace(",", " ").split()
        if names == ["off"]:
            self.fields = ""
            return
        if not names or any(name not in FIELDS for name in names):
            raise ValueError("可选观测项 " + " ".join(FIELDS))
        self.fields = " ".join(dict.fromkeys(names))

    @classmethod
    def load(cls, path: Path):
        try:
            option = cls(**json.loads(path.read_text(encoding="utf-8")))
            if (
                option.theme not in THEMES
                or option.mode not in PRESETS
                or option.panel not in PANELS
                or option.folded not in ("rail", "bottom")
                or option.usage not in ("compact", "detail", "off")
                or type(option.mascot) is not bool
                or type(option.animation) is not bool
                or type(option.reasoning) is not bool
                or type(option.verbose) is not bool
            ):
                return cls()
            option.select(option.fields or "off")
            return option
        except (OSError, TypeError, ValueError, AttributeError):
            return cls()

    def save(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2) + "\n", encoding="utf-8")


def cache_rate(row):
    input_tokens, hit = row["input"], row["cached"]
    if input_tokens and hit is not None and 0 <= hit <= input_tokens:
        return 100 * hit / input_tokens
    return None


def number(value):
    return "—" if value is None else f"{value:,}"


def percent(value):
    return "—" if value is None else f"{value:.1f}%"


def money(value):
    return "—" if value is None else f"¥{value:.4f}"


def usage_text(row, prices=None):
    text = (
        f"输入 {number(row['input'])}  输出 {number(row['output'])}  合计 {number(row['total'])}"
        f"  缓存 {number(row['cached'])} ({percent(cache_rate(row))})"
        f"  推理 {number(row['reasoning'])}"
    )
    if prices:
        text += f"  费用 {money(usage_cost(row, prices))}"
    return text


class Monitor:
    """Agent callbacks in, structured events out. Emit may run on the worker thread."""

    def __init__(self, emit, settings=None, prices=None):
        self.emit = emit
        self.settings = settings or Settings()
        self.prices = prices  # profile 声明的单价；None 表示不折算费用
        self.cancel = Event()
        self.reset()

    def reset(self):
        self.rows = []
        self.costs = []  # 按请求结算，切换模型或价格时保留已发生的费用。
        self.trace = []
        self.task_start = 0
        self.last_tool = None
        self.task_ms = None
        self.turn = 0
        self.phase = "就绪"
        self.pending = None
        self.tool_info = {}
        self.clear_request()
        self.cancel.clear()

    def clear_request(self):
        self.previous_rate = None
        self.context = {}
        self.request = {}
        self.last = tokens({})

    @property
    def cancelled(self):
        return self.cancel.is_set()

    def context_start(self, messages, schema, cuts, limit):
        self.flush()

        # Match the loop's JSON character budget. Schema is sent separately.
        def size(obj):
            return len(json.dumps(obj, ensure_ascii=False))

        parts = {}
        for message in messages:
            role = message["role"]
            parts[role] = parts.get(role, 0) + size(message)
        self.context = dict(
            parts=parts, chars=sum(parts.values()), schema=size(schema), limit=limit, cuts=cuts
        )
        if cuts or self.context["chars"] > limit:
            self.emit("warn", f"本次请求裁剪 {cuts} 条工具结果 · 剩余 {self.context['chars']:,} 字符")

    def observe(self, event):
        kind = event["event"]
        if kind == "start":
            self.trace = []
            self.task_start = len(self.rows)
            self.task_ms = None
        self.trace.append(event)
        if kind == "model":
            self.request = event
            if event.get("attempts", 1) > 1:
                self.emit("warn", f"模型重试 {event['attempts'] - 1} 次")
        elif kind == "tool":
            self.tool_info = event
        elif kind == "end":
            self.flush()
            self.task_ms = event["ms"]
            self.phase = {"final": "完成", "interrupted": "已取消"}.get(event["reason"], event["reason"])
            if self.settings.mode == "eval":
                self.emit("info", self.trace_text())
        elif kind == "model_error":
            self.request = event
            self.last = tokens({})

    def turn_start(self, turn):
        self.flush()
        self.phase = "请求模型"
        self.turn = turn
        self.emit("turn", f"请求 {turn:02d}")

    def delta(self, kind, text):
        if self.cancelled:
            raise KeyboardInterrupt
        self.phase = "思考中" if kind == "reasoning" else "回答中"
        self.emit(kind, text)

    def turn_end(self, usage, ms):
        self.last = tokens(usage)
        rate = cache_rate(self.last)
        if rate is not None and self.previous_rate is not None and self.previous_rate - rate >= 40:
            self.emit("warn", f"缓存命中率 {percent(self.previous_rate)} → {percent(rate)} · /cache 查看历史")
        self.previous_rate = rate
        self.rows.append(self.last)
        prices = dict(self.prices) if self.prices else None
        self.costs.append(usage_cost(self.last, prices))
        self.pending = (self.last, ms, self.turn, prices)
        self.emit("finish", "")

    def flush(self):
        if self.pending:
            row, ms, turn, prices = self.pending
            self.pending = None
            if self.settings.usage != "off":
                self.emit(
                    "usage",
                    "",
                    row=row,
                    ms=ms,
                    turn=turn,
                    detail=self.settings.usage == "detail",
                    prices=prices,
                )

    def tool_start(self, name, summary):
        self.phase = f"执行 {name}"
        self.emit("tool", f"{name}  {summary}", name=name)

    def tool_result(self, name, result):
        self.last_tool = result
        self.emit("result", result, name=name, info=self.tool_info)
        self.tool_info = {}

    def preview_write(self, cwd, args):
        """Only diff small, regular UTF-8 files inside the workspace, before confirmation."""
        try:
            root = cwd.resolve()
            path = (root / args["path"]).resolve()
            new = args["content"]
            if not path.is_relative_to(root) or not path.is_file() or len(new) > 32_768:
                return
            with path.open("rb") as source:
                raw = source.read(32_769)
            if len(raw) > 32_768:
                return
            old = raw.decode("utf-8")
        except (OSError, UnicodeError, TypeError, ValueError, KeyError, RuntimeError):
            return
        if not isinstance(new, str) or max(old.count("\n"), new.count("\n")) > 1500:
            return
        diff = list(difflib.unified_diff(old.splitlines(), new.splitlines(), "当前", "拟写入", lineterm=""))
        if diff:
            preview = "\n".join(diff[:60])[:5000]
            if len(diff) > 60 or len(preview) == 5000:
                preview += "\n… 仅展示部分变更"
            self.emit("diff", preview)

    def ask_start(self, name, question):
        self.phase = "等待确认"
        self.emit("ask", f"{name} · 请求确认\n{question}")

    def total_cost(self, start=0):
        values = self.costs[start:]
        return sum(values) if values and None not in values else None

    def snapshot(self):
        tools = [event for event in self.trace if event["event"] == "tool"]
        task, session = sums(self.rows[self.task_start :]), sums(self.rows)
        return dict(
            phase=self.phase,
            turn=self.turn,
            context=self.context,
            last=self.last,
            task=task,
            session=session,
            cache_rate=cache_rate(self.last),
            session_cache_rate=cache_rate(session),
            task_cost=self.total_cost(self.task_start),
            session_cost=self.total_cost(),
            first_ms=self.request.get("first_delta_ms"),
            ms=self.request.get("ms"),
            attempts=self.request.get("attempts"),
            tools=len(tools),
            errors=sum(tool_event["status"] != "ok" for tool_event in tools),
            task_ms=self.task_ms,
        )

    def trace_text(self):
        lines = ["本次任务   步骤 / 耗时 / 结果"]
        for item in self.trace:
            event = item["event"]
            detail = ""
            if event == "model":
                detail = (
                    f"{item.get('returned_model') or item['model']} · 首段 "
                    f"{number(item.get('first_delta_ms'))} ms · 尝试 {item['attempts']} 次"
                    f" · {item.get('finish') or '—'} · 裁剪 {item['context_cut']}"
                )
                if item.get("warning"):
                    detail += " · 重复调用警告"
            elif event == "tool":
                detail = f"{item['name']} · {item['status']} · {item['chars']} 字符"
                if item["repeated"]:
                    detail += " · 重复"
                if item["truncated"]:
                    detail += " · 截断"
            elif event == "end":
                detail = item["reason"]
            elif event == "policy":
                detail = item["decision"]
            elif event == "confirmation":
                detail = "允许" if item["approved"] else "拒绝"
            elif event == "model_error":
                detail = f"{item['error']} · 尝试 {item['attempts']} 次"
            else:
                continue
            duration = f"{item['ms']} ms" if "ms" in item else ""
            lines.append(f"{event:13} {duration:>9}   {detail}")
        return "\n".join(lines) if self.trace else "暂无任务轨迹。"

    def stats_text(self, start=0):
        rows = self.rows[start:]
        if not rows:
            return "暂无用量。"
        text = f"{len(rows)} 请求  {usage_text(sums(rows))}"
        if self.prices or any(cost_value is not None for cost_value in self.costs[start:]):
            text += f"  费用 {money(self.total_cost(start))}"
        return text

    def context_text(self, window):
        if not self.context:
            return "等待下一次模型请求。"
        ctx = self.context
        lines = [
            f"上次请求输入 {number(self.last['input'])} / {number(window)} Token",
            f"裁剪后消息 {ctx['chars']:,} / {ctx['limit']:,} 字符 · 已省略 {ctx['cuts']} 条",
        ]
        for name, chars in ctx["parts"].items():
            lines.append(f"{name:10} {chars:>9,} 字符   {chars / max(1, ctx['chars']):.1%}")
        lines.append(f"工具定义   {ctx['schema']:,} 字符（另计）")
        return "\n".join(lines)
