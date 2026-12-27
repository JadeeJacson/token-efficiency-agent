"""Scrollback-friendly fallback for pipes, basic terminals and --plain."""

from control.state import Monitor, Settings
from .render import PALETTES, clean, fragments, make_console, observations, rich_text


class TerminalUI(Monitor):
    def __init__(self, verbose=False, show_reasoning=True, *, settings=None):
        self.console = make_console()
        self.channel = None
        super().__init__(self.write, settings or Settings(verbose=verbose, reasoning=show_reasoning))

    def write(self, kind, text, **meta):
        palette = PALETTES[self.settings.theme]
        if kind in ("reasoning", "content"):
            if kind == "reasoning" and not self.settings.reasoning:
                return
            if self.channel != kind:
                if self.channel:
                    self.console.print()
                self.console.print(
                    "思考 › " if kind == "reasoning" else "回答 › ", style=palette.accent, end=""
                )
                self.channel = kind
            self.console.print(
                clean(text), end="", soft_wrap=True, style=palette.muted if kind == "reasoning" else None
            )
            return
        if self.channel:
            self.console.print()
            self.channel = None
        if kind != "finish":
            self.console.print(rich_text(fragments(kind, text, meta, self.settings), palette))

    def stats(self, start=0):
        self.write("info", self.stats_text(start))


def confirm(_):
    try:
        return input("允许执行吗？[y/N] ").strip().lower() in {"y", "yes"}
    except EOFError:
        return False


def run_plain(controller):
    agent = controller.agent
    ui = agent.ui
    ui.write("welcome", f"Control Code   {agent.model.model} · /help 命令 · /settings 偏好 · /exit 退出")
    while True:
        try:
            line = input("› ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        try:
            if line.startswith("/"):
                result = controller.execute(line)
                if result.action == "exit":
                    break
                if result.action == "copy":
                    ui.write("info", "普通模式请手动复制\n" + result.text)
                elif result.action == "mascot":
                    ui.write("info", "CC 预览请使用全屏模式。")
                elif result.action == "clear":
                    ui.write("info", "普通模式保留终端滚动历史。")
                elif line == "/keys":
                    ui.write("info", "普通模式支持 /help 查看命令，快捷键需使用全屏模式。")
                else:
                    ui.write(result.action, result.text)
                continue
            answer = agent.run(line)
            if agent.stop_reason != "final":
                ui.write("warn", answer)
            if len(ui.rows) - ui.task_start > 1 and ui.settings.usage != "off":
                ui.stats(ui.task_start)
            if ui.settings.fields and ui.settings.panel != "off":
                ui.write(
                    "info",
                    "  ".join(
                        f"{key} {value} {bar}".rstrip()
                        for key, value, _, bar in observations(ui, controller.window)
                    ),
                )
        except KeyboardInterrupt:
            ui.write("warn", "请求已中断，会话继续。")
        except (Exception, SystemExit) as exc:
            ui.write("error", str(exc))
