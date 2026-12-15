# -*- coding: utf-8 -*-
"""
model.py —— 模型客户端（整个项目里「智能」的唯一来源）

职责：把消息列表发给大模型的 HTTP API，把回复解析成结构化数据。

设计决策（面试可讲）：
1. 不用 openai SDK，用 httpx 裸发 HTTP 请求。
   多写 ~80 行代码，换来的是：你亲眼看到 tool_calls 在网络层长什么样、
   错误码怎么处理、重试怎么做。面试聊到细节时有真东西可说。
2. 只实现 OpenAI 兼容协议（/chat/completions）。
   DeepSeek、通义、Kimi、Ollama、OpenRouter 全都兼容这个协议，
   所以一个实现就能换着花样用。以后接 Anthropic 原生协议时，
   给 ModelClient 加个兄弟类即可，上层代码零改动。
3. 流式增量只用于展示，整轮成功后才向主循环提交工具调用。
"""

import logging
import json  # 标准库：JSON 序列化/反序列化
import time  # 标准库：重试之间的睡眠
from dataclasses import dataclass, field

import httpx  # 第三方库（唯一依赖）：现代化的 HTTP 客户端，替代 requests


# ---- 数据结构：模型的一次回复 ------------------------------------------

@dataclass
class ToolCall:
    """模型请求调用一个工具。"""
    id: str        # 每次调用的唯一编号，回传结果时必须带上（模型靠它配对）
    name: str      # 工具名，比如 "bash"
    arguments: dict  # 参数，比如 {"command": "ls -la"}

    # arguments 在网络上传输时是 JSON 字符串，我们在解析层就转成 dict，
    # 让上层代码永远只面对 Python 字典，不用各自处理 JSON 解析失败。


@dataclass
class Reply:
    """ModelClient.chat() 的返回值：一条结构化回复。"""
    text: str                       # 模型说的话（可能为空字符串）
    tool_calls: list[ToolCall]      # 模型想调用的工具（可能为空列表）
    usage: dict = field(default_factory=dict)  # token 用量统计

    returned_model: str | None = None
    finish_reason: str | None = None

    # ---- 高级特性讲解：field(default_factory=...) ------------------------
    # 可变默认值陷阱！如果写成 usage: dict = {}，所有实例会【共享】同一个字典，
    # 一个实例改了其他实例也跟着变——这是 Python 经典坑。
    # default_factory=dict 的意思是「每次创建实例时调用 dict() 生成新字典」。
    # 规则：默认值是 list/dict/set 等可变对象时，必须用 default_factory。

    @property
    def wants_tool(self) -> bool:
        """便捷判断：这条回复是否包含工具调用。"""
        # ---- 高级特性讲解：@property -------------------------------------
        # 把方法伪装成属性：调用时写 reply.wants_tool 而不是 reply.wants_tool()。
        # 适合这种「由已有数据推导出的布尔值/计算值」，让调用方代码更自然。
        return len(self.tool_calls) > 0


# ---- 客户端本体 ---------------------------------------------------------

