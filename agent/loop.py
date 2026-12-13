# -*- coding: utf-8 -*-
"""
loop.py —— Agent 主循环：整个项目的心脏

核心逻辑就 8 行伪代码：
    while 没完成:
        reply = 模型.聊(历史消息, 工具列表)
        if reply 里没有工具调用:
            完成，返回 reply.text
        for 每个工具调用:
            过安全闸门 → 执行 → 结果追加进历史
        （回到 while 开头，模型看到结果后决定下一步）

在这个骨架上，本文件还实现了三个「保险丝」（都是第 2 轮讨论定下的）：
  1. 最大轮数（防无限循环烧钱）
  2. 重复检测（模型连续两次一模一样的调用 → 注入系统消息点醒它）
  3. 上下文裁剪（历史太长时丢弃最老的工具输出，保系统提示和最近消息）

以及一条贯穿全项目的哲学：【错误和拒绝都作为观察值返回给模型，不中断循环】。
"""

import json
from pathlib import Path

from .model import ModelClient, Reply, ToolCall, tools_to_api_format
from .policy import Policy
from .session import Session
from .tools import Tool, ToolContext, truncate

# 单次 run() 允许的最大「模型调用轮数」。
# 为什么必须有：模型可能陷入「失败→重试→又失败」的死循环，
# 每轮都是真金白银的 token。30 轮对正常任务绰绰有余。
MAX_TURNS = 30

# 发送给模型的消息历史的最大总字符数（粗略对应 ~3 万 token）。
# 超过就裁剪最老的工具输出。为什么裁工具输出而不是裁对话：
# 工具输出是历史里最大、且时效性最低的部分（早就被模型消化过了）。
MAX_CONTEXT_CHARS = 120_000

# 系统提示词：定义 agent 的「人格」和行为边界。
SYSTEM_PROMPT = """\
你是一个运行在用户电脑终端里的最小 AI agent。你通过工具完成任务：
- bash: 执行 shell 命令
- read: 读文件（带行号，支持分段）
- write: 整文件覆盖写入

工作原则：
1. 先想清楚再做。任务不明确时直接问用户，不要猜。
2. 工具报错后先分析原因再重试，不要原样重复同一个失败的调用。
3. 用户拒绝某个操作时，换思路或停下来解释，不要绕过拒绝。
4. 破坏性操作（删除、覆盖、发送）要格外谨慎，不确定就先问。
5. 完成任务后用一两句话总结你做了什么。回答使用用户的语言。"""


