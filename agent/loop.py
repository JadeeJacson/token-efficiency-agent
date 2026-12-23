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
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4

from .metrics import elapsed, prior_observations, request_sizes

from .model import ModelClient, Reply, ToolCall, tools_to_api_format
from .policy import Policy
from .session import Session
from .delivery import ResultStore, read_policy
from .tools import FetchTool, Tool, ToolContext, truncate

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


class ApprovalCancelled(KeyboardInterrupt):
    """审批中断时工具尚未启动，与运行中被中断区分。"""


class Agent:
    """把模型、工具、策略、会话组装成一个能干活的 agent。"""

    def __init__(
        self,
        model: ModelClient,
        session: Session,
        policy: Policy,
        ctx: ToolContext,
        ui=None,
        *,
        max_turns=MAX_TURNS,
        repeat_warning=True,
        system_prompt=SYSTEM_PROMPT,
        context_chars=MAX_CONTEXT_CHARS,
        keep_recent=6,
        read_delivery="legacy",
    ):
        for name, value, minimum in (("context_chars", context_chars, 1), ("keep_recent", keep_recent, 0)):
            if type(value) is not int or value < minimum:
                raise ValueError(f"{name} 需要不小于 {minimum} 的整数")
        self.context_chars = context_chars
        self.keep_recent = keep_recent
        self.max_turns = max_turns
        self.repeat_warning = repeat_warning
        self._repeat = False
        self.stop_reason = None
        self.model = model
        self.session = session
        self.policy = policy
        self.read_policy = read_policy(read_delivery, ctx.output_chars)
        self._read_store = None
        self.ctx = ctx
        self.tools: dict[str, Tool] = {}  # 由 register() 填充

        # ui 是「界面回调」对象：循环里发生值得展示的事（工具开始/结束、
        # 询问用户）时调用它的方法。CLI 传入一个终端渲染器，测试时传 None。
        # 这又是依赖注入：循环逻辑对「怎么显示」完全无知。
        # ---- 鸭子类型（duck typing）：Python 不要求 ui 继承某个接口，
        # 只要它有 tool_start/tool_result 这些方法就行。「走起来像鸭子就是鸭子」。
        self.ui = ui

        # 上下文裁剪用的基准：系统提示永远第一条、永不裁剪
        self._system_msg = {"role": "system", "content": system_prompt}
        if self.read_policy:
            self.register(FetchTool())

    def register(self, tool: Tool):
        """注册一个工具。"""
        self.tools[tool.name] = tool

    # ---- 主入口：处理用户的一句话 -----------------------------------------

    def _meta(self, **event):
        """先写原始日志，再把同一事件交给可选观察者。"""
        self.session.log_meta(**event)
        self._display("observe", event)

    def _display(self, name, *args):
        """仅用于可选展示。审批、确认、取消和日志写入不从这里走。"""
        try:
            callback = getattr(self.ui, name, None)
            if callback:
                callback(*deepcopy(args))
        except Exception as exc:
            self.session.log_meta(event="ui_error", callback=name, error=type(exc).__name__)

    def _limits(self):
        return dict(read_delivery=self.read_policy.mode if self.read_policy else "legacy",
                    context_chars=self.context_chars, keep_recent=self.keep_recent,
                    output_chars=self.ctx.output_chars, timeout=self.ctx.timeout)

    def _cancelled(self):
        return getattr(self.ui, "cancelled", False) is True

    def run(self, user_text: str) -> str:
        """一次用户输入对应一个 run。meta 只用于观测，不加入模型上下文。"""
        self.session.run_id = uuid4().hex
        if self.read_policy:
            self._read_store = ResultStore(self.session.run_id)
        self._last_signature = None
        self._repeat = False
        self.stop_reason = "error"
        start = perf_counter()
        try:
            self._meta(event="start", preset=getattr(self, "preset", type(self).__name__),
                       at=datetime.now(timezone.utc).isoformat(), trace_version=3, limits=self._limits(),
                       model=self.model.model, max_turns=self.max_turns,
                       max_tokens=getattr(self.model, "max_tokens", None),
                       stream=getattr(self.model, "stream", None),
                       thinking=getattr(self.model, "enable_thinking", None),
                       repeat_warning=self.repeat_warning, tools=list(self.tools))
            try:
                return self._run(user_text)
            except KeyboardInterrupt:
                self.stop_reason = "interrupted"
                raise
            finally:
                if not self.session.write_failed:
                    self._meta(event="end", reason=self.stop_reason, ms=elapsed(start))
        finally:
            self._read_store = None
            self.session.run_id = None

    def _visible_tools(self):
        return list(self.tools.values())

    def _retry_final(self, reply, turn):
        return False

    def _final_text(self, reply):
        return reply.text

    def _run(self, user_text):
        self.session.log_user(user_text)
        for turn in range(1, self.max_turns + 1):
            if self._cancelled():
                raise KeyboardInterrupt
            messages = self._build_messages()
            schema = tools_to_api_format(self._visible_tools())
            self._display("context_start", messages, schema, self.cut_count, self.context_chars)
            self._display("turn_start", turn)
            if self._cancelled():
                raise KeyboardInterrupt
            sizes = request_sizes(messages, schema)
            sizes["prior_observations"] = prior_observations(self.session.messages, messages)
            start = perf_counter()
            try:
                reply = self.model.chat(messages, schema)
            except (Exception, KeyboardInterrupt) as exc:
                self._meta(event="model_error", turn=turn, request=sizes, ms=elapsed(start),
                                      attempts=getattr(self.model, "attempts", 1),
                                      error=type(exc).__name__)
                raise
            duration = elapsed(start)
            self._meta(event="model", model=self.model.model, turn=turn, request=sizes,
                                  returned_model=reply.returned_model, finish=reply.finish_reason,
                                  usage=reply.usage, ms=duration, context_cut=self.cut_count,
                                  first_delta_ms=getattr(self.model, "first_delta_ms", None),
                                  attempts=getattr(self.model, "attempts", 1),
                                  warning=self._repeat and self.repeat_warning)
            self._display("turn_end", reply.usage, duration)

            if self._cancelled():
                raise KeyboardInterrupt
            if reply.finish_reason in ("length", "content_filter"):
                self.stop_reason = reply.finish_reason
                notice = f"[模型提前结束 ({self.stop_reason})，本轮工具未执行]"
                self.session.log_assistant(notice)
                return notice
            if not reply.wants_tool:
                if turn < self.max_turns and self._retry_final(reply, turn):
                    continue
                final = self._final_text(reply)
                self.session.log_assistant(final)
                self.stop_reason = "final"
                return final

            # 只比较同一用户任务内相邻两轮的工具名和参数。调用 ID 每次都可能变化。
            sig = self._signature(reply.tool_calls)
            self._repeat = sig == self._last_signature
            self._last_signature = sig
            self.session.log_assistant(reply.text, self._raw_tool_calls(reply))
            try:
                self._run_tools(reply.tool_calls, turn)
            except (Exception, KeyboardInterrupt):
                # 审批或记录失败后，即使同一进程继续使用会话也不能留下悬空调用。
                self.session.repair_pairs()
                raise

        self.stop_reason = "max_turns"
        giveup = f"[已达到最大轮数 {self.max_turns}，循环强制停止。]"
        self.session.log_assistant(giveup)
        return giveup


    def _run_tools(self, calls, turn):
        cancelled = False
        for tc in calls:
            start = perf_counter()
            cancelled = cancelled or self._cancelled()
            if cancelled:
                result = "[用户按取消，未执行此工具。]"
            else:
                try:
                    result = self._execute(tc, turn)
                except ApprovalCancelled:
                    cancelled = True
                    result = "[用户按取消，未执行此工具。]"
                except KeyboardInterrupt:
                    cancelled = True
                    result = "[用户按 Ctrl+C 取消了本次工具执行，结果未知。]"
            self.session.log_tool(tc.id, result)
            # 旧字段保留，结构化计量单独写 result_policy，供新旧口径核对。
            if result.startswith(("[用户拒绝", "[策略拒绝")):
                status = "denied"
            elif result.startswith("[用户按"):
                status = "interrupted"
            elif result.startswith("Error:") or (tc.name == "bash" and not result.endswith("[exit code: 0]")):
                status = "error"
            else:
                status = "ok"
            self._meta(event="tool", turn=turn, call_id=tc.id, name=tc.name, status=status,
                       chars=len(result), truncated="...[中间省略 " in result,
                       repeated=self._repeat, ms=elapsed(start))
            self._display("tool_result", tc.name, result)
        if cancelled or self._cancelled():
            raise KeyboardInterrupt

    # ---- 内部：执行单个工具调用（含安全闸门）-------------------------------

    def _execute(self, tc: ToolCall, turn: int) -> str:
        """
        对一个 ToolCall 做完整的处理链：
            查工具 → 过策略闸门（可能询问用户）→ 执行 → 处理异常 → 返回观察值
        工具错误返回字符串。审批与持久化异常向上传播，取消交给整批调用处理。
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
        self._meta(event="policy", turn=turn, call_id=tc.id,
                              policy=type(self.policy).__name__, decision=verdict)
        if verdict == "deny":
            return "[策略拒绝了此操作，请遵守任务范围。]"
        if self._cancelled():
            return "[用户按取消，未执行此工具。]"
        if verdict == "ask":
            try:
                question = self._format_confirm(tc)
                preview = getattr(self.ui, "preview_write", None)
                if tc.name == "write" and preview:
                    preview(self.ctx.cwd, tc.arguments)
                if self.ui:
                    self.ui.ask_start(tc.name, question)
                approved = self.ctx.confirm(question)
            except KeyboardInterrupt as exc:
                raise ApprovalCancelled from exc
            self._meta(event="confirmation", turn=turn, call_id=tc.id,
                                  approved=approved)
            if self._cancelled():
                return "[用户按取消，未执行此工具。]"
            if not approved:
                # 拒绝【不中断循环】：作为观察值还给模型，它会换方案或停下解释
                return "[用户拒绝了此操作。请换一种方式，或停下来向用户解释为什么需要它。]"
            # 用户同意 → 继续往下执行

        # ---- 情况 D：执行 -------------------------------------------------
        self._display("tool_start", tc.name, self._tool_label(tc))
        if self._cancelled():
            return "[用户按取消，未执行此工具。]"
        ctx = replace(self.ctx)
        if self.read_policy and tc.name in ("read", "fetch"):
            ctx.read_policy, ctx.result_store = self.read_policy, self._read_store
        try:
            result = tool.run(tc.arguments, ctx)
        except Exception as e:
            # ---- 兜底异常捕获：为什么这里敢用宽泛的 except Exception ------
            # 循环层是「最后防线」：工具内部的 bug 不应该炸掉整个会话。
            # 把异常转成观察值，模型能看到并绕开；同时打印堆栈供开发者排查。
            import traceback
            traceback.print_exc()
            result = f"Error: 工具内部异常: {type(e).__name__}: {e}"

        else:
            if ctx.recovery is not None:
                self._meta(event="recovery", turn=turn, call_id=tc.id, **ctx.recovery)
            if ctx.delivery is not None:
                self._meta(event="result_policy", turn=turn, call_id=tc.id, name=tc.name,
                           **ctx.delivery)
        return result

    # ---- 内部：重复检测 ---------------------------------------------------
    def _signature(self, calls: list[ToolCall]) -> str:
        """把一组工具调用压缩成一个可比较的字符串签名。"""
        # sort_keys=True 保证 {"a":1,"b":2} 和 {"b":2,"a":1} 序列化结果一致
        return json.dumps(
            [(c.name, c.arguments) for c in calls],
            ensure_ascii=False, sort_keys=True,
        )

    # ---- 内部：构造发给模型的消息列表（含上下文裁剪）----------------------

    def _extra_context(self):
        return []

    def _build_messages(self) -> list[dict]:
        msgs = [self._system_msg, *self._extra_context(), *self.session.messages]

        self.cut_count = 0
        if self._repeat and self.repeat_warning:
            msgs.append({
                "role": "system",
                "content": "[系统提示] 你正在重复完全相同的工具调用。请检查结果，换一种方法或完成任务。",
            })

        # ---- 上下文裁剪：总量超预算时，从最老的消息开始「挖空」工具输出 ----
        # 策略：保留 system（第 0 条）和最近 keep_recent 条消息（默认 6），
        # 从旧到新把 role=tool 的消息内容替换成占位符，直到低于预算。
        # 为什么保留最近 6 条：当前任务的推理链就在最近几轮里，裁掉会失忆。
        total = sum(len(json.dumps(m, ensure_ascii=False)) for m in msgs)
        if total > self.context_chars:
            cuttable_end = len(msgs) - self.keep_recent
            for i in range(1, max(1, cuttable_end)):
                if total <= self.context_chars:
                    break
                m = msgs[i]
                if m.get("role") == "tool" and len(m.get("content", "")) > 100:
                    saved = len(m["content"])
                    # 注意：dict(m) 先复制再改——直接改会污染 session.messages，
                    # 导致持久化文件里存的和当时发给模型的对不上
                    msgs[i] = {**m, "content": "[较早的工具输出已省略以节省上下文]"}
                    self.cut_count += 1
                    total -= saved - len(msgs[i]["content"])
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
    def _tool_label(tc: ToolCall) -> str:
        """工具调用的一行摘要（终端里灰色显示用）。"""
        if tc.name == "bash":
            return str(tc.arguments.get("command", ""))[:80]
        if tc.name in ("read", "write", "edit"):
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
