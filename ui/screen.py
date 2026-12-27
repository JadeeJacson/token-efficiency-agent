"""Full screen view. All terminal updates happen on the prompt_toolkit event loop."""

import asyncio
import os
import subprocess
import sys
from urllib.parse import urlsplit
from concurrent.futures import Future
from time import monotonic

from prompt_toolkit import Application
from prompt_toolkit.output import ColorDepth
from prompt_toolkit.completion import Completer, Completion, PathCompleter, WordCompleter
from prompt_toolkit.filters import Condition, has_focus
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.layout import Layout, HSplit, VSplit, Window, FloatContainer, Float, ConditionalContainer
from prompt_toolkit.layout.controls import FormattedTextControl, UIControl, UIContent
from prompt_toolkit.layout.dimension import D as Dimension
from prompt_toolkit.layout.menus import CompletionsMenu
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.styles import Style, DynamicStyle
from prompt_toolkit.widgets import Button, Checkbox, CheckboxList, Dialog, Label, SearchToolbar, TextArea
from prompt_toolkit.utils import get_cwidth

from control.commands import COMMANDS, KEYS
from control.credentials import CredentialError, endpoint_for
from control.discovery import discover_models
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
            "dialog.body": f"bg:{palette.panel} {palette.ink}",
            "dialog.body text-area": f"bg:{palette.bg} {palette.ink}",
            "dialog.body label": palette.ink,
            "dialog.body button": f"bg:{palette.bg} {palette.ink}",
            "dialog.body button.focused": f"bg:{palette.accent} {palette.bg} bold",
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
        self.width = None
        self.selected = None
        self.streaming = False
        self.console = make_console()

    def append(self, kind, text, meta):
        if kind == "finish":
            self.streaming = False
            return
        old_last = self.blocks[-1] if self.blocks else None
        old_size = self._block_height(old_last, self.streaming) if self.scroll and self.width and old_last else 0
        if kind == "result":
            info = dict(meta.get("info", {}))
            name = meta.get("name", info.get("name", "工具"))
            call_id = info.get("call_id") or meta.get("call_id")
            pending = next((block for block in reversed(self.blocks)
                            if block.kind == "tool" and "result" not in block.meta
                            and (not call_id or not block.meta.get("call_id") or block.meta.get("call_id") == call_id)
                            and block.meta.get("name") == name), None)
            if pending is None:
                pending = Block("tool", name, {"name": name})
                self.blocks.append(pending)
            if "status" not in info:
                info["status"] = ("denied" if text.startswith(("[用户拒绝", "[策略拒绝")) else
                                  "interrupted" if text.startswith("[用户按") else
                                  "error" if text.startswith("Error:") or (name == "bash" and not text.endswith("[exit code: 0]")) else "ok")
            pending.meta.update(result=text, info=info, revision=pending.meta.get("revision", 0) + 1)
            self.streaming = False
            if self.scroll and self.width and pending is self.blocks[-1]:
                new_size = self._block_height(pending, False)
                self.scroll += max(0, new_size - old_size) if pending is old_last else new_size
            return
        delta = kind in ("reasoning", "content")
        if delta and self.streaming and self.blocks and self.blocks[-1].kind == kind:
            self.blocks[-1].text += text
        else:
            self.blocks.append(Block(kind, text, meta))
        self.streaming = delta
        if self.scroll and self.width and kind not in ("user", "ask"):
            last = self.blocks[-1]
            current_size = self._block_height(last, self.streaming)
            self.scroll += max(0, current_size - old_size) if last is old_last else current_size
        if kind in ("user", "ask"):
            self.scroll = 0

    def _block_height(self, block, streaming=False):
        if block is None or self.width is None:
            return 0
        return len(block.lines(self.console, self.owner.obs.settings, self.width - 4, streaming,
                               selected=block is self.selected)) + (0 if block.kind == "usage" else 1)

    def move_selection(self, direction):
        choices = [b for b in self.blocks if b.kind in ("tool", "reasoning")]
        if not choices:
            return False
        if self.selected not in choices:
            self.selected = choices[-1]
        else:
            index = max(0, min(len(choices) - 1, choices.index(self.selected) + direction))
            self.selected = choices[index]
        after = self.blocks[self.blocks.index(self.selected) + 1:]
        self.scroll = max(0, sum(self._block_height(b, self.streaming and b is self.blocks[-1]) for b in after)
                          + self._block_height(self.selected) - self.height + 1)
        return True

    def toggle_selected(self):
        if self.selected not in self.blocks or self.selected.kind not in ("tool", "reasoning"):
            return False
        self.selected.expanded = not self.selected.is_expanded(self.owner.obs.settings)
        self.selected.key = None
        return True

    def mark_final(self):
        for block in reversed(self.blocks):
            if block.kind == "tool":
                return
            if block.kind == "content":
                block.meta["final"] = True
                block.key = None
                return

    def mouse_handler(self, mouse_event):
        if mouse_event.event_type == MouseEventType.SCROLL_UP:
            self.scroll += 3
        elif mouse_event.event_type == MouseEventType.SCROLL_DOWN:
            self.scroll = max(0, self.scroll - 3)
        else:
            return NotImplemented
        self.owner.app.invalidate()

    def create_content(self, width, height):
        self.height = max(1, height)
        self.width = width
        rows = []
        settings = self.owner.obs.settings
        # Work backwards until the visible area is full. Older blocks render on demand.
        for index, block in enumerate(reversed(self.blocks)):
            group = block.lines(self.console, settings, width - 4, self.streaming and index == 0,
                                selected=block is self.selected)
            rows.extend(reversed(group))
            if block.kind != "usage":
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
        self.setup_active = False
        self.setup_key_only = False
        self.setup_target = None
        self.setup_name = TextArea(multiline=False)
        self.setup_url = TextArea(multiline=False)
        self.model_completer = WordCompleter([], WORD=True)
        self.setup_model = TextArea(multiline=False, completer=self.model_completer)
        self.setup_key = TextArea(multiline=False, password=True)
        self.effort_completer = WordCompleter([])
        self.setup_effort = TextArea(multiline=False, completer=self.effort_completer)
        self.setup_remember = Checkbox("记住 API Key（当前 Windows 用户、本机）", checked=controller.credentials.available)
        self.setup_has_saved = False
        self.setup_credential_status = ""
        self.setup_error = ""
        self.setup_models = {}
        self.discovery_generation = 0
        self.setup_model.buffer.on_text_changed += self.update_model_efforts
        self.setup_url.buffer.on_text_changed += self.clear_discovery
        self.setup_name.buffer.on_text_changed += self.clear_discovery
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
        editing_provider = Condition(lambda: not self.setup_key_only)
        setup_kb = KeyBindings()

        @setup_kb.add("tab", filter=has_focus(self.setup_key) & editing_provider)
        def discover_on_tab(event):
            event.app.layout.focus_next()
            self.start_discovery()

        def select_option(event, direction):
            if event.current_buffer.complete_state:
                if direction > 0:
                    event.current_buffer.complete_next()
                else:
                    event.current_buffer.complete_previous()
            else:
                values = self.model_completer.words if event.app.layout.has_focus(self.setup_model) else self.effort_completer.words
                if values:
                    current = event.current_buffer.text
                    index = (values.index(current) + direction) % len(values) if current in values else (0 if direction > 0 else len(values) - 1)
                    event.current_buffer.text = values[index]

        choice_field = (has_focus(self.setup_model) | has_focus(self.setup_effort)) & editing_provider

        @setup_kb.add("down", filter=choice_field)
        def select_next(event):
            select_option(event, 1)

        @setup_kb.add("up", filter=choice_field)
        def select_previous(event):
            select_option(event, -1)

        roomy = Condition(lambda: self.size.rows >= 32)
        def spacer():
            return ConditionalContainer(Window(height=1), roomy & editing_provider)

        setup_fields = HSplit([
            line_bar(lambda: [("class:title bold", "  【Tab】下一个输入框     【Shift+Tab】返回上一个")]),
            spacer(),
            ConditionalContainer(Label(text="服务名称（英文字母、数字、_ 或 -）"), editing_provider),
            ConditionalContainer(self.setup_name, editing_provider),
            spacer(),
            ConditionalContainer(Label(text="OpenAI 兼容 API 地址"), editing_provider),
            ConditionalContainer(self.setup_url, editing_provider),
            spacer(),
            ConditionalContainer(line_bar(lambda: [("class:ink", f"服务 {self.setup_target} · {self.setup_url.text}")]), ~editing_provider),
            Label(text="API Key（隐藏输入；本地服务可留空）"), self.setup_key,
            ConditionalContainer(self.setup_remember, Condition(lambda: self.controller.credentials.available)),
            line_bar(lambda: [("class:soft", self.setup_credential_status)]),
            ConditionalContainer(Button(text="删除已保存的 API Key", handler=self.delete_saved_key),
                                 Condition(lambda: self.setup_has_saved)),
            ConditionalContainer(Label(text="离开密钥框将向上述地址请求 /models，发送密钥；失败可手动输入。"), editing_provider),
            spacer(),
            ConditionalContainer(Label(text="模型 ID（输入或按 ↑ / ↓ 切换已获取模型）"), editing_provider),
            ConditionalContainer(self.setup_model, editing_provider),
            spacer(),
            ConditionalContainer(Label(text="思考档位（留空为默认；↑ / ↓ 选已声明的档位）"), editing_provider),
            ConditionalContainer(self.setup_effort, editing_provider),
            ConditionalContainer(Button(text="修改地址和模型", handler=lambda: self.open_setup(self.setup_target)), ~editing_provider),
            line_bar(lambda: [("class:warn", self.setup_error)]),
            line_bar(lambda: [("class:title bold", "  Tab 下一个  ·  Shift+Tab 上一个  ·  ↑ / ↓ 选择")]),
        ], padding=0, key_bindings=setup_kb)
        dialog = Dialog(title="配置服务", body=setup_fields, buttons=[
            Button(text="保存并切换", handler=self.save_setup),
            Button(text="取消", handler=self.cancel_setup),
        ], width=Dimension(preferred=76), modal=True)
        overlay = Float(content=ConditionalContainer(dialog, Condition(lambda: self.setup_active)))
        depth = None
        if "NO_COLOR" in os.environ:
            depth = ColorDepth.DEPTH_1_BIT
        elif os.getenv("COLORTERM") in ("truecolor", "24bit") or os.getenv("WT_SESSION"):
            depth = ColorDepth.DEPTH_24_BIT
        self.app = Application(
            color_depth=depth,
            layout=Layout(FloatContainer(body, floats=[overlay, menu]), focused_element=self.editor),
            key_bindings=self.bindings(),
            full_screen=True,
            mouse_support=True,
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
        self.view.selected = None
        self.view.streaming = False
        self.view.append(
            "welcome", "Control Code   /   F1 快捷键   F2 观测项   F3 折叠   Ctrl+P 命令   /settings", {}
        )
        self.view.append(
            "info", "输入 / 浏览命令，@ 补全工作区路径。用 /theme 切换配色，/cc demo 预览状态。", {}
        )
        calls = {}
        for msg in self.agent.session.messages:
            role = msg["role"]
            if role == "tool":
                call_id = msg.get("tool_call_id")
                name = calls.get(call_id, "工具")
                self.view.append("result", msg.get("content", ""), {"name": name, "call_id": call_id})
            elif msg.get("content"):
                self.view.append("content" if role == "assistant" else role, msg["content"],
                                 {"final": role == "assistant" and not msg.get("tool_calls")})
            if role == "assistant":
                for call in msg.get("tool_calls", []):
                    name = call.get("function", {}).get("name", "tool")
                    call_id = call.get("id")
                    calls[call_id] = name
                    self.view.append("tool", name, {"name": name, "call_id": call_id})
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
        scroll = f"   ↑ {self.view.scroll} 行 · F8 返回最新" if self.view.scroll else ""
        return [
            ("class:title", "  " + one_line(self.obs.phase) + elapsed),
            ("class:muted", f"   ·   {self.obs.settings.mode}{scroll}"),
        ]

    def hints(self):
        if self.picking:
            return [("class:muted", "  ↑ ↓ 移动    空格选择    F2 应用    Esc 取消")]
        if self.busy:
            return [("class:muted", "  Ctrl+C 取消任务    PgUp / PgDn 翻页")]
        hints = "  滚轮/PgUp/PgDn 浏览  F5/F6 选块  F7 展开  F8 最新  F1 帮助"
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
            if self.agent.stop_reason == "final":
                self.view.mark_final()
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

    def clear_discovery(self, _buffer):
        self.discovery_generation += 1
        self.setup_models = {}
        self.model_completer.words = []
        self.effort_completer.words = []
        self.setup_error = ""
        self.setup_has_saved = False
        if self.setup_key.text:
            self.setup_key.text = ""
            self.setup_credential_status = "服务名或地址已更改，请重新输入 API Key"
        else:
            self.setup_credential_status = "填写地址后可保存至系统凭据管理器" if self.controller.credentials.available else "系统凭据库不可用；密钥仅本次使用"

    def update_model_efforts(self, _buffer):
        efforts = self.setup_models.get(self.setup_model.text, [])
        self.effort_completer.words = efforts
        if self.setup_models:
            self.setup_error = (
                f"当前模型声明的思考档位：{', '.join(efforts)}"
                if efforts else "服务未声明此模型的思考档位，可留空或手动填写"
            )

    def open_setup(self, name=None, *, key_only=False):
        name = name or ("" if self.controller.needs_setup else self.controller.profile.name)
        data = self.controller.cfg.get("profiles", {}).get(name, {})
        self.setup_name.text = name
        self.setup_url.text = os.getenv(data.get("base_url_env", "")) or data.get("base_url", "")
        self.setup_model.text = os.getenv(data.get("model_env", "")) or data.get("model", "")
        self.setup_effort.text = os.getenv(data.get("reasoning_effort_env", "")) or data.get("reasoning_effort", "")
        self.setup_key.text = ""
        self.setup_error = ""
        self.setup_models = {}
        self.model_completer.words = []
        self.discovery_generation += 1
        self.setup_key_only = key_only
        self.setup_target = name
        self.setup_remember.checked = self.controller.credentials.available
        self.refresh_saved_key()
        self.setup_active = True
        self.app.layout.focus(self.setup_key if key_only else self.setup_name)
        self.app.invalidate()

    def cancel_setup(self):
        self.discovery_generation += 1
        self.setup_key.text = ""
        self.setup_active = False
        self.app.layout.focus(self.editor)
        if self.controller.needs_setup:
            self.add("warn", "尚未配置服务；输入 /setup 继续。")

    def save_setup(self):
        try:
            if self.setup_key_only:
                key = self.setup_key.text.strip()
                if not key:
                    key = self.controller.key_for(self.setup_target, self.controller.cfg["profiles"][self.setup_target])
                if not key:
                    raise ValueError("请输入 API Key")
                self.controller.activate_profile(
                    self.controller.cfg, self.setup_target, key, remember=self.setup_remember.checked
                )
            else:
                self.controller.configure_provider(
                    self.setup_name.text, self.setup_url.text, self.setup_model.text, self.setup_key.text.strip(),
                    self.setup_effort.text, remember=self.setup_remember.checked,
                )
        except (Exception, SystemExit) as exc:
            self.setup_error = str(exc).splitlines()[0]
            self.app.invalidate()
            return
        self.setup_key.text = ""
        self.discovery_generation += 1
        self.setup_active = False
        self.app.layout.focus(self.editor)
        storage = ("API Key 已保存到系统凭据管理器" if self.setup_remember.checked and self.controller.profile.api_key
                   else "本次密钥未保存；如有旧密钥，可在 /setup 中删除")
        self.add("info", f"已切换服务 {self.controller.profile.name} · {self.agent.model.model}；{storage}。")

    def refresh_saved_key(self):
        self.setup_has_saved = False
        if not self.controller.credentials.available:
            self.setup_credential_status = "系统凭据库不可用；密钥仅本次使用"
            return
        if not self.setup_name.text.strip() or not self.setup_url.text.strip():
            self.setup_credential_status = "填写服务名称和地址后可查看已保存状态"
            return
        try:
            self.setup_has_saved = self.controller.remembered(self.setup_name.text.strip(), self.setup_url.text.strip())
            self.setup_credential_status = "系统凭据：已保存" if self.setup_has_saved else "系统凭据：尚未保存"
        except (CredentialError, ValueError):
            self.setup_credential_status = "系统凭据状态暂不可用；取消勾选可仅本次使用"

    def delete_saved_key(self):
        try:
            self.controller.forget_credential(self.setup_name.text.strip(), self.setup_url.text.strip())
        except (CredentialError, ValueError):
            self.setup_error = "无法删除系统凭据；请检查 Windows 凭据管理器"
            return
        self.setup_has_saved = False
        self.setup_remember.checked = False
        self.setup_credential_status = "已删除已保存的密钥；当前会话仍可使用已加载的密钥"
        self.app.layout.focus(self.setup_key)

    def start_discovery(self):
        url = self.setup_url.text.strip().rstrip("/")
        name = self.setup_name.text.strip()
        key = self.setup_key.text.strip()
        data = self.controller.cfg.get("profiles", {}).get(name, {})
        old_url = endpoint_for(data)
        if data and not key and old_url == url:
            try:
                key = self.controller.key_for(name, data)
            except CredentialError:
                self.setup_error = "无法读取已保存的密钥，请手动输入"
                return
        self.refresh_saved_key()
        self.discovery_generation += 1
        generation = self.discovery_generation
        self.setup_error = "正在获取模型列表…"
        self.app.invalidate()

        async def lookup():
            try:
                models = await asyncio.to_thread(discover_models, url, key)
            except ValueError as exc:
                if self.setup_active and generation == self.discovery_generation:
                    self.setup_error = str(exc)
                    self.app.invalidate()
                return
            if not self.setup_active or generation != self.discovery_generation or self.setup_url.text.strip().rstrip("/") != url:
                return
            self.setup_models = models
            self.model_completer.words = list(models)
            if not self.setup_model.text:
                self.setup_model.text = next(iter(models))
            self.update_model_efforts(None)
            efforts = models.get(self.setup_model.text, [])
            self.setup_error = (
                f"已获取 {len(models)} 个模型；当前模型档位：{', '.join(efforts)}"
                if efforts else f"已获取 {len(models)} 个模型；服务未声明思考档位"
            )
            self.app.invalidate()

        self.app.create_background_task(lookup())

    def submit(self, line):
        line = line.strip()
        if not line or self.busy:
            return
        if not line.startswith("/"):
            if self.controller.needs_setup:
                self.add("warn", "请先使用 /setup 配置服务。")
                return
            self.view.scroll = 0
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
        if line == "/setup":
            self.open_setup()
            return
        if line.startswith("/profile "):
            name = line.split(maxsplit=1)[1].strip()
            data = self.controller.cfg.get("profiles", {}).get(name, {})
            url = os.getenv(data.get("base_url_env", "")) or data.get("base_url", "")
            try:
                key = self.controller.key_for(name, data) if data else ""
            except CredentialError:
                key = ""
            if data and not key and urlsplit(url).hostname not in ("localhost", "127.0.0.1", "::1"):
                self.open_setup(name, key_only=True)
                return
        try:
            result = self.controller.execute(line)
            command = line.split()[0].lower()
            if command in ("/v", "/reasoning"):
                block_kind = "tool" if command == "/v" else "reasoning"
                for block in self.view.blocks:
                    if block.kind == block_kind:
                        block.expanded = None
                        block.key = None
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

        @keys.add("f5", filter=editing & ~waiting)
        @keys.add("f6", filter=editing & ~waiting)
        def select_block(event):
            direction = -1 if event.key_sequence[0].key == "f5" else 1
            self.view.move_selection(direction)

        @keys.add("f7", filter=editing & ~waiting)
        def toggle_block(event):
            self.view.toggle_selected()

        @keys.add("f8", filter=editing & ~waiting)
        def latest(event):
            self.view.scroll = 0
            self.view.selected = None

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

    def run(self, *, first_setup=False):
        async def host():
            self.loop = asyncio.get_running_loop()
            if first_setup:
                self.open_setup()
            elif not self.controller.profile.api_key and urlsplit(self.agent.model.base_url).hostname not in ("localhost", "127.0.0.1", "::1"):
                self.open_setup(self.controller.profile.name, key_only=True)
            try:
                await self.app.run_async()
            finally:
                self.cancel()

        asyncio.run(host())
