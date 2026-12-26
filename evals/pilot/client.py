"""路由、请求账本和脚本替身。付费入口集中在 Client.call。"""

import json
import re
import threading
import time
from dataclasses import asdict, replace

from agent.metrics import cost, tokens
from agent.model import ModelClient, Reply, ToolCall
from evals.provenance import fingerprint
from .cases import dump
from .strategies import decode, protocol


def append(path, obj):
    with path.open("a", encoding="utf-8") as stream:
        stream.write(dump(obj) + "\n")


class Quota:
    """每一次可能发出的请求都预先占位，掉线也不释放。断点续跑仍使用累计计数。"""

    def __init__(self, root, limit):
        self.path = root / "attempts.jsonl"
        self.limit = limit
        self.lock = threading.Lock()
        self.used = len(self.path.read_bytes().splitlines()) if self.path.exists() else 0

    def reserve(self, job, role):
        with self.lock:
            if self.used >= self.limit:
                raise RuntimeError("API 请求额度已用尽")
            self.used += 1
            append(self.path, dict(n=self.used, job=job, role=role, at=time.time()))
            return self.used


def scripted(messages, schema, turn_number, role, arm, point):
    """仅检查链路。只看发送内容，不看文件答案；不把脚本得分作为模型评测结果。"""
    if role != "main":
        return Reply(messages[-1]["content"][:350], [])
    if point == "M03.04" and arm != "native":
        if turn_number == 1:
            cmd = '{"name":"read","args":{"path":"input.txt"}}'
            return Reply(
                {"json": cmd, "xml": "<call>" + cmd + "</call>", "code": 'read(path="input.txt")'}[arm], []
            )
        return Reply("DONE", [])
    tools = {tool["function"]["name"] for tool in schema}

    def call(name, **args):
        return Reply("", [ToolCall(f"c{turn_number}", name, args)])

    text = "\n".join(str(message["content"] or "") for message in messages if message["role"] != "assistant")
    names = re.findall(
        r"\b(?:input|events|service|order\d+|travel\d+|east|west|ledger|beta|alpha|revision|north|south)\.(?:txt|ini|log|csv|json)",
        text,
    )
    if turn_number == 1:
        if "read_many" in tools:
            return call("read_many", paths=list(dict.fromkeys(names))[:10])
        if "discover" in tools:
            return call("discover", query="03")
        if "region_03" in tools:
            return call("region_03")
        for key, args in [
            ("ask", dict(question="环境？")),
            ("recall", dict(query="site")),
            ("find_info", dict(query="reserve_stock" if point == "M07.04" else "HZ")),
            ("note", dict(content="核对站点")),
            ("plan", dict(content="核对站点")),
            ("history_read", dict(ref="obs0")),
            ("fetch", dict(path="previous") if point == "M11.03" else None),
            ("calculate", dict(path="ledger.csv", state="ok")),
        ]:
            if key in tools and args:
                return call(key, **args)
        if names and ("read" in tools or "fs_read" in tools):
            return call("read" if "read" in tools else "fs_read", path=names[0])
    if turn_number == 2:
        if "detail" in tools and names:
            return call("detail", path=names[0], row=0)
        if "search_result" in tools:
            return call("search_result", path="result-1.txt", query="stock")
        if "fetch" in tools and point == "M05.02":
            return call("fetch", path="result-1.txt", offset=1000)
        if point == "M02.02" or point == "M02.03" or point == "M03.05":
            return call("read", path="input.txt")
        if "check" in tools:
            return call("check")
        if "region_03" in tools:
            return call("region_03")
        if "patch" in tools:
            return call("patch", path="service.ini", delta="@@ -2 +2 @@\n-port=8000\n+port=8000")
        if "line_edit" in tools:
            return call(
                "line_edit", path="service.ini", line=2, original="port=8000", replacement="port=8000"
            )
        if "edit" in tools:
            return call("edit", path="service.ini", old="[dev]", new="[dev]")
    if (
        (turn_number == 2 or turn_number == 3 and point == "M02.01")
        and "report.json" in text
        and "write" in tools
    ):
        if turn_number == 2 and point == "M02.01":
            return Reply("DONE", [])
        return call("write", path="report.json", content='{"code":"fixture"}')
    return Reply("DONE", [])


