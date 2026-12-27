"""适配 OpenAI 兼容的 Chat Completions 接口。完整响应通过协议校验后才能交给工具循环。"""

import logging
import json
import time
from dataclasses import dataclass, field

import httpx


@dataclass
class ToolCall:
    """模型请求调用一个工具。"""

    id: str
    name: str
    arguments: dict


@dataclass
class Reply:
    """ModelClient.chat() 的返回值：一条结构化回复。"""

    text: str
    tool_calls: list[ToolCall]
    usage: dict = field(default_factory=dict)

    returned_model: str | None = None
    finish_reason: str | None = None

    @property
    def wants_tool(self) -> bool:
        """便捷判断：这条回复是否包含工具调用。"""
        return len(self.tool_calls) > 0


class ModelClient:
    """复用 HTTP 连接，统一处理流式和普通 JSON 响应。"""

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

        self.http = httpx.Client(
            timeout=timeout,
            headers={
                **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
                "Content-Type": "application/json",
            },
        )

    @classmethod
    def from_profile(cls, profile, *, stream=None, thinking=None, **overrides):
        options = dict(
            base_url=profile.base_url,
            model=profile.model,
            api_key=profile.api_key,
            reasoning_effort=profile.reasoning_effort,
            include_usage=profile.include_usage,
            stream=profile.stream if stream is None else stream,
            enable_thinking=profile.enable_thinking if thinking is None else thinking,
        )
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
                    code = (
                        exc.response.status_code
                        if isinstance(exc, httpx.HTTPStatusError)
                        else type(exc).__name__
                    )
                    raise RuntimeError(f"模型请求失败 ({code})，尝试 {self.attempts} 次") from exc
                time.sleep(2**attempt)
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
                slot = calls.setdefault(piece["index"], {"id": "", "function": {"name": "", "arguments": ""}})
                if piece.get("id"):
                    slot["id"] += piece["id"]
                fn = piece.get("function") or {}
                for key in ("name", "arguments"):
                    slot["function"][key] += fn.get(key) or ""
        else:
            raise RuntimeError("流未收到 [DONE]，未执行本轮工具")

        if finish not in ("stop", "tool_calls", "length", "content_filter") or (
            finish == "tool_calls" and not calls
        ):
            raise RuntimeError(f"流未正常结束 ({finish})，未执行本轮工具")
        msg = {"content": "".join(parts), "tool_calls": [calls[call_index] for call_index in sorted(calls)]}
        return {
            "choices": [{"message": msg, "finish_reason": finish}],
            "usage": usage,
            "model": returned_model,
        }

    def _parse(self, data: dict) -> Reply:
        """校验结束原因和调用 ID。参数解析失败时保留原字符串，供上层报告并阻止执行。"""
        choice = data["choices"][0]
        finish = choice.get("finish_reason")
        if finish in ("length", "content_filter"):
            # 这是有用量的失败尝试，必须计入评测分母，不能执行不完整的工具。
            return Reply("", [], data.get("usage") or {}, data.get("model"), finish)
        if finish not in (None, "stop", "tool_calls"):
            raise RuntimeError(f"响应被截断或过滤 ({finish})")
        message = choice["message"]

        text = message.get("content") or ""

        tool_calls: list[ToolCall] = []
        for tc in message.get("tool_calls") or []:
            fn = tc["function"]
            # 协议将工具参数编码为 JSON 字符串。解析失败时交回原文，避免部分参数被执行。
            try:
                arguments = json.loads(fn.get("arguments") or "{}")
                if not isinstance(arguments, dict):
                    raise TypeError
            except (json.JSONDecodeError, TypeError):
                arguments = {"_raw": fn.get("arguments", "")}
            if not all(isinstance(value, str) and value for value in (tc["id"], fn["name"])):
                raise RuntimeError("非法的工具调用标识符")
            if any(call.id == tc["id"] for call in tool_calls):
                raise RuntimeError("工具调用缺少名称或 ID 异常")
            tool_calls.append(ToolCall(id=tc["id"], name=fn["name"], arguments=arguments))

        if not tool_calls and (not text or finish == "tool_calls"):
            raise RuntimeError("未收到有效回复")
        return Reply(text, tool_calls, data.get("usage") or {}, data.get("model"), finish)


def tools_to_api_format(tools: list) -> list[dict]:
    """把已注册工具的参数声明转换为模型可见的函数签名。"""
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.params,
            },
        }
        for tool in tools
    ]
