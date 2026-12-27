"""Local actions. The host implements clipboard, help overlays and view reset."""

from dataclasses import dataclass
from uuid import uuid4

from agent.config import get_profile, load_config
from agent.model import ModelClient
from agent.session import Session
from .state import FIELDS, THEMES, PRESETS, PANELS, cache_rate, money, number, percent, usage_text

EFFORTS = ("default", "none", "minimal", "low", "medium", "high", "xhigh", "max")
COMMANDS = {
    "help": "命令一览",
    "keys": "快捷键",
    "status": "会话与模型状态",
    "config": "生效配置（隐藏密钥）",
    "cc": "on / off / static / demo  像素伙伴",
    "memory": "list / set 键 内容 / forget 键 / on / off  项目备忘",
    "model": "[模型名]  切换当前服务的模型",
    "profile": "[名称]  重载服务配置",
    "effort": "[low / medium / high / default …]  推理档位",
    "thinking": "on / off / default  请求思考",
    "reasoning": "显示或折叠思考",
    "stream": "切换流式传输",
    "trust": "切换普通命令免确认",
    "theme": "[名称]  配色",
    "ui": "normal / learn / eval  展示预设",
    "panel": "[auto / rail / bottom / off]  折叠或移动观测区",
    "settings": "[save]  查看或保存界面偏好",
    "statusline": "[字段列表 / off]  观测项与顺序",
    "usage": "[compact / detail / off]  用量与显示方式",
    "stats": "本次打开会话以来的用量",
    "context": "消息组成与裁剪",
    "cache": "缓存命中历史",
    "trace": "最近任务轨迹",
    "v": "切换工具详情",
    "last": "上次工具返回",
    "copy": "复制最近回答",
    "export": "导出本地 Markdown",
    "new": "新建会话",
    "sessions": "[编号]  查看或恢复会话",
    "save": "当前会话路径",
    "clear": "清屏保留会话",
    "exit": "退出",
}
KEYS = """Control Code    键盘操作
F3             折叠 / 还原观测区      F4           轮换观测项
F2             选择观测项             空格         勾选后 F2 应用
F1             快捷键                 Ctrl+P       命令面板
Enter          发送 / 采纳补全        Alt+Enter    换行
↑ ↓            输入历史 / 移动        Ctrl+R       搜索输入历史
Tab            补全命令或 @路径       Esc          关闭补全 / 取消任务
Ctrl+O         展开 / 折叠工具        Ctrl+T       展开 / 折叠思考
PgUp / PgDn    翻页                   Ctrl+L       清屏保留会话
Ctrl+C         清空输入 / 取消任务    Ctrl+D       空输入时退出
确认请求时按 y 允许，按 n、Enter 或 Esc 拒绝。"""
HELP = "\n".join(f"/{key:<12} {description}" for key, description in COMMANDS.items())


@dataclass(frozen=True)
class Response:
    text: str = ""
    action: str = "info"