def needs_strong(point, arm):
    return (point == "M01.02" and arm == "strong") or point == "M01.03"


class Client:
    def __init__(self, job, profiles, quota, root, maximum):
        self.job = job["key"]
        self.point, self.arm = job["point"], job["arm"]
        self.profiles = profiles
        self.quota, self.root, self.max_tokens = quota, root, maximum
        self.main = 0
        self.time_ms = 30000
        self.calls = []
        self.lock = threading.Lock()
        self.model = self.profile("main").model if profiles else "offline-script"
        self.stream = False
        self.attempts = 1

    def profile(self, role):
        if needs_strong(self.point, self.arm) and role == "main":
            return self.profiles["strong"]
        current_profile = self.profiles["base"]
        if self.point == "M01.01":
            return replace(current_profile, reasoning_effort="" if self.arm == "default" else self.arm)
        return current_profile

    def call(self, role, messages, schema):
        started = time.monotonic()
        rec = dict(
            job=self.job,
            role=role,
            turn=self.main,
            messages=messages,
            tools=schema,
            at=time.time(),
            schema_sha=fingerprint(schema),
            system_sha=fingerprint(messages[0]),
            cost=None,
            usage={},
            returned=None,
        )
        try:
            if not self.profiles:
                answer = scripted(messages, schema, self.main, role, self.arm, self.point)
            else:
                current_profile = self.profile(role)
                rec.update(
                    model=current_profile.model,
                    effort=current_profile.reasoning_effort,
                    thinking=current_profile.enable_thinking,
                )
                rec["attempt"] = self.quota.reserve(self.job, role)
                client = ModelClient.from_profile(
                    current_profile, max_retries=1, max_tokens=self.max_tokens, timeout=90, stream=False
                )
                try:
                    answer = client.chat(messages, schema)
                finally:
                    client.http.close()
                tok = tokens(answer.usage)
                if (
                    self.arm != "explicit"
                    and not tok["cache_write"]
                    and answer.returned_model
                    and (
                        answer.returned_model == current_profile.model
                        or answer.returned_model.startswith(current_profile.model + "-")
                    )
                ):
                    rec["cost"] = cost(tok, current_profile.prices)
            rec.update(
                returned=answer.returned_model,
                usage=answer.usage,
                response=asdict(answer),
                finished=answer.finish_reason,
            )
            return answer
        except Exception as exc:
            rec["error"] = type(exc).__name__
            if isinstance(exc, (ValueError, IndexError, KeyError, TypeError, AttributeError)):
                raise RuntimeError("服务响应或 usage 格式异常") from exc
            raise
        finally:
            rec["ms"] = round(1000 * (time.monotonic() - started))
            with self.lock:
                self.calls.append(rec)
                append(self.root / "requests.jsonl", rec)

    def aux(self, role, prompt, data):
        reply = self.call(role, [dict(role="system", content=prompt), dict(role="user", content=data)], [])
        if reply.wants_tool or reply.finish_reason in ("length", "content_filter"):
            raise RuntimeError("辅助调用未完成")
        return reply.text

    def chat(self, messages, tools):
        self.main += 1
        if self.arm == "explicit":
            marked = dict(
                messages[0],
                content=[dict(type="text", text=messages[0]["content"], cache_control={"type": "ephemeral"})],
            )
            messages = [marked, *messages[1:]]
        if self.point == "M03.04" and self.arm != "native":
            raw = self.call("main", protocol(messages, tools, self.arm), [])
            if raw.finish_reason in ("length", "content_filter"):
                return raw
            try:
                actions = decode(raw.text, self.arm, self.main)
            except (ValueError, TypeError, SyntaxError, RecursionError) as error:
                raise RuntimeError("动作协议解析失败") from error
            return replace(raw, text="" if actions else raw.text, tool_calls=actions)
        return self.call("main", messages, tools)
