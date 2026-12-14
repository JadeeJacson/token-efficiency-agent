#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
main.py —— CLI 入口：把五个模块组装成一个能对话的 agent

运行方式（在项目目录下）：
    python main.py                     # 用默认 profile 开新会话
    python main.py --profile local     # 用 local profile（如 Ollama）
    python main.py --resume            # 恢复最近一次会话
    python main.py --trust             # 本次会话普通命令免确认

职责边界：本文件只做「组装 + 终端交互」，所有智能逻辑在 agent/ 包里。
"""

import argparse  # 标准库：解析命令行参数（--profile xxx 这种）
import sys
import os
import re
from agent.metrics import tokens, sums
from pathlib import Path

from agent.config import get_profile, load_config
from agent.loop import Agent
from agent.model import ModelClient
from agent.policy import Policy
from agent.session import Session
from agent.tools import BashTool, ReadTool, WriteTool, ToolContext


# ---- 终端颜色：ANSI 转义码 ----------------------------------------------
# 原理：终端把 \033[ 开头的特殊序列解释为「改变后面文字的颜色」，
# 直到遇到 \033[0m（RESET）恢复默认。不依赖任何第三方库。
GRAY = "\033[90m"     # 灰色：工具调用的次要信息，不抢正文
YELLOW = "\033[33m"   # 黄色：需要用户注意（确认请求）
GREEN = "\033[32m"    # 绿色：agent 的正式回答
CYAN = "\033[36m"     # 青色：系统提示
RESET = "\033[0m"     # 恢复默认颜色


if not sys.stdout.isatty() or "NO_COLOR" in os.environ:
    GRAY = YELLOW = GREEN = CYAN = RESET = ""


def clean(text):
    """屏蔽外部文本里的终端控制字符，保留缩进与换行。"""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", text)


# ---- 终端渲染器：注入给 Agent 的「UI 回调」对象 --------------------------

class TerminalUI:
    """
    Agent 循环里发生值得展示的事时，调用这个对象的方法画到终端。
    loop.py 对它一无所知，只约定方法名——这就是第 5 个文件里说的
    「工具/循环对传输方式无知」的落地：以后写 Web UI 就换个同方法的类。
    """

    def __init__(self, verbose=False, show_reasoning=True):
        self.verbose = verbose
        self.show_reasoning = show_reasoning
        self.rows = []
        self.channel = None

    def turn_start(self, turn):
        self.channel = None
        print(f"\n{CYAN}── 第 {turn} 轮 · 请求模型{RESET}", flush=True)

    def delta(self, kind, text):
        if kind == "reasoning" and not self.show_reasoning:
            return
        if self.channel != kind:
            if self.channel:
                print(RESET)
            self.channel = kind
            label = f"{GRAY}思考 › " if kind == "reasoning" else f"{GREEN}回答 › {RESET}"
            print(label, end="")
        print(clean(text), end="", flush=True)

    def turn_end(self, usage, ms):
        if self.channel:
            print(RESET)
        row = tokens(usage)
        self.rows.append(row)
        print(f"{GRAY}  {self.format_usage(row)}  ·  {ms / 1000:.2f}s{RESET}")

    @staticmethod
    def format_usage(row):
        def value(k):
            return f"{row[k]:,}" if row[k] is not None else "?"
        line = f"Token  输入 {value('input')}  输出 {value('output')}  合计 {value('total')}"
        for k, name in (("cached", "缓存命中"), ("reasoning", "推理")):
            if row[k] is not None:
                line += f"  ·  {name} {value(k)}"
        return line

    def stats(self, start=0):
        rows = self.rows[start:]
        if rows:
            print(f"{CYAN}  {len(rows)} 轮累计  {self.format_usage(sums(rows))}{RESET}")
        else:
            print("还没有收到模型用量。")


    def tool_start(self, name: str, summary: str):
        """工具开始执行：一行灰色摘要。"""
        print(f"{GRAY}工具 · {clean(name)}  {clean(summary)}{RESET}")

    def tool_result(self, name: str, result: str):
        """工具执行完毕：默认只显示前 5 行，verbose 显示全文。"""
        if self.verbose:
            shown = result
        else:
            lines = result.splitlines()
            shown = "\n".join(lines[:5])
            if len(lines) > 5:
                shown += f"\n{GRAY}  ...（共 {len(lines)} 行，/v 看全文）{RESET}"
        # 每行前面加缩进前缀，视觉上从属于上面的 ⚙ 行
        for line in shown.splitlines():
            print(f"{GRAY}  ↳ {clean(line)}{RESET}")

    def ask_start(self, name: str, question: str):
        """需要用户确认：黄色醒目显示完整内容。"""
        print(f"\n{YELLOW}── 请求确认（{name}）──{RESET}")
        print(f"{YELLOW}{clean(question)}{RESET}")


def make_confirm():
    """
    制造一个「问用户 y/n」的函数，注入到 ToolContext.confirm。

    为什么用「函数造函数」（闭包）而不是全局函数：
    confirm 的签名被 ToolContext 定死了（收一个字符串返回布尔值），
    如果它需要额外环境（比如别的 UI），闭包能把环境「包」进去。
    这里没额外环境，用闭包纯粹是保持和 UI 注入一致的风格。
    """
    def confirm(question: str) -> bool:
        # 问题正文已由 TerminalUI.ask_start 打印，这里只补一行询问。
        # 万一没有 UI（比如被测试代码调用），把问题自己打出来兜底。
        try:
            answer = input(f"{YELLOW}允许执行吗？[y/N]: {RESET}").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()  # 换行，避免 ^C 字符挤在行尾
            return False   # 输入流断了/用户按 Ctrl+C → 视为拒绝（默认拒绝原则）
        return answer in ("y", "yes")
        # 注意：直接回车（空字符串）不在列表里 → 视为拒绝。
        # 「默认拒绝」：用户没明确同意就是不同意。
    return confirm


# ---- 组装：把零件拼成一个 Agent ------------------------------------------

def build_agent(profile, args, session: Session) -> Agent:
    """
    依赖注入的「总装车间」：所有零件在这里创建并互相接线。
    看这一个函数就能明白整个系统的结构——这也是把它独立成函数的原因。
    """
    # 命令行参数覆盖配置文件（优先级：CLI > 配置文件）
    base_url = args.base_url or profile.base_url
    model_name = args.model or profile.model

    model = ModelClient.from_profile(
        profile, model=model_name, base_url=base_url, stream=args.stream, thinking=args.thinking,
        reasoning_effort=args.reasoning_effort if args.reasoning_effort is not None else profile.reasoning_effort,
    )
    policy = Policy(trust_mode=args.trust)
    ui = TerminalUI(verbose=args.verbose, show_reasoning=args.show_reasoning)
    model.on_delta = ui.delta
    ctx = ToolContext(cwd=Path(args.cwd).resolve(), confirm=make_confirm(),
                      timeout=args.timeout)

    agent = Agent(model=model, session=session, policy=policy, ctx=ctx, ui=ui)
    # 注册三个默认工具。以后加工具：写个 Tool 子类，在这里 register 一行
    for tool in (BashTool(), ReadTool(), WriteTool()):
        agent.register(tool)
    return agent


def parse_args():
    """
    定义命令行参数。argparse 是标准库，自动提供 --help 和参数校验。
    """
    parser = argparse.ArgumentParser(
        description="mini-agent：一个用于学习的最小 AI agent",
    )
    parser.add_argument("--config", default="config.toml",
                        help="配置文件路径（默认 ./config.toml）")
    parser.add_argument("--profile", default=None,
                        help="使用哪个 profile（默认取配置里的 default_profile）")
    parser.add_argument("--model", default=None, help="临时覆盖模型名")
    parser.add_argument(
        "--reasoning-effort",
        choices=["", "none", "minimal", "low", "medium", "high", "xhigh", "max"],
        default=None,
        help="临时覆盖 profile 的思考档位；空字符串表示不发送该参数",
    )
    parser.add_argument("--stream", action=argparse.BooleanOptionalAction, help="流式显示")
    parser.add_argument("--thinking", action=argparse.BooleanOptionalAction, help="请求模型开启/关闭思考，仅兼容服务")
    parser.add_argument("--show-reasoning", action=argparse.BooleanOptionalAction, default=True,
                        help="显示服务返回的思考片段，不改变请求")
    parser.add_argument("--base-url", default=None, help="临时覆盖 API 地址")
    parser.add_argument("--resume", nargs="?", const="latest", default=None,
                        help="恢复会话：不带值=最近一次，带值=指定 jsonl 文件")
    parser.add_argument("--trust", action="store_true",
                        help="信任模式：普通 bash 命令免确认（危险命令仍然要问）")
    parser.add_argument("--cwd", default=".",
                        help="agent 的工作目录（默认当前目录）")
    parser.add_argument("--timeout", type=int, default=60,
                        help="bash 命令超时秒数（默认 60）")
    parser.add_argument("--verbose", action="store_true",
                        help="一开始就显示工具输出全文")
    # ---- 高级特性讲解：action="store_true" 与 nargs="?" ------------------
    # store_true：开关型参数，写了 --trust 值为 True，不写为 False，不用带值。
    # nargs="?"：参数「可带可不带值」——--resume 单独写得到 "latest"，
    #   --resume a.jsonl 得到 "a.jsonl"，完全不写得到 default（None）。
    #   三种状态正好对应「不恢复 / 恢复最近 / 恢复指定」三种语义。
    return parser.parse_args()


HELP_TEXT = f"""{CYAN}可用命令：{RESET}
  /help            显示本帮助
  /exit            退出（会话已实时保存，无需手动存盘）
  /new             开一个新会话（当前会话文件保留）
  /save            显示当前会话文件路径
  /model [名字]    查看/切换模型（如 /model deepseek-reasoner）
  /profile [名字]  查看/切换 profile（重新读配置文件）
  /trust           切换信任模式（普通命令免确认）
  /v               切换工具输出详细模式
  /stats           本次打开会话以来的用量（? 表示缺失）
  /stream          切换流式请求
  /reasoning       显示或隐藏服务返回的思考内容（不影响用量）
  /thinking on|off|default  设置下一次请求的 enable_thinking
