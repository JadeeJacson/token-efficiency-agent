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
3. v1 不做流式（stream=False）。流式下 tool_calls 是分片下发的，
   合并逻辑容易写错，留作 roadmap 第一项。
"""

import json  # 标准库：JSON 序列化/反序列化
import time  # 标准库：重试之间的睡眠
from dataclasses import dataclass, field
from typing import Any, Optional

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
    ):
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
                "Authorization": f"Bearer {api_key}",  # 密钥放这里
                "Content-Type": "application/json",
            },
        )

    # 主方法：发一轮对话请求 ------------------------------------------
    def chat(self, messages: list[dict], tools: list[dict]) -> Reply:
        """
        参数:
            messages: 完整对话历史，OpenAI 格式的字典列表，比如
                [{"role": "user", "content": "你好"}]
            tools: 工具描述列表（JSON Schema），告诉模型有哪些工具可用
        返回:
            Reply 对象（见上方定义）

        这里实现了「指数退避重试」：网络抖动、429 限流、5xx 服务器错误
        都自动重试，等待时间 1s → 2s → 4s 翻倍。这是调用任何网络 API
        都应该有的基本韧性。
        """
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "stream": False,  # v1 不做流式（见文件头设计决策 3）
        }
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        url = f"{self.base_url}/chat/completions"

        # ---- 高级特性讲解：for...else 与重试循环 --------------------------
        # range(n) 生成 0..n-1。这个循环的套路是：
        # 成功就 return（return 会直接跳出整个函数，包括循环）；
        # 失败且还有剩余次数就 sleep 后继续循环；循环自然跑完说明全失败了。
        last_error: Optional[Exception] = None  # Optional[X] = 可能是 X 也可能是 None
        for attempt in range(self.max_retries):
            try:
                response = self.http.post(url, json=payload)
                # ---- HTTP 状态码处理 ------------------------------------
                # 200 = 成功；429 = 请求太频繁被限流；5xx = 服务器内部错误。
                # 429 和 5xx 值得重试；其他 4xx（如 401 密钥错、400 参数错）
                # 重试也没用，直接抛错让人看到真实原因。
                if response.status_code == 429 or response.status_code >= 500:
                    raise httpx.HTTPStatusError(
                        f"服务器返回 {response.status_code}",
                        request=response.request,
                        response=response,
                    )
                if response.status_code != 200:
                    # 不可重试的错误：把响应体带出来，里面通常有具体原因
                    raise RuntimeError(
                        f"API 返回 {response.status_code}: {response.text[:500]}"
                    )
                return self._parse(response.json())  # 成功，解析并返回

            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                # TransportError = 网络层错误（断网、超时、连接被重置）
                last_error = e
                if attempt < self.max_retries - 1:
                    wait = 2 ** attempt  # 指数退避：1, 2, 4, 8...
                    print(f"  [网络重试 {attempt + 1}/{self.max_retries}，{wait}s 后重试: {e}]")
                    time.sleep(wait)

        # 循环跑完还没 return = 全部重试失败
        raise RuntimeError(f"请求模型失败（已重试 {self.max_retries} 次）: {last_error}")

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
        message = data["choices"][0]["message"]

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
            except json.JSONDecodeError:
                arguments = {"_raw": fn.get("arguments", "")}
            tool_calls.append(ToolCall(id=tc["id"], name=fn["name"], arguments=arguments))

        return Reply(text=text, tool_calls=tool_calls, usage=data.get("usage", {}))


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