class Agent:
    """把模型、工具、策略、会话组装成一个能干活的 agent。"""

    def __init__(
        self,
        model: ModelClient,
        session: Session,
        policy: Policy,
        ctx: ToolContext,
        ui=None,
    ):
        self.model = model
        self.session = session
        self.policy = policy
        self.ctx = ctx
        self.tools: dict[str, Tool] = {}  # 由 register() 填充

        # ui 是「界面回调」对象：循环里发生值得展示的事（工具开始/结束、
        # 询问用户）时调用它的方法。CLI 传入一个终端渲染器，测试时传 None。
        # 这又是依赖注入：循环逻辑对「怎么显示」完全无知。
        # ---- 鸭子类型（duck typing）：Python 不要求 ui 继承某个接口，
        # 只要它有 tool_start/tool_result 这些方法就行。「走起来像鸭子就是鸭子」。
        self.ui = ui

        # 上下文裁剪用的基准：系统提示永远第一条、永不裁剪
        self._system_msg = {"role": "system", "content": SYSTEM_PROMPT}

    def register(self, tool: Tool):
        """注册一个工具。"""
        self.tools[tool.name] = tool

    # ---- 主入口：处理用户的一句话 -----------------------------------------

    def run(self, user_text: str) -> str:
        """
        处理一条用户消息：跑完整的「模型思考→工具执行」循环，
        直到模型给出不带工具调用的最终回答，返回该回答文本。
        """
        self.session.log_user(user_text)

        for turn in range(1, MAX_TURNS + 1):
            # ---- 第 1 步：构造请求并发给模型 ------------------------------
            messages = self._build_messages()
            tools_schema = tools_to_api_format(list(self.tools.values()))
            reply = self.model.chat(messages, tools_schema)
            # 注意：chat() 内部已有网络重试；如果它最终还是抛异常，
            # 让异常传到 main.py 统一兜底（网络全断时循环继续也没意义）。

            self.session.log_meta(model=self.model.model, turn=turn,
                                  usage=reply.usage)

            # ---- 第 2 步：没有工具调用 = 模型给出了最终回答，结束 ----------
            if not reply.wants_tool:
                self.session.log_assistant(reply.text)
                return reply.text

            # ---- 第 3 步：有工具调用，先记录 assistant 消息 ----------------
            # 关键：必须把带 tool_calls 的 assistant 消息【原样】存入历史，
            # 且每条 tool_call 后面必须跟一条 role=tool 的回应——
            # 这是 OpenAI 协议的硬性要求，缺一就 400。
            self.session.log_assistant(reply.text, self._raw_tool_calls(reply))

            # ---- 第 4 步：逐个执行工具调用 --------------------------------
            for tc in reply.tool_calls:
                result = self._execute(tc, turn)
                self.session.log_tool(tc.id, result)

            # 回到 for 循环开头 → 模型看到工具结果，决定下一步

        # for 循环自然跑完 = 到达 MAX_TURNS 还没结束
        giveup = (
            f"[已达到最大轮数 {MAX_TURNS}，循环强制停止。"
            f"任务可能太复杂或陷入了重复，请换个方式描述或拆分任务。]"
        )
        self.session.log_assistant(giveup)
        return giveup

    # ---- 内部：执行单个工具调用（含安全闸门）-------------------------------

    def _execute(self, tc: ToolCall, turn: int) -> str:
        """
        对一个 ToolCall 做完整的处理链：
            查工具 → 过策略闸门（可能询问用户）→ 执行 → 处理异常 → 返回观察值
        本方法【永不抛异常】（KeyboardInterrupt 除外），永远返回字符串。
        """
        # ---- 情况 A：模型幻觉出一个不存在的工具名 -------------------------
        # 小模型常见故障。把可用工具列表告诉它，下一轮它就会用对。
        if tc.name not in self.tools:
            available = ", ".join(self.tools.keys())
            return f"Error: 不存在工具 '{tc.name}'。可用工具: {available}"

        tool = self.tools[tc.name]

        # ---- 情况 B：参数 JSON 解析失败（model.py 里留的 _raw 标记）--------
        if "_raw" in tc.arguments and len(tc.arguments) == 1:
            return (
                f"Error: 你生成的参数不是合法 JSON: {tc.arguments['_raw']!r}。"
                f"请重新生成，注意引号和逗号。"
            )
            # ---- !r 是 f-string 的 repr 格式：字符串会带引号、
            # 特殊字符按转义显示，方便定位「看不见的字符」问题。

        # ---- 情况 C：安全闸门 --------------------------------------------
        verdict = self.policy.check(tc.name, tc.arguments, self.ctx.cwd)
        if verdict == "ask":
            question = self._format_confirm(tc)
            if self.ui:
                self.ui.ask_start(tc.name, question)
            approved = self.ctx.confirm(question)
            if not approved:
                # 拒绝【不中断循环】：作为观察值还给模型，它会换方案或停下解释
                return "[用户拒绝了此操作。请换一种方式，或停下来向用户解释为什么需要它。]"
            # 用户同意 → 继续往下执行

        # ---- 情况 D：执行 -------------------------------------------------
        summary = self._summarize(tc)
        if self.ui:
            self.ui.tool_start(tc.name, summary)

        try:
            result = tool.run(tc.arguments, self.ctx)
        except KeyboardInterrupt:
            # 用户在工具执行中按 Ctrl+C：取消本次调用，但循环继续。
            # 语义上等价于「用户拒绝」——模型收到观察值后会调整。
            result = "[用户按 Ctrl+C 取消了本次工具执行，结果未知。]"
        except Exception as e:
            # ---- 兜底异常捕获：为什么这里敢用宽泛的 except Exception ------
            # 循环层是「最后防线」：工具内部的 bug 不应该炸掉整个会话。
            # 把异常转成观察值，模型能看到并绕开；同时打印堆栈供开发者排查。
            import traceback
            traceback.print_exc()
            result = f"Error: 工具内部异常: {type(e).__name__}: {e}"

        if self.ui:
            self.ui.tool_result(tc.name, result)
        return result

    # ---- 内部：重复检测 ---------------------------------------------------
    # 实现方式：把「上一次的工具调用签名」存在这里，_build_messages 时检查。
    # 为什么放在构造消息时而不是执行时：注入的「点醒消息」需要出现在
    # 发给模型的下一轮请求里，放在消息构造处最自然。
    _last_signature: str = ""

    def _signature(self, calls: list[ToolCall]) -> str:
        """把一组工具调用压缩成一个可比较的字符串签名。"""
        # sort_keys=True 保证 {"a":1,"b":2} 和 {"b":2,"a":1} 序列化结果一致
        return json.dumps(
            [(c.name, c.arguments) for c in calls],
            ensure_ascii=False, sort_keys=True,
        )

    # ---- 内部：构造发给模型的消息列表（含上下文裁剪）----------------------

    def _build_messages(self) -> list[dict]:
        msgs = [self._system_msg] + self.session.messages

        # ---- 重复检测：当前最后一条 assistant 的调用和上次完全一样？--------
        # 连续两轮一模一样的调用 = 模型卡住了（最常见：没读错误信息就重试）。
        # 注入一条 system 消息点醒它——比直接终止温和，给它一次自救机会。
        last_assistant = next(
            (m for m in reversed(msgs)
             if m.get("role") == "assistant" and m.get("tool_calls")),
            None,
        )
        # ---- 高级特性讲解：next(..., 默认值) + 生成器 ---------------------
        # next(生成器, None) = 取生成器的第一个元素，没有就返回 None。
        # reversed(msgs) 倒序遍历，找到最近一条带 tool_calls 的 assistant 消息。
        if last_assistant is not None:
            sig = json.dumps(last_assistant["tool_calls"],
                             ensure_ascii=False, sort_keys=True)
            if sig == self._last_signature:
                msgs = msgs + [{
                    "role": "system",
                    "content": (
                        "[系统提示] 你正在重复完全相同的工具调用。"
                        "如果上次失败了，请分析错误原因换一种方法；"
                        "如果任务已完成，请直接给出文字回答；"
                        "如果确实需要再执行一次，请说明理由。"
                    ),
                }]
            self._last_signature = sig

        # ---- 上下文裁剪：总量超预算时，从最老的消息开始「挖空」工具输出 ----
        # 策略：保留 system（第 0 条）和最近 6 条消息不动，
        # 从旧到新把 role=tool 的消息内容替换成占位符，直到低于预算。
        # 为什么保留最近 6 条：当前任务的推理链就在最近几轮里，裁掉会失忆。
        total = sum(len(json.dumps(m, ensure_ascii=False)) for m in msgs)
        if total > MAX_CONTEXT_CHARS:
            keep_recent = 6
            cuttable_end = len(msgs) - keep_recent
            for i in range(1, max(1, cuttable_end)):
                if total <= MAX_CONTEXT_CHARS:
                    break
                m = msgs[i]
                if m.get("role") == "tool" and len(m.get("content", "")) > 100:
                    saved = len(m["content"])
                    # 注意：dict(m) 先复制再改——直接改会污染 session.messages，
                    # 导致持久化文件里存的和当时发给模型的对不上
                    msgs[i] = {**m, "content": "[较早的工具输出已省略以节省上下文]"}
                    total -= saved
            # ---- 诚实的局限（注释即文档）：如果挖空所有旧工具输出还是超预算
            # （比如单轮对话就巨长），v1 就直接发出去让 API 报错。
            # 完整方案是「历史总结压缩」（需要第二次模型调用），属 roadmap。

        return msgs

    # ---- 杂项辅助 ----------------------------------------------------------

    @staticmethod
    def _raw_tool_calls(reply: Reply) -> list[dict]:
        """
        把解析过的 ToolCall 还原成 API 原始格式的字典（存历史用）。
        存原始格式的原因见 session.py：重建时要和当初发送的一字不差。
        """
        return [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                },
            }
            for tc in reply.tool_calls
        ]

    @staticmethod
    def _summarize(tc: ToolCall) -> str:
        """工具调用的一行摘要（终端里灰色显示用）。"""
        if tc.name == "bash":
            return str(tc.arguments.get("command", ""))[:80]
        if tc.name in ("read", "write"):
            return str(tc.arguments.get("path", ""))[:80]
        return json.dumps(tc.arguments, ensure_ascii=False)[:80]

    def _format_confirm(self, tc: ToolCall) -> str:
        """生成给用户看的确认文本。原则：展示完整参数，不截断——确认时看不清等于没确认。"""
        if tc.name == "bash":
            cmd = tc.arguments.get("command", "")
            danger = "（⚠ 命中危险命令模式）" if Policy.is_destructive_pattern(cmd) else ""
            return f"执行命令{danger}:\n  {cmd}"
        if tc.name == "write":
            path = tc.arguments.get("path", "")
            content = tc.arguments.get("content", "")
            preview = truncate(content, 600)
            return f"覆盖写入文件: {path}\n内容预览:\n{preview}"
        return f"调用工具 {tc.name}: {json.dumps(tc.arguments, ensure_ascii=False)}"