Ctrl+C：工具执行中=取消该次执行；输入提示符下=退出程序"""


# ---- 主函数：REPL ---------------------------------------------------------

def main():
    args = parse_args()

    # ---- 1. 加载配置、确定 profile ---------------------------------------
    cfg = load_config(Path(args.config))
    profile_name = args.profile or cfg.get("default_profile", "deepseek")
    profile = get_profile(cfg, profile_name)

    # ---- 2. 准备会话（新建或恢复）----------------------------------------
    # 会话文件固定放在【项目目录】下的 sessions/，而不是 --cwd 指定的
    # 工作目录——工作目录可能到处换，会话记录要有稳定的家。
    sessions_dir = Path(__file__).parent / "sessions"
    resume_path = None
    if args.resume == "latest":
        resume_path = Session.latest(sessions_dir)
        if resume_path is None:
            raise SystemExit("sessions/ 目录里还没有任何会话可恢复")
    elif args.resume:  # 用户指定了文件
        resume_path = Path(args.resume)
    session = Session(sessions_dir, resume_path)

    # ---- 3. 组装 agent ----------------------------------------------------
    agent = build_agent(profile, args, session)

    # ---- 4. 打印开场白 ----------------------------------------------------
    resumed_note = f"，已恢复 {len(session.messages)} 条历史消息" if resume_path else ""
    print(f"{CYAN}mini-agent v0.2 | profile={profile.name} "
          f"model={agent.model.model}{resumed_note}{RESET}")
    print(f"{CYAN}流式 {agent.model.stream} | 思考 {agent.model.enable_thinking} | 显示思考 {agent.ui.show_reasoning}{RESET}")
    print(f"{CYAN}工作目录: {args.cwd} | 输入 /help 看命令{RESET}\n")

    # ---- 5. REPL 主循环 ---------------------------------------------------
    # REPL = Read-Eval-Print Loop：读一行输入 → 处理 → 打印结果 → 循环。
    # 这是 Python 解释器本身的交互模式，我们给自己的 agent 也做一个。
    while True:
        # ---- Read：获取用户输入 ------------------------------------------
        try:
            user_text = input(f"{GREEN}you> {RESET}").strip()
        except KeyboardInterrupt:
            # 提示符下按 Ctrl+C = 优雅退出（会话是逐行追加保存的，不会丢）
            agent.model.http.close()
            print(f"\n{CYAN}再见。会话已保存: {agent.session.path}{RESET}")
            return
        except EOFError:
            # Ctrl+D（Linux/Mac）或输入流关闭，同样优雅退出
            agent.model.http.close()
            print(f"\n{CYAN}再见。会话已保存: {agent.session.path}{RESET}")
            return

        if not user_text:
            continue  # 空行直接重新提示

        # ---- 斜杠命令：本地处理，不发给模型 --------------------------------
        if user_text.startswith("/"):
            try:
                keep_running = handle_command(user_text, agent, agent.session, args, cfg)
            except (SystemExit, ValueError, OSError) as exc:
                print(f"切换失败，保留当前配置。{exc}")
                continue
            if not keep_running:
                agent.model.http.close()
                print(f"{CYAN}会话已保存: {agent.session.path}{RESET}")
                return
            continue

        # ---- Eval：交给 agent 跑循环；Print：显示最终回答 ------------------
        try:
            start = len(agent.ui.rows)
            answer = agent.run(user_text)
            if agent.stop_reason != "final":
                print(answer)
            if len(agent.ui.rows) - start > 1:
                agent.ui.stats(start)
        except KeyboardInterrupt:
            # 模型请求进行中按 Ctrl+C：放弃本轮，但会话不退出。
            # （工具执行中的 Ctrl+C 在 loop.py 内部已处理成观察值，到不了这里）
            print(f"\n{YELLOW}[已中断本轮请求，会话继续]{RESET}")
        except RuntimeError as e:
            # 网络重试全失败等「预期内故障」：报错但会话继续，
            # 用户检查网络后下一句还能接着聊——历史都在。
            print(f"\n{YELLOW}[请求失败] {e}{RESET}")
        except Exception as e:
            # 其他未预料 bug：打印完整堆栈方便学习排查，会话同样继续
            import traceback
            traceback.print_exc()
            print(f"{YELLOW}[出错了但会话继续] {type(e).__name__}: {e}{RESET}")


def handle_command(text: str, agent: Agent, session: Session, args, cfg) -> bool:
    """
    处理斜杠命令。返回 True=继续 REPL，False=退出。
    独立成函数的原因：main() 已经够长了，命令处理是清晰的子职责。
    """
    # split(maxsplit=1)：最多切一刀 → ["/model", "deepseek-reasoner"]
    # 这样参数里带空格也不会被切碎
    parts = text.split(maxsplit=1)
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/help":
        print(HELP_TEXT)

    elif cmd == "/exit":
        return False

    elif cmd == "/save":
        print(f"{CYAN}会话文件: {agent.session.path}{RESET}")

    elif cmd == "/new":
        # 开新会话 = 换一个新的 Session 对象 + 清空重复检测状态。
        # 旧文件保留在 sessions/ 里，以后可以 --resume 回去。
        agent.session = Session(session.dir)
        agent.ui.rows.clear()
        print(f"{CYAN}已开启新会话: {agent.session.path}{RESET}")

    elif cmd == "/model":
        if arg:
            agent.model.model = arg   # ModelClient 每次请求都读这个属性，改了就生效
            print(f"{CYAN}模型已切换为: {arg}{RESET}")
        else:
            print(f"{CYAN}当前模型: {agent.model.model}（用法: /model 新模型名）{RESET}")

    elif cmd == "/profile":
        if arg:
            # 切 profile = 重新读配置文件 + 换一个新的 ModelClient。
            # agent 的其他部件（工具、策略、会话）全部原样保留。
            fresh_cfg = load_config(Path(args.config))  # 重新读，配置文件改过也能生效
            new_profile = get_profile(fresh_cfg, arg)
            new_model = ModelClient.from_profile(new_profile, on_delta=agent.ui.delta)
            agent.model.http.close()
            agent.model = new_model
            args.profile = arg
            cfg.update(fresh_cfg)
            print(f"{CYAN}已切换 profile: {arg}（model={new_profile.model}）{RESET}")
        else:
            names = ", ".join(cfg.get("profiles", {}).keys())
            print(f"{CYAN}当前: {args.profile or cfg.get('default_profile')} | 可选: {names}{RESET}")

    elif cmd == "/stats":
        agent.ui.stats()

    elif cmd == "/stream":
        agent.model.stream = not agent.model.stream
        print(f"流式输出 {agent.model.stream}")

    elif cmd == "/reasoning":
        agent.ui.show_reasoning = not agent.ui.show_reasoning
        print(f"显示思考 {agent.ui.show_reasoning}（仅改变显示）")

    elif cmd == "/thinking":
        options = {"on": True, "off": False, "default": None}
        if arg in options:
            agent.model.enable_thinking = options[arg]
        print(f"enable_thinking = {agent.model.enable_thinking}  /thinking on|off|default")

    elif cmd == "/trust":
        agent.policy.trust_mode = not agent.policy.trust_mode
        state = "开启（普通命令免确认，危险命令仍会问）" if agent.policy.trust_mode else "关闭"
        print(f"{CYAN}信任模式: {state}{RESET}")

    elif cmd == "/v":
        agent.ui.verbose = not agent.ui.verbose
        state = "显示全文" if agent.ui.verbose else "只显示前 5 行"
        print(f"{CYAN}工具输出: {state}{RESET}")

    else:
        print(f"{YELLOW}未知命令 {cmd}，输入 /help 查看可用命令{RESET}")

    return True


# ---- 高级特性讲解：if __name__ == "__main__" ------------------------------
# Python 文件既能当脚本直接跑，也能被 import 当模块用。
# 直接跑时 __name__ 的值是 "__main__"，被 import 时是模块名 "main"。
# 这个判断保证：只有直接运行时才启动 REPL；
# 测试代码 import main 时不会莫名其妙弹出一个交互界面。
if __name__ == "__main__":
    main()