class ModelClient:
    """
    对 OpenAI 兼容 API 的极薄封装。

    用法：
        client = ModelClient(base_url, model, api_key)
        reply = client.chat(messages, tools)
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        api_key: str,
        timeout: float = 120.0,
        max_retries: int = 3,
        reasoning_effort: str = "",
        stream: bool = False,
        include_usage: bool = True,
        enable_thinking: bool | None = None,
        on_delta=None,
        max_tokens=None,
        thinking_budget=None,
    ):
        self.max_tokens = max_tokens
        self.thinking_budget = thinking_budget
        self.stream = stream
        self.include_usage = include_usage
        self.enable_thinking = enable_thinking
        self.on_delta = on_delta
        self.base_url = base_url
        self.model = model
        self.max_retries = max_retries
        self.reasoning_effort = reasoning_effort.strip()

        # ---- 高级特性讲解：httpx.Client（连接复用）------------------------
        # 每次请求都新建 TCP/TLS 连接很慢（尤其手机网络）。
        # Client 对象内部维护连接池，同一个 client 的多次请求复用连接。
        # 所以这里创建一次、整个程序生命周期共用，而不是每次 chat 都新建。
        self.http = httpx.Client(
            timeout=timeout,  # 单次请求超时（秒）。大模型生成慢，要给足
            headers={
                # HTTP 头：告诉服务器「我是谁、发的是什么格式、要什么格式」
                **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
                "Content-Type": "application/json",
            },
        )

    @classmethod
    def from_profile(cls, profile, *, stream=None, thinking=None, **overrides):
        options = dict(base_url=profile.base_url, model=profile.model,
                       api_key=profile.api_key, reasoning_effort=profile.reasoning_effort,
                       include_usage=profile.include_usage,
                       stream=profile.stream if stream is None else stream,
                       enable_thinking=profile.enable_thinking if thinking is None else thinking)
        return cls(**{**options, **overrides})

    def chat(self, messages: list[dict], tools: list[dict]) -> Reply:
        """流式与非流式共用请求、重试和最终解析。on_delta 只负责显示。"""
        payload = {"model": self.model, "messages": messages, "stream": self.stream}
        if self.max_tokens is not None:
            payload["max_tokens"] = self.max_tokens
        if tools:
            payload["tools"] = tools
        if self.stream and self.include_usage:
            payload["stream_options"] = {"include_usage": True}
        if self.enable_thinking is not None:
            payload["enable_thinking"] = self.enable_thinking
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        if self.thinking_budget is not None:
            payload["thinking_budget"] = self.thinking_budget

        self.attempts = 0
        self.first_delta_ms = None
        start = time.perf_counter()

        def emit(kind, text):
            if text and self.first_delta_ms is None:
                self.first_delta_ms = round((time.perf_counter() - start) * 1000)
            if self.on_delta and text and kind != "tool":
                try:
                    self.on_delta(kind, text)
                except Exception as exc:
                    logging.getLogger(__name__).warning("流式展示失败 (%s)", type(exc).__name__)

        for attempt in range(self.max_retries):
            self.attempts += 1
            try:
                url = self.base_url.rstrip("/") + "/chat/completions"
                with self.http.stream("POST", url, json=payload) as response:
                    if response.status_code == 429 or response.status_code >= 500:
                        response.raise_for_status()
                    if response.status_code != 200:
                        raise RuntimeError(f"HTTP {response.status_code}，请检查地域、模型、参数和授权")
                    if self.stream and "application/json" not in response.headers.get("content-type", ""):
                        data = self._collect(response.iter_lines(), emit)
                    else:
                        response.read()
                        data = response.json()
                        msg = data["choices"][0]["message"]
                        emit("reasoning", msg.get("reasoning_content"))
                        emit("content", msg.get("content"))
                    return self._parse(data)
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                # 产生了增量后重发会拼出两份回答，也会让用量难以解释。
                if self.first_delta_ms is not None:
                    raise RuntimeError("流已中断，未执行本轮工具") from exc
                if attempt + 1 == self.max_retries:
                    code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else type(exc).__name__
                    raise RuntimeError(f"模型请求失败 ({code})，尝试 {self.attempts} 次") from exc
                time.sleep(2 ** attempt)
            except (KeyError, ValueError, TypeError, IndexError, AttributeError) as exc:
                raise RuntimeError("模型响应格式异常，未执行本轮工具") from exc
        raise RuntimeError("max_retries 至少为 1")

    @staticmethod
    def _collect(lines, emit):
        """Chat Completions SSE，每个 data 行是一帧。工具碎片按 index 分桶。"""
        parts, calls, usage = [], {}, {}
        finish = None
        returned_model = None
        for line in lines:
            if not line.startswith("data:"):
                continue
            raw = line[5:].strip()
            if raw == "[DONE]":
                break
            if not raw:
                continue
            chunk = json.loads(raw)
            if chunk.get("error"):
                raise RuntimeError("服务端返回流式错误")
            returned_model = chunk.get("model") or returned_model
            # 用量常在最后一帧单独返回，此时 choices 为空。
            usage = chunk.get("usage") or usage
            if not chunk.get("choices"):
                continue
            choice = chunk["choices"][0]
            finish = choice.get("finish_reason") or finish
            delta = choice.get("delta") or {}
            emit("reasoning", delta.get("reasoning_content"))
            if delta.get("content"):
                parts.append(delta["content"])
                emit("content", parts[-1])
            for piece in delta.get("tool_calls") or []:
                emit("tool", True)
                slot = calls.setdefault(piece["index"], {
                    "id": "", "function": {"name": "", "arguments": ""}
                })
                if piece.get("id"):
                    slot["id"] += piece["id"]
                fn = piece.get("function") or {}
                for key in ("name", "arguments"):
                    slot["function"][key] += fn.get(key) or ""
        else:
            raise RuntimeError("流未收到 [DONE]，未执行本轮工具")

        if finish not in ("stop", "tool_calls", "length", "content_filter") or (finish == "tool_calls" and not calls):
            raise RuntimeError(f"流未正常结束 ({finish})，未执行本轮工具")
        msg = {"content": "".join(parts), "tool_calls": [calls[i] for i in sorted(calls)]}
        return {"choices": [{"message": msg, "finish_reason": finish}],
                "usage": usage, "model": returned_model}

    # 内部方法：把 API 的 JSON 响应解析成 Reply ------------------------
    def _parse(self, data: dict) -> Reply:
        """
        方法名开头的下划线 _ 是 Python 惯例：表示「内部使用，外部别调」。
        语言本身不强制，纯靠约定——但遵守约定能让代码意图清晰。

        OpenAI 兼容 API 的响应结构（重点看 message 里的字段）：
        {
          "choices": [{
            "message": {
              "role": "assistant",
              "content": "模型说的话，调用工具时可能是 null",
              "tool_calls": [{
                "id": "call_abc123",
                "type": "function",
                "function": {
                  "name": "bash",
                  "arguments": "{\"command\": \"ls\"}"   ← 注意：是 JSON 字符串！
                }
              }]
            }
          }],
          "usage": {"prompt_tokens": 100, "completion_tokens": 20, ...}
        }
        """
        choice = data["choices"][0]
        finish = choice.get("finish_reason")
        if finish in ("length", "content_filter"):
            # 这是有用量的失败尝试，必须计入评测分母，不能执行不完整的工具。
            return Reply("", [], data.get("usage") or {}, data.get("model"), finish)
        if finish not in (None, "stop", "tool_calls"):
            raise RuntimeError(f"响应被截断或过滤 ({finish})")
        message = choice["message"]

        # content 可能为 None（模型纯调工具不说话时），统一成空字符串，
        # 免得上层到处写 if text is None
        text = message.get("content") or ""

        tool_calls: list[ToolCall] = []
        for tc in message.get("tool_calls") or []:
            fn = tc["function"]
            # arguments 是 JSON 字符串，需要二次解析。
            # 模型偶尔会生成非法 JSON（比如少个引号），这里必须防崩：
            # 解析失败时把原始字符串塞进 _raw 字段，让上层决定怎么告诉模型。
            try:
                arguments = json.loads(fn.get("arguments") or "{}")
                if not isinstance(arguments, dict):
                    raise TypeError
            except (json.JSONDecodeError, TypeError):
                arguments = {"_raw": fn.get("arguments", "")}
            if not all(isinstance(v, str) and v for v in (tc["id"], fn["name"])):
                raise RuntimeError("非法的工具调用标识符")
            if any(t.id == tc["id"] for t in tool_calls):
                raise RuntimeError("工具调用缺少名称或 ID 异常")
            tool_calls.append(ToolCall(id=tc["id"], name=fn["name"], arguments=arguments))

        if not tool_calls and (not text or finish == "tool_calls"):
            raise RuntimeError("未收到有效回复")
        return Reply(text, tool_calls, data.get("usage") or {}, data.get("model"), finish)


# ---- 工具描述格式转换 ---------------------------------------------------

def tools_to_api_format(tools: list) -> list[dict]:
    """
    把我们的 Tool 对象列表转成 API 要求的 JSON Schema 格式。

    API 要求的格式是三层嵌套：
        {"type": "function", "function": {"name":..., "description":..., "parameters":...}}

    这层「适配」放在这里统一做，而不是让每个 Tool 自己维护三份重复数据。
    """
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.params,
            },
        }
        for t in tools
    ]
    # ---- 高级特性讲解：列表推导式（list comprehension）-------------------
    # 上面等价于：
    #     result = []
    #     for t in tools:
    #         result.append({"type": "function", "function": {...}})
    #     return result
    # 推导式是 Python 的标志性语法：一行的「for 循环生成列表」。
    # 读法：[对每个元素做的事 for 元素 in 可迭代对象]。
