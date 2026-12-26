"""Full screen view. All terminal updates happen on the prompt_toolkit event loop."""

import asyncio
import os
import subprocess
import sys
from concurrent.futures import Future
from time import monotonic

from prompt_toolkit import Application
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.completion import Completer, Completion, PathCompleter
from prompt_toolkit.filters import Condition, has_focus
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, HSplit, VSplit, Window, FloatContainer, Float, ConditionalContainer
from prompt_toolkit.layout.controls import FormattedTextControl, UIControl, UIContent
from prompt_toolkit.layout.dimension import D as Dimension
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.styles import Style, DynamicStyle
from prompt_toolkit.widgets import CheckboxList, SearchToolbar, TextArea
from prompt_toolkit.utils import get_cwidth

from control.commands import COMMANDS, KEYS
from control.state import FIELDS
from .cc import Companion, FACES, sprite
from .render import Block, PALETTES, clean, make_console, observations


class Suggestions(Completer):
    def __init__(self, controller):
        self.controller = controller

    def get_completions(self, document, complete_event):
        prefix = document.text_before_cursor
        if prefix.startswith("/"):
            parts = prefix.split(" ")
            if len(parts) == 1:
                for cmd, description in COMMANDS.items():
                    if cmd.startswith(prefix[1:]):
                        yield Completion("/" + cmd, -len(prefix), display_meta=description)
            else:
                word = parts[-1]
                for arg in self.controller.choices(parts[0][1:]):
                    if arg.startswith(word):
                        yield Completion(arg, -len(word))
        elif "@" in prefix:
            name = prefix.rsplit("@", 1)[1]
            if "\n" not in name:
                paths = PathCompleter(get_paths=lambda: [str(self.controller.agent.ctx.cwd)])
                yield from paths.get_completions(type(document)(name), complete_event)


def stylesheet(theme):
    if "NO_COLOR" in os.environ:
        return Style.from_dict(
            {"": "noinherit", "title": "bold", "completion-menu.completion.current": "reverse"}
        )
    palette = PALETTES[theme]
    return Style.from_dict(
        {
            "": f"bg:{palette.bg} {palette.ink}",
            **{key: val for key, val in vars(palette).items()},
            "checkbox-selected": "reverse",
            "checkbox-checked": palette.accent + " bold",
            "title": palette.accent + " bold",
            "panel": "bg:" + palette.panel,
            "surface": "bg:" + palette.bg,
            "text-area": f"bg:{palette.panel} {palette.ink}",
            "text-area.prompt": palette.accent + " bold",
            "completion-menu.completion": f"bg:{palette.panel} {palette.ink}",
            "completion-menu.completion.current": f"bg:{palette.accent} {palette.bg}",
            "completion-menu.meta.completion": f"bg:{palette.panel} {palette.muted}",
            "completion-menu.meta.completion.current": f"bg:{palette.accent} {palette.bg}",
            "scrollbar.background": "bg:" + palette.panel,
            "scrollbar.button": "bg:" + palette.accent,
        }
    )


def line_bar(render, style="", height=1):
    return Window(FormattedTextControl(render), height=height, style=style, wrap_lines=False)


def one_line(value):
    return " ".join(clean(value).split())


class Transcript(UIControl):
    def __init__(self, owner):
        self.owner = owner
        self.blocks = []
        self.scroll = 0
        self.height = 10
        self.streaming = False
        self.console = make_console()

    def append(self, kind, text, meta):
        if kind == "finish":
            self.streaming = False
            return
        delta = kind in ("reasoning", "content")
        if delta and self.streaming and self.blocks and self.blocks[-1].kind == kind:
            self.blocks[-1].text += text
        else:
            self.blocks.append(Block(kind, text, meta))
        self.streaming = delta
        if kind in ("user", "ask", "info", "error"):
            self.scroll = 0

    def create_content(self, width, height):
        self.height = max(1, height)
        rows = []
        settings = self.owner.obs.settings
        # Work backwards until the visible area is full. Older blocks render on demand.
        for index, block in enumerate(reversed(self.blocks)):
            group = block.lines(self.console, settings, width - 4, self.streaming and index == 0)
            rows.extend(reversed(group))
            if block.kind not in ("result", "usage", "reasoning", "content"):
                rows.append([])
            if len(rows) > height + self.scroll:
                break
        self.scroll = min(self.scroll, max(0, len(rows) - height))
        shown = list(reversed(rows[self.scroll : self.scroll + height]))
        return UIContent(
            get_line=lambda position: [("", "  ")] + shown[position] if position < len(shown) else [],
            line_count=max(1, len(shown)),
            show_cursor=False,
        )


