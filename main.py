"""Control Code · 只在入口选择宿主，评测仍直接使用 agent 包。"""

import argparse
import os
import sys
from pathlib import Path

from agent.config import add_budget_arguments, get_profile, load_config
from agent.delivery import read_policy
from agent.model import ModelClient
from agent.policy import Policy
from agent.presets import workspace
from agent.session import Session
from agent.tools import ToolContext
from control.commands import EFFORTS, Controller
from control.state import PANELS, PRESETS, THEMES, Monitor, Settings
from control.verification import add_verification, task_contract
from ui.plain import TerminalUI, confirm, run_plain


def parse_args():
    """
    定义命令行参数。argparse 是标准库，自动提供 --help 和参数校验。
    """
    parser = argparse.ArgumentParser(
        description="Control Code · Agent 交互控制台",
    )
    add_budget_arguments(parser)
    parser.add_argument("--config", default="config.toml", help="配置文件路径（默认 ./config.toml）")
    parser.add_argument("--profile", default=None, help="使用哪个 profile（默认取配置里的 default_profile）")
    parser.add_argument("--model", default=None, help="临时覆盖模型名")
    parser.add_argument(
        "--reasoning-effort",
        choices=("", *EFFORTS[1:]),
        default=None,
        help="临时覆盖 profile 的思考档位；空字符串表示不发送该参数",
    )
    parser.add_argument("--stream", action=argparse.BooleanOptionalAction, help="流式显示")
    parser.add_argument(
        "--thinking", action=argparse.BooleanOptionalAction, help="请求模型开启/关闭思考，仅兼容服务"
    )
    parser.add_argument(
        "--show-reasoning",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="显示服务返回的思考片段，不改变请求",
    )
    parser.add_argument("--base-url", default=None, help="临时覆盖 API 地址")
    parser.add_argument(
        "--resume",
        nargs="?",
        const="latest",
        default=None,
        help="恢复会话：不带值=最近一次，带值=指定 jsonl 文件",
    )
    parser.add_argument(
        "--trust", action="store_true", help="信任模式：普通 bash 命令免确认（危险命令仍然要问）"
    )
    parser.add_argument("--cwd", default=".", help="agent 的工作目录（默认当前目录）")
    parser.add_argument("--timeout", type=int, default=60, help="bash 命令超时秒数（默认 60）")
    parser.add_argument(
        "--verbose", action=argparse.BooleanOptionalAction, default=None, help="一开始就显示工具输出全文"
    )
    strategy = parser.add_mutually_exclusive_group()
    strategy.add_argument("--candidate", action="store_true", help="启用 Control 第一轮候选策略")
    strategy.add_argument(
        "--tea", action="store_true", help="启用新版 TEA，含稳定历史、独立小读取合批提示和写后字节核对"
    )
    add_verification(parser, strategies="--candidate 或 --tea")
    parser.add_argument("--agent", choices=("mini", "control"), default="control")
    parser.add_argument("--no-edit", dest="edit", action="store_false", help="不注册局部编辑")
    parser.add_argument("--no-search", dest="search", action="store_false", help="不注册 grep")
    parser.add_argument("--memory", action="store_true", help="加载本项目显式记忆并随请求发送")
    parser.add_argument("--mascot", action=argparse.BooleanOptionalAction, help="显示 CC")
    parser.add_argument("--animation", action=argparse.BooleanOptionalAction, help="CC 动画")
    parser.add_argument("--plain", action="store_true", help="普通滚动终端，无全屏快捷键")
    parser.add_argument("--ui", choices=PRESETS, help="界面预设")
    parser.add_argument("--theme", choices=THEMES, help="配色")
    parser.add_argument("--usage", choices=("compact", "detail", "off"), help="逐请求用量")
    parser.add_argument("--panel", choices=PANELS, help="全屏观测区布局")
    parser.add_argument("--statusline", help="空格或逗号分隔的观测项，off 隐藏")
    parser.add_argument("--context-window", type=int, help="本次初始模型的窗口大小，仅用于展示")
    args = parser.parse_args()
    if args.tea:
        args.candidate = True
        args.verification = args.verification or "direct"
    args.contract = task_contract(parser, args)
    if min(args.context_chars, args.output_chars) < 1 or args.keep_recent < 0:
        parser.error("字符预算必须为正，keep-recent 不能为负")
    if args.candidate:
        if args.agent != "control":
            parser.error(("--tea" if args.tea else "--candidate") + " 只用于 control")
        args.read_delivery = "preview_ref"
    try:
        read_policy(args.read_delivery, args.output_chars)
    except ValueError as exc:
        parser.error(str(exc))
    if args.agent == "mini" and args.memory:
        parser.error("mini 不加载项目记忆")
    if args.context_window is not None and args.context_window <= 0:
        parser.error("--context-window 必须为正数")
    return args


def build_agent(profile, args, session, ui):
    model = ModelClient.from_profile(
        profile,
        model=args.model or profile.model,
        base_url=args.base_url or profile.base_url,
        stream=args.stream,
        thinking=args.thinking,
        on_delta=ui.delta,
        reasoning_effort=args.reasoning_effort
        if args.reasoning_effort is not None
        else profile.reasoning_effort,
    )
    ctx = ToolContext(
        cwd=Path(args.cwd).resolve(), confirm=confirm, timeout=args.timeout, output_chars=args.output_chars
    )
    tea = getattr(args, "tea", False)
    agent = workspace(
        model,
        session,
        Policy(trust_mode=args.trust),
        ctx,
        ui,
        preset=args.agent,
        read_delivery=args.read_delivery,
        candidate=getattr(args, "candidate", False),
        batch_reads=tea,
        verify_writes=tea,
        verification=getattr(args, "contract", None),
        edit=args.edit,
        search=args.search,
        memory=args.memory,
        context_chars=args.context_chars,
        keep_recent=args.keep_recent,
    )
    if tea:
        agent.preset = "control-tea"
    return agent


def main():
    args = parse_args()
    config = Path(args.config)
    cfg = load_config(config)
    profile = get_profile(cfg, args.profile or cfg.get("default_profile", "deepseek"))
    directory = Path(__file__).parent / "sessions"
    resume = args.resume
    if resume == "latest":
        resume = Session.latest(directory)
        if not resume:
            raise SystemExit("暂无可恢复的会话。")
    session = Session(directory, resume)
    preferences = directory / "control-code.json"
    settings = Settings.load(preferences)
    if args.ui:
        settings.preset(args.ui)
    for name, value in (
        ("theme", args.theme),
        ("usage", args.usage),
        ("verbose", args.verbose),
        ("mascot", args.mascot),
        ("animation", args.animation),
        ("reasoning", args.show_reasoning),
    ):
        if value is not None:
            setattr(settings, name, value)
    if args.panel:
        settings.set_panel(args.panel)
    if args.statusline:
        try:
            settings.select(args.statusline)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc

    plain = args.plain or not (sys.stdin.isatty() and sys.stdout.isatty()) or os.getenv("TERM") == "dumb"
    # Keep the original plain-mode default unless an explicit display preference exists.
    if plain and args.show_reasoning is None and not args.ui and not preferences.exists():
        settings.reasoning = True
    ui = TerminalUI(settings=settings) if plain else Monitor(lambda *_a, **_kw: None, settings)
    agent = build_agent(profile, args, session, ui)
    try:
        controller = Controller(agent, profile, cfg, config, preferences, args.context_window)
        controller.switch(session)
        if plain:
            run_plain(controller)
        else:
            from ui.screen import Screen

            Screen(controller).run()
    finally:
        agent.model.http.close()


if __name__ == "__main__":
    main()