class Controller:
    def __init__(self, agent, profile, cfg, config_path, preferences, window=None):
        self.agent = agent
        self.monitor = agent.ui
        self.profile = profile
        self.monitor.prices = profile.prices if agent.model.model == profile.model else None
        self.cfg = cfg
        self.config_path = config_path
        self.preferences = preferences
        self.window = window or self.capacity(agent.model.model)
        self.listed = []

    def capacity(self, model):
        profile = self.cfg["profiles"][self.profile.name]
        value = self.cfg.get("context_windows", {}).get(model)
        if value is None and model == self.profile.model and model == profile.get("model"):
            value = profile.get("context_window")
        if type(value) is int and value > 0:
            return value
        # Legacy configs predate the display-only table. Match only known project profiles.
        if value is None and model in {"qwen3.8-max", "qwen3.8-flash"}:
            return 1_000_000
        return None

    def status(self):
        agent, model = self.agent, self.agent.model
        return dict(
            agent=getattr(agent, "preset", "mini"),
            memory=getattr(getattr(agent, "memory", None), "enabled", False),
            session=agent.session.path.stem,
            cwd=str(agent.ctx.cwd),
            profile=self.profile.name,
            model=model.model,
            effort=model.reasoning_effort or "default",
            stream=model.stream,
            thinking=model.enable_thinking,
            trust=agent.policy.trust_mode,
            window=self.window,
            tools=list(agent.tools),
            timeout=agent.ctx.timeout,
            max_turns=agent.max_turns,
        )

    def choices(self, cmd):
        return {
            "cc": ("on", "off", "static", "demo"),
            "memory": ("list", "set", "forget", "on", "off"),
            "panel": PANELS,
            "theme": THEMES,
            "ui": tuple(PRESETS),
            "effort": EFFORTS,
            "usage": ("compact", "detail", "off"),
            "thinking": ("on", "off", "default"),
            "profile": tuple(self.cfg["profiles"]),
            "settings": ("save",),
            "statusline": (*FIELDS, "off"),
            "model": tuple(
                dict.fromkeys(
                    profile["model"] for profile in self.cfg["profiles"].values() if "model" in profile
                )
            ),
            "sessions": tuple(str(index + 1) for index in range(len(self.listed))),
        }.get(cmd, ())

    def switch(self, session):
        self.agent.session = session
        self.monitor.reset()
        self.listed = []
        for msg in reversed(session.messages):
            if msg["role"] == "tool":
                self.monitor.last_tool = msg["content"]
                break
        return Response(f"会话 {session.path.stem} · {len(session.messages)} 条消息", "session")

    def execute(self, command):
        words = command.strip().split(maxsplit=1)
        cmd = words[0].lower().removeprefix("/")
        arg = words[1].strip() if len(words) > 1 else ""
        agent, model, obs = self.agent, self.agent.model, self.monitor
        settings = obs.settings
        choices = self.choices(cmd)
        if cmd in ("theme", "effort", "thinking", "usage", "ui", "settings") and arg and arg not in choices:
            raise ValueError("可选值 " + " / ".join(choices))
        if cmd == "exit":
            return Response(action="exit")
        if cmd == "clear":
            return Response(action="clear")
        if cmd == "help":
            return Response(HELP)
        if cmd == "keys":
            return Response(KEYS)
        if cmd in ("status", "config"):
            return Response("\n".join(f"{key:12} {value}" for key, value in self.status().items()))
        if cmd == "theme":
            if arg:
                settings.theme = arg
            return Response(f"主题 {settings.theme}   ·   " + " / ".join(THEMES))
        if cmd == "ui":
            if arg:
                settings.preset(arg)
            return Response(f"预设 {settings.mode}   ·   normal / learn / eval")
        if cmd == "panel":
            settings.set_panel(arg or "toggle")
            return Response(f"观测区 {settings.panel} · F3 折叠或还原 · F4 轮换")
        if cmd == "settings":
            if arg == "save":
                settings.save(self.preferences)
                return Response(f"界面偏好已保存到 {self.preferences}")
            return Response(
                f"主题 {settings.theme} · 预设 {settings.mode} · 用量 {settings.usage}\n"
                f"工具全文 {settings.verbose} · 思考可见 {settings.reasoning}\n"
                f"CC {settings.mascot} · 动画 {settings.animation}\n"
                f"布局 {settings.panel} · 观测项 {settings.fields or 'off'}\n/settings save 保存这些界面偏好"
            )
        if cmd == "statusline":
            if arg:
                settings.select(arg)
            return Response(f"显示顺序 {settings.fields or 'off'}\n可选 " + " ".join(FIELDS) + " / off")
        if cmd == "cc":
            if arg in ("demo", "party", "nap"):
                settings.mascot = True
                return Response(arg, "mascot")
            if arg in ("on", "off", "static"):
                settings.mascot = arg != "off"
                settings.animation = arg == "on"
            elif arg:
                raise ValueError("可选 on / off / static / demo")
            return Response(
                f"CC {settings.mascot} · 动画 {settings.animation} · /cc on / off / static / demo"
            )
        if cmd == "memory":
            if not hasattr(agent, "memory"):
                raise ValueError("项目记忆仅在 --agent control 可用")
            return Response(agent.memory.command(arg))
        if cmd == "model":
            if arg and arg != model.model:
                if len(arg.split()) != 1:
                    raise ValueError("请指定单个模型名")
                model.model = arg
                obs.prices = self.profile.prices if arg == self.profile.model else None
                self.window = self.capacity(arg)
                obs.clear_request()
            return Response(f"模型 {model.model} · 服务 {self.profile.name}（/profile 切换服务）")
        if cmd == "profile":
            if arg:
                fresh = load_config(self.config_path)
                profile = get_profile(fresh, arg)
                replacement = ModelClient.from_profile(profile, on_delta=obs.delta)
                agent.model, self.cfg, self.profile = replacement, fresh, profile
                obs.prices = profile.prices
                model.http.close()
                self.window = self.capacity(replacement.model)
                obs.clear_request()
            return Response(
                f"服务 {self.profile.name} · {agent.model.model}  /  " + " ".join(self.cfg["profiles"])
            )
        if cmd == "effort":
            if arg:
                model.reasoning_effort = "" if arg == "default" else arg
            return Response(f"推理档位 {model.reasoning_effort or 'default'} · " + " / ".join(EFFORTS))
        if cmd == "thinking":
            if arg:
                model.enable_thinking = {"on": True, "off": False, "default": None}[arg]
            return Response(f"请求思考 {model.enable_thinking} · on / off / default")
        if cmd == "stream":
            model.stream = not model.stream
            return Response(f"流式传输 {model.stream}")
        if cmd == "trust":
            agent.policy.trust_mode = not agent.policy.trust_mode
            return Response(f"普通命令免确认 {agent.policy.trust_mode} · 敏感命令仍需确认", "warn")
        if cmd == "v":
            settings.verbose = not settings.verbose
            return Response("工具全文" if settings.verbose else "工具摘要")
        if cmd == "reasoning":
            settings.reasoning = not settings.reasoning
            return Response("展示思考" if settings.reasoning else "折叠思考（请求不变）")
        if cmd == "stats":
            return Response(obs.stats_text())
        if cmd == "usage":
            if arg:
                settings.usage = arg
                return Response("用量展示 " + arg)
            return Response(
                "上次请求  "
                + usage_text(obs.last, obs.prices)
                + "\n本次任务  "
                + obs.stats_text(obs.task_start)
                + "\n打开以来  "
                + obs.stats_text()
            )
        if cmd == "context":
            return Response(obs.context_text(self.window))
        if cmd == "trace":
            return Response(obs.trace_text())
        if cmd == "cache":
            lines = ["请求      输入      命中      命中率      费用"]
            for index, row in enumerate(obs.rows, 1):
                lines.append(
                    f"{index:>4} {number(row['input']):>10} {number(row['cached']):>10}"
                    f" {percent(cache_rate(row)):>10} {money(obs.costs[index - 1]):>10}"
                )
            return Response("\n".join(lines) + "\n" + obs.stats_text())
        if cmd == "last":
            return Response(obs.last_tool if obs.last_tool is not None else "暂无工具结果。")
        if cmd == "save":
            return Response(str(agent.session.path))
        if cmd == "new":
            return self.switch(Session(agent.session.dir))
        if cmd == "sessions":
            if arg:
                if not arg.isdecimal() or not 1 <= int(arg) <= len(self.listed):
                    raise ValueError("请先用 /sessions 列出会话，再指定编号")
                return self.switch(Session(agent.session.dir, self.listed[int(arg) - 1]))
            self.listed = sorted(
                agent.session.dir.glob("*.jsonl"),
                key=lambda session_path: session_path.stat().st_mtime,
                reverse=True,
            )
            return Response(
                "用 /sessions 编号 恢复\n"
                + "\n".join(
                    f"{position:3}  {session_path.stem}"
                    for position, session_path in enumerate(self.listed, 1)
                )
            )
        if cmd == "copy":
            for msg in reversed(agent.session.messages):
                if msg["role"] == "assistant" and msg["content"]:
                    return Response(msg["content"], "copy")
            return Response("暂无可复制的回答。")
        if cmd == "export":
            path = agent.session.dir / f"{agent.session.path.stem}-{uuid4().hex[:6]}.md"
            with path.open("x", encoding="utf-8") as out:
                for msg in agent.session.messages:
                    out.write(f"## {msg['role']}\n\n{msg.get('content', '')}\n\n")
            return Response(f"已导出对话及工具返回，分享前检查敏感信息 · {path}")
        raise ValueError("未知命令，请输入 /help")