def panel_layout(settings, columns):
    """Never change the user's stored preference in response to a resize."""
    if not settings.fields or settings.panel == "off":
        return "off"
    if settings.panel == "auto" and columns >= 106:
        return "side"
    if settings.panel == "rail" and columns >= 90:
        return "rail"
    return "bottom"


class Screen:
    def __init__(self, controller):
        self.controller = controller
        self.agent = controller.agent
        self.obs = controller.monitor
        self.view = Transcript(self)
        self.cc = Companion()
        self.busy = False
        self.approval = None
        self.started = 0
        self.loop = None
        self.obs.emit = self.dispatch
        self.agent.ctx.confirm = self.confirm
        self.branch = self.git_branch()
        self.search = SearchToolbar()
        self.editor = TextArea(
            prompt="  ›  ",
            multiline=True,
            height=Dimension(min=1, max=5, preferred=1),
            history=InMemoryHistory(),
            search_field=self.search,
            completer=Suggestions(controller),
            read_only=Condition(lambda: self.busy),
        )
        self.editor.window.height = self.editor_height
        self.editor.buffer.on_text_changed += self.suggest
        self.panel_offset = 0
        self.load_history()
        self.styles = {key: stylesheet(key) for key in PALETTES}
        self.picking = False
        labels = "上次输入窗口 消息字符预算 上次缓存命中率 会话缓存命中率 会话费用 输入量 输出量 推理量 模型耗时 首段延迟 重试次数 任务工具 调用裁剪条数 任务请求数 累计用量 未命中量 工具未成功 任务耗时".split()
        self.picker = CheckboxList(
            [(key, f"{key:13} {label}") for key, label in zip(FIELDS, labels, strict=True)]
        )
        active = Condition(lambda: self.picking)
        selector = HSplit(
            [
                line_bar(lambda: [("class:title", "  观测项    空格选择    F2 应用    Esc 放弃")]),
                self.picker,
            ]
        )
        transcript = HSplit(
            [
                ConditionalContainer(Window(self.view, style="class:surface"), ~active),
                ConditionalContainer(selector, active),
            ]
        )
        side = ConditionalContainer(
            Window(
                FormattedTextControl(self.sidebar),
                width=lambda: 16 if self.panel == "rail" else 32,
                style="class:panel",
            ),
            Condition(lambda: self.panel in ("side", "rail")),
        )
        body = HSplit(
            [
                line_bar(self.header, "class:panel"),
                line_bar(self.session_line),
                VSplit([transcript, side]),
                line_bar(self.status_line),
                ConditionalContainer(line_bar(self.footer), Condition(lambda: self.panel == "bottom")),
                self.editor,
                self.search,
                line_bar(self.hints, "class:panel"),
            ]
        )
        menu = Float(xcursor=True, ycursor=True, content=CompletionsMenu(max_height=9, scroll_offset=1))
        depth = None
        if "NO_COLOR" in os.environ:
            depth = ColorDepth.DEPTH_1_BIT
        elif os.getenv("COLORTERM") in ("truecolor", "24bit") or os.getenv("WT_SESSION"):
            depth = ColorDepth.DEPTH_24_BIT
        self.app = Application(
            color_depth=depth,
            layout=Layout(FloatContainer(body, floats=[menu]), focused_element=self.editor),
            key_bindings=self.bindings(),
            full_screen=True,
            style=DynamicStyle(lambda: self.styles[self.obs.settings.theme]),
            include_default_pygments_style=False,
            min_redraw_interval=0.035,
            refresh_interval=0.35,
        )
        self.app.ttimeoutlen = 0.15
        self.app.timeoutlen = 0.35

    @property
    def size(self):
        return self.app.output.get_size()

    def git_branch(self):
        try:
            proc = subprocess.run(
                ["git", "branch", "--show-current"],
                cwd=self.agent.ctx.cwd,
                capture_output=True,
                timeout=1,
                encoding="utf-8",
                errors="replace",
            )
            return one_line(proc.stdout)
        except (OSError, subprocess.TimeoutExpired):
            return ""

    def editor_height(self):
        width = max(1, self.size.columns - 6)
        lines = sum(1 + get_cwidth(line) // width for line in self.editor.text.split("\n")[:5])
        return min(5, lines)

    def suggest(self, buf):
        prefix = buf.document.text_before_cursor
        # TextArea normally offers completions for nonempty input. Also open the menu on '/'.
        if prefix == "/" and not buf.complete_state:
            buf.start_completion(select_first=False)

    def load_history(self):
        self.view.blocks.clear()
        self.view.scroll = 0
        self.view.streaming = False
        self.view.append(
            "welcome", "Control Code   /   F1 快捷键   F2 观测项   F3 折叠   Ctrl+P 命令   /settings", {}
        )
        self.view.append(
            "info", "输入 / 浏览命令，@ 补全工作区路径。用 /theme 切换配色，/cc demo 预览状态。", {}
        )
        for msg in self.agent.session.messages:
            role = msg["role"]
            if role == "assistant":
                for call in msg.get("tool_calls", []):
                    self.view.append("tool", call.get("function", {}).get("name", "tool"), {})
            if msg.get("content"):
                if role == "tool":
                    self.view.append("info", "历史工具返回  " + msg["content"][:240], {})
                else:
                    self.view.append("content" if role == "assistant" else role, msg["content"], {})
        self.view.streaming = False

    def show_sprite(self):
        settings = self.obs.settings
        return (
            settings.mascot
            and self.panel == "side"
            and "NO_COLOR" not in os.environ
            and self.size.rows >= len(settings.fields.split()) + self.editor_height() + 21
        )

    def header(self):
        agent, model = self.agent, self.agent.model
        trust = agent.policy.trust_mode
        face, _ = self.cc.frame(self.obs, self.busy, self.approval)
        mark = "[" + FACES[face][0] + "] " if self.obs.settings.mascot and not self.show_sprite() else ""
        preset = getattr(agent, "preset", "mini")
        if getattr(getattr(agent, "memory", None), "enabled", False):
            preset += " · 记忆开启"
        return [
            ("class:title", "  " + mark + "CONTROL CODE  " + preset + "  "),
            ("class:warn" if trust else "class:good", "信任模式" if trust else "默认确认"),
            ("class:muted", "   /   "),
            ("class:ink", one_line(model.model)),
            ("class:soft", "  " + (model.reasoning_effort or "default")),
            ("class:muted", "   ·   " + one_line(self.controller.profile.name)),
        ]

    def session_line(self):
        agent = self.agent
        return [
            ("class:muted", "  会话  "),
            ("class:ink", one_line(agent.session.path.stem)),
            ("class:muted", "    /    " + one_line(agent.ctx.cwd.name) + "   " + self.branch),
        ]

    @property
    def panel(self):
        return panel_layout(self.obs.settings, self.size.columns)

    def metrics(self):
        items = list(observations(self.obs, self.controller.window, compact=self.panel != "side"))
        start = self.panel_offset % max(1, len(items))
        return items[start:] + items[:start]

    def sidebar(self):
        if self.panel == "rail":
            out = [("class:title", " 观测   F3 / F4\n")]
            for label, value, style, progress in self.metrics():
                out.extend([("class:muted", "\n " + label + "\n"), ("class:" + style, " " + value + "\n")])
                if progress:
                    out.append(("class:" + style, " " + progress + "\n"))
            return out
        out = [("class:title", "\n  观测"), ("class:muted", "    F3 折叠  F4 轮换\n\n")]
        if self.show_sprite():
            out.extend(
                sprite(PALETTES[self.obs.settings.theme], *self.cc.frame(self.obs, self.busy, self.approval))
            )
        for label, value, style, progress in self.metrics():
            pad = " " * max(1, 28 - get_cwidth(label + value))
            out.extend([("class:muted", "  " + label + pad), ("class:" + style, value + "\n")])
            if progress:
                out.append(("class:" + style, "  " + progress + "\n"))
        out.append(("class:muted", "\n  /context   /cache   /trace"))
        return out

    def footer(self):
        items = self.metrics()
        out, used = [], 0
        for index, (label, value, style, progress) in enumerate(items):
            prefix = f"  {label} "
            if progress and self.size.columns >= 90 and label == "窗口":
                value = progress + " " + value
            width = get_cwidth(prefix + value)
            if used + width + (9 if index + 1 < len(items) else 0) > self.size.columns and index:
                out.append(("class:muted", f"  +{len(items) - index} F4"))
                break
            out.extend([("class:muted", prefix), ("class:" + style, value)])
            used += width
        return out

    def status_line(self):
        if self.approval:
            return [("class:warn bold", "  等待确认    y 允许    n / Enter 拒绝    PgUp 查看上文")]
        if self.busy and self.obs.cancelled:
            return [("class:warn", "  正在取消，等待当前网络或工具操作返回…")]
        elapsed = f"   {monotonic() - self.started:.1f}s" if self.busy else ""
        scroll = f"   ↑ {self.view.scroll} 行 · PgDn 返回" if self.view.scroll else ""
        return [
            ("class:title", "  " + one_line(self.obs.phase) + elapsed),
            ("class:muted", f"   ·   {self.obs.settings.mode}{scroll}"),
        ]

    def hints(self):
        if self.picking:
            return [("class:muted", "  ↑ ↓ 移动    空格选择    F2 应用    Esc 取消")]
        if self.busy:
            return [("class:muted", "  Ctrl+C 取消任务    PgUp / PgDn 翻页")]
        hints = "  F1 快捷键    F2 观测项    F3 折叠    Ctrl+P 命令"
        if self.size.columns >= 98:
            hints += "    Ctrl+O 工具    Ctrl+T 思考    Alt+Enter 换行"
        return [("class:muted", hints)]

    def add(self, kind, text, meta=None):
        self.view.append(kind, text, meta or {})
        self.app.invalidate()

    def dispatch(self, kind, text, **meta):
        self.loop.call_soon_threadsafe(self.add, kind, text, meta)

    def confirm(self, _question):
        future = Future()
        self.loop.call_soon_threadsafe(self.request_approval, future)
        return future.result()

    def request_approval(self, future):
        if self.obs.cancelled or self.app.is_done:
            future.set_result(False)
            return
        self.approval = future
        self.app.invalidate()

    def decide(self, approved):
        future, self.approval = self.approval, None
        future.set_result(approved)
        self.add("info", "已允许" if approved else "已拒绝")

    def cancel(self):
        self.obs.cancel.set()
        if self.approval:
            self.decide(False)

    async def task(self, line):
        try:
            answer = await asyncio.to_thread(self.agent.run, line)
            if self.agent.stop_reason != "final":
                self.add("warn", answer)
            if self.obs.settings.usage != "off" and len(self.obs.rows) - self.obs.task_start > 1:
                self.add("info", "任务累计  " + self.obs.stats_text(self.obs.task_start))
        except KeyboardInterrupt:
            self.add("warn", "已取消本次任务。")
        except Exception as exc:
            self.add("error", str(exc))
        finally:
            self.cc.finished(self.obs)
            self.busy = False
            self.app.invalidate()

    def open_picker(self):
        self.picking = True
        self.picker.current_values = self.obs.settings.fields.split()
        self.app.layout.focus(self.picker)

    def submit(self, line):
        line = line.strip()
        if not line or self.busy:
            return
        self.view.scroll = 0
        if not line.startswith("/"):
            self.add("user", line)
            self.cc.play()
            self.busy = True
            self.obs.cancel.clear()
            self.started = monotonic()
            self.app.create_background_task(self.task(line))
            return
        if line == "/statusline":
            self.open_picker()
            return
        try:
            result = self.controller.execute(line)
            if line.split()[0].lower() in ("/panel", "/ui", "/statusline"):
                self.panel_offset = 0
            if result.action == "exit":
                self.app.exit()
            elif result.action == "mascot":
                self.cc.play(result.text)
            elif result.action == "session":
                self.cc = Companion()
                self.load_history()
                self.add("info", result.text)
            elif result.action == "clear":
                self.view.blocks.clear()
            elif result.action == "copy":
                self.copy(result.text)
            else:
                self.add(result.action, result.text)
        except (Exception, SystemExit) as exc:
            self.add("error", str(exc))

    def copy(self, text):
        command = (
            ["clip.exe"]
            if sys.platform == "win32"
            else ["pbcopy"]
            if sys.platform == "darwin"
            else ["wl-copy"]
            if os.getenv("WAYLAND_DISPLAY")
            else ["xclip", "-selection", "clipboard"]
        )
        try:
            data = text.encode("utf-16le" if sys.platform == "win32" else "utf-8")
            subprocess.run(command, input=data, check=True, timeout=3, capture_output=True)
            self.add("info", "已复制最近回答")
        except (OSError, subprocess.SubprocessError):
            self.add("warn", "系统剪贴板不可用，可用 /export 导出。")

    def bindings(self):
        keys = KeyBindings()
        editing = has_focus(self.editor)
        waiting = Condition(lambda: self.approval is not None)
        idle = editing & Condition(lambda: not self.busy)

        @keys.add("f3", filter=editing & ~waiting)
        def fold(event):
            self.panel_offset = 0
            self.obs.settings.set_panel("toggle")

        @keys.add("f4", filter=editing & ~waiting)
        def rotate(event):
            self.panel_offset += 1

        @keys.add("f2", filter=idle)
        def choose(event):
            self.open_picker()

        @keys.add("f2", filter=has_focus(self.picker))
        def apply_fields(event):
            self.picking = False
            self.app.layout.focus(self.editor)
            self.submit("/statusline " + (" ".join(self.picker.current_values) or "off"))

        @keys.add("escape", filter=has_focus(self.picker))
        @keys.add("c-c", filter=has_focus(self.picker))
        def close_fields(event):
            self.picking = False
            self.app.layout.focus(self.editor)

        @keys.add("enter", filter=editing)
        def enter(event):
            if self.approval:
                self.decide(False)
                return
            if self.busy:
                return
            buf = event.current_buffer
            if buf.complete_state and buf.complete_state.current_completion:
                buf.complete_state = None
                return
            value = buf.text
            buf.reset(append_to_history=True)
            self.submit(value)

        @keys.add("y", filter=waiting)
        @keys.add("Y", filter=waiting)
        @keys.add("n", filter=waiting)
        @keys.add("N", filter=waiting)
        def approve(event):
            self.decide(event.data.lower() == "y")

        @keys.add("escape", "enter", filter=idle)
        def newline(event):
            event.current_buffer.insert_text("\n")

        @keys.add("tab", filter=idle)
        def complete(event):
            buf = event.current_buffer
            if buf.complete_state:
                buf.complete_next()
            else:
                buf.start_completion(select_first=True)

        @keys.add("escape", filter=editing)
        @keys.add("c-c", filter=editing)
        def interrupt(event):
            if self.approval and event.key_sequence[0].key == "escape":
                self.decide(False)
            elif self.busy:
                self.cancel()
            elif event.current_buffer.complete_state:
                event.current_buffer.cancel_completion()
            else:
                event.current_buffer.reset()

        @keys.add("c-d", filter=editing)
        def quit_app(event):
            if self.approval:
                self.decide(False)
            elif not self.busy:
                if event.current_buffer.text:
                    event.current_buffer.delete()
                else:
                    self.app.exit()

        @keys.add("pageup", filter=editing)
        @keys.add("pagedown", filter=editing)
        def page(event):
            delta = max(1, self.view.height - 2)
            direction = 1 if event.key_sequence[0].key == "pageup" else -1
            self.view.scroll = max(0, self.view.scroll + direction * delta)

        @keys.add("c-p", filter=idle)
        def palette(event):
            buf = event.current_buffer
            if not buf.text:
                buf.insert_text("/")
            elif buf.text.startswith("/"):
                buf.start_completion(select_first=False)
            else:
                self.submit("/help")

        @keys.add("f1", filter=idle)
        def help_keys(event):
            self.add("info", KEYS)

        @keys.add("c-o", filter=idle)
        def tools(event):
            self.submit("/v")

        @keys.add("c-t", filter=idle)
        def thoughts(event):
            self.submit("/reasoning")

        @keys.add("c-l", filter=idle)
        def clear(event):
            self.submit("/clear")

        return keys

    def run(self):
        async def host():
            self.loop = asyncio.get_running_loop()
            try:
                await self.app.run_async()
            finally:
                self.cancel()

        asyncio.run(host())
