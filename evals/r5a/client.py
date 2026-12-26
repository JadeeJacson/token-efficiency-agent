"""Chat via the existing ledger. Responses only on explicit native runs."""

from dataclasses import asdict
import json
import secrets
import time

import httpx

from agent.metrics import cost, tokens
from agent.model import Reply, ToolCall
from evals.pilot.cases import dump
from evals.pilot.client import append
from evals.provenance import fingerprint
from evals.scale.budget import ScaleClient
from .catalog import DOMAINS


class Client(ScaleClient):
    counter = True  # Enable R3's stable, independent nonce for live conversations.

    def call(self, role, messages, schema):
        if self.profiles:
            return super().call(role, messages, schema)
        reply = self.fixture()
        self.calls.append(
            dict(
                usage={},
                cost=None,
                tools=schema,
                messages=messages,
                ms=0,
                schema_sha=fingerprint(schema),
                response=asdict(reply),
            )
        )
        return reply

    def fixture(self):
        """White-box contract test. Scripted target names and gold; never a model score."""
        agent, task = self.pilot, self.task
        index = agent.step
        events = [event for event in agent.events if event["step"] == index]

        def call(key, **args):
            return Reply("", [ToolCall(f"c{self.main}", key, args)])

        if index < 0:
            return Reply(f"ACK{abs(index)}", [])
        if "file" in task and not index:
            file_info = task["file"]
            if not events:
                mode = (
                    {}
                    if agent.router == "rule"
                    else dict(
                        mode="auto"
                        if agent.router == "hybrid"
                        else ("preview" if file_info["path"].endswith(".py") else "indexed")
                    )
                )
                return call("read", path=file_info["path"], **mode)
            if events[-1]["key"] == "write":
                return Reply("完成", [])
            evidence = "\n".join(event.get("data", "") for event in events)
            for value in file_info["gold"].values():
                if value not in evidence:
                    return call("search_result", ref="snap-1", query=value)
            return call("write", path="report.json", content=dump(file_info["gold"]))
        step = task["steps"][index - int("file" in task)]
        name = step["name"]
        if not name:
            if task["kind"] == "absent" and "discover" in agent.tools and not events:
                return call("discover", query=step["query"])
            return Reply(step["answer"], [])
        if any(event.get("name") == name for event in events):
            return Reply(step["answer"], [])
        if name not in agent.loaded:
            return call("discover", query=name)
        if name not in agent.tools:
            return call("invoke", tool_name=name, id=step["record"])
        return call(name, id=step["record"])


def native_tools(schema, deferred):
    groups = {}
    for entry in schema:
        fn = entry["function"]
        domain = fn["name"].split("_")[0]
        group = groups.setdefault(
            domain,
            dict(
                type="namespace", name=domain, description=DOMAINS[domain].split()[0] + "信息查询", tools=[]
            ),
        )
        item = dict(type="function", **fn)
        if deferred:
            item["defer_loading"] = True
        group["tools"].append(item)
    return list(groups.values()) + ([{"type": "tool_search"}] if deferred else [])


class Responses(Client):
    """Stateless replay. The provider must support hosted namespace tool search."""

    def call(self, role, messages, schema):
        if not self.profiles:
            return super().call(role, messages, schema)
        profile = self.profile(role)
        if not hasattr(self, "items"):
            self.items = [
                dict(messages[0], content="会话 " + secrets.token_hex(12) + "\n" + messages[0]["content"])
            ]
            self.cursor = 1
            self.enabled = set()
        for message in messages[self.cursor :]:
            if message["role"] == "user":
                self.items.append(message)
            elif message["role"] == "tool":
                self.items.append(
                    dict(
                        type="function_call_output",
                        call_id=message["tool_call_id"],
                        output=message["content"],
                    )
                )
        self.cursor = len(messages)
        deferred = self.arm == "deferred"
        tools = native_tools(schema, deferred)
        body = dict(
            model=profile.model,
            input=list(self.items),
            store=False,
            tools=tools,
            max_output_tokens=self.max_tokens,
            include=["reasoning.encrypted_content"],
        )
        if profile.reasoning_effort:
            body["reasoning"] = dict(effort=profile.reasoning_effort)
        if len(dump(body).encode()) + 4096 + self.max_tokens + self.quota.args.headroom > self.quota.window:
            raise RuntimeError("window_preflight")
        rec = dict(
            job=self.job,
            role=role,
            turn=self.main,
            schema_sha=fingerprint(tools),
            tools=tools,
            messages=body["input"],
            usage={},
            returned=None,
            cost=None,
            at=time.time(),
            attempt=self.quota.reserve(self.job, role),
        )
        start = time.monotonic()
        try:
            response = httpx.post(
                profile.base_url.rstrip("/") + "/responses",
                json=body,
                timeout=90,
                headers={"Authorization": "Bearer " + profile.api_key},
            )
            response.raise_for_status()
            data = response.json()
            usage = data["usage"]
            rec.update(
                usage=dict(
                    prompt_tokens=usage["input_tokens"],
                    completion_tokens=usage["output_tokens"],
                    total_tokens=usage["total_tokens"],
                    prompt_tokens_details=usage.get("input_tokens_details"),
                    completion_tokens_details=usage.get("output_tokens_details"),
                ),
                returned=data["model"],
                response=data["output"],
                finished=data["status"],
            )
            rec["cost"] = cost(tokens(rec["usage"]), profile.prices)
            self.items.extend(data["output"])
            calls, text = [], []
            for obj in data["output"]:
                if obj["type"] == "tool_search_output":
                    for group in obj["tools"]:
                        self.enabled.update(tool["name"] for tool in group.get("tools", [group]))
                if obj["type"] == "function_call":
                    name = obj["name"]
                    if obj.get("namespace") != name.split("_")[0] or (deferred and name not in self.enabled):
                        name = "unavailable"
                    calls.append(ToolCall(obj["call_id"], name, json.loads(obj["arguments"])))
                if obj["type"] == "message":
                    text.extend(block["text"] for block in obj["content"] if block["type"] == "output_text")
            return Reply(
                "".join(text),
                calls,
                rec["usage"],
                data["model"],
                "stop" if data["status"] == "completed" else "length",
            )
        except Exception as exc:
            rec["error"] = type(exc).__name__
            raise
        finally:
            rec["ms"] = round(1000 * (time.monotonic() - start))
            self.calls.append(rec)
            append(self.root / "requests.jsonl", rec)
            self.quota.settle(rec, profile)
            if self.quota.stop:
                raise RuntimeError(self.quota.stop)
