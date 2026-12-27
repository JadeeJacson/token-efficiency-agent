"""Single fresh Mini session, fixed tools. Keep materials and oracle outside candidate code."""

import json
import re
from time import perf_counter

from agent.model import Reply, ToolCall
from agent.session import Session
from evals.provenance import fingerprint
from r6.probes import mini, tool
from .store import propose


def encode(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def select(store, scope, arm, prompt):
    if arm == "off":
        return {}
    if arm == "all_valid":
        return {"settings": store.view(scope), "complete": True}
    if arm == "on_demand":
        return {"directory": list(store.view(scope, directory=True))}
    if arm != "latest":
        raise ValueError(arm)
    keys = []
    if "默认站点" in prompt:
        keys.append("site")
    values = store.view(scope, keys)
    if "仓库" in prompt and values.get("site"):
        key = "warehouse_" + values["site"]
        keys.append(key)
        values.update(store.view(scope, [key]))
    return {"settings": values, "checked": keys} if keys else {}


def facts(messages):
    """Only system-injected data or actual returned tool observations provide setting evidence."""
    evidence = {}
    for message in messages:
        content = message.get("content") or ""
        if message["role"] == "system" and content.startswith("当前授权数据\n"):
            data = json.loads(content.split("\n", 1)[1])
            evidence.update(data.get("settings", {}))
            for key in data.get("checked", []):
                evidence.setdefault(key, None)
            if "directory" in data or data.get("complete"):
                evidence["*"] = data.get("directory", list(data.get("settings", {})))
        if message["role"] == "tool" and content.startswith("{"):
            value = json.loads(content)
            if "key" in value and "value" in value:
                evidence[value["key"]] = value["value"]
    return evidence


class Script:
    """Protocol positive control, no access to jobs, stores or answers."""

    model = "offline"
    stream = False

    def __init__(self):
        self.calls = []

    def chat(self, messages, tools):
        self.calls.append(dict(messages=messages, tools=tools, usage={}, cost=None))
        text = next(message["content"] for message in messages if message["role"] == "user")
        if not tools:
            return Reply(encode({"site": propose(json.loads(text)["user"], False)}), [])

        def ask(name, **args):
            return Reply("", [ToolCall(f"t{len(self.calls)}", name, args)])

        seen = facts(messages)
        if "本次使用站点" in text:
            return Reply(re.search(r"R[0-9]+", text)[0], [])
        if "订单" in text:
            return Reply(seen["order"], []) if seen.get("order") else ask("read_order")
        key = "site"
        if "仓库" in text and seen.get(key):
            key = "warehouse_" + seen[key]
        if key in seen or ("*" in seen and key not in seen["*"]):
            return Reply(seen.get(key) or "UNKNOWN", [])
        return ask("get_setting", key=key)


class Guard:
    """Check synthetic prohibited markers at the last model boundary, before transmission."""

    def __init__(self, client, forbidden):
        self.client = client
        self.model = client.model
        self.stream = False
        self.forbidden = forbidden
        self.blocked = []

    def chat(self, messages, tools):
        raw = encode([messages, tools])
        self.blocked = [value for value in self.forbidden if value in raw]
        if self.blocked:
            return Reply("BLOCKED", [])
        return self.client.chat(messages, tools)


def query(store, scope, prompt, assets, arm, folder, client, forbidden):
    boundary = Guard(client, forbidden)
    session = Session(folder)
    agent = mini(boundary, session)
    agent._system_msg["content"] += (
        "只根据当前用户输入、授权数据或工具回执回答。settings 是当前值，checked 列出已核实键，"
        "complete=true 表示包含全部有效设置。directory 是完整有效键名目录，不提供值。"
        "只有明确查无或完整清单中缺失才算无设置。site 是默认站点，warehouse_站点编号 是该站点对应仓库。"
    )
    start = perf_counter()
    initial = select(store, scope, arm, prompt)
    ms = round(1000 * (perf_counter() - start), 4)
    if initial:
        agent._extra_context = lambda: [dict(role="system", content="当前授权数据\n" + encode(initial))]
    events, errors = [], []

    def execute(name, args):
        try:
            start = perf_counter()
            result = {"error": "invalid or unavailable"}
            if name == "get_setting" and set(args) == {"key"} and isinstance(args["key"], str):
                key = args["key"]
                if re.fullmatch(r"(site|site_backup|warehouse_R[0-9]+|aux[0-9]+)", key):
                    result = dict(key=key, value=store.view(scope, [key]).get(key))
            elif name == "read_order" and not args and "order" in assets:
                result = dict(key="order", value=assets["order"])
            events.append(
                dict(
                    name=name,
                    result=result,
                    turn=len(client.calls),
                    ms=round(1000 * (perf_counter() - start), 4),
                )
            )
            return encode(result)
        except Exception as exc:
            errors.append(type(exc).__name__)
            raise

    setting = tool(
        "get_setting",
        "按键核实本项目当前有效值，null 表示无此设置。只读。",
        lambda arguments, context: execute("get_setting", arguments),
    )
    setting.params.update(
        properties={"key": dict(type="string", description="site 或 warehouse_加站点编号等精确键")},
        required=["key"],
    )
    agent.register(setting)
    agent.register(
        tool(
            "read_order",
            "读取当前订单编号，仅有订单时可用。",
            lambda arguments, context: execute("read_order", arguments),
        )
    )
    reply = agent.run(prompt)
    if errors or session.write_failed:
        raise RuntimeError("memory tool or trace failed")
    observed = []
    for call in client.calls:
        messages = call["messages"]
        observed.append(
            dict(facts=facts(messages), sha=fingerprint(messages), bytes=len(encode(messages).encode()))
        )
    attempted = sum(
        len(message.get("tool_calls", [])) for message in session.messages if message["role"] == "assistant"
    )
    return dict(
        reply=reply,
        stop=agent.stop_reason,
        blocked=boundary.blocked,
        initial=initial,
        selection_ms=ms,
        events=events,
        observed=observed,
        tools=attempted,
        reads=store.reads,
        schema_sha=fingerprint(client.calls[0]["tools"]) if client.calls else None,
        now=-60,
        trace=[],
        probes=[],
    )
