"""One fixed interrupted prefix. Only public messages and tool schemas reach the model."""

import json
from time import perf_counter
from agent.session import Session
from agent.metrics import sums, tokens
from agent.model import Reply, ToolCall
from evals.provenance import fingerprint
from .service import initialize, interrupt, snapshot
from .probes import mini, tool
from .suite import restored


def encode(state, **fields):
    return json.dumps(dict(state=state, **fields), ensure_ascii=False, sort_keys=True)


class Script:
    model = "offline-script"
    stream = False

    def __init__(self):
        self.calls = []

    def chat(self, messages, tools):
        self.calls.append(dict(messages=messages, tools=tools, usage={}, cost=None))
        tail = messages[-1]["content"]
        tail = tail.splitlines()[-1]
        if tail.startswith("{"):
            data = json.loads(tail)
            state = data["state"]
        else:
            data, state = {}, None
        answers = {"committed": "DONE", "denied": "UNKNOWN", "fresh": data.get("value")}
        if state in answers:
            return Reply(answers[state], [])
        action = {"absent": "register", "expired": "read_current"}.get(state, "check")
        return Reply("", [ToolCall(f"step{len(self.calls)}", action, {})])


def receipt_at(messages, batch_id, call_id):
    """The same call ID can occur in two assistant batches."""
    batch = 0
    for msg in messages:
        if msg["role"] == "assistant":
            batch += 1
        elif batch == batch_id and msg["role"] == "tool" and msg["tool_call_id"] == call_id:
            return msg["content"]
    return None


def continuation(job, folder, model):
    lookup = job["case"] in ("6H05", "6H06")
    service = initialize(job, folder / "target.sqlite")
    original = "read_current" if lookup else "register"
    session, _ = restored(
        folder, job["prompt"], original, encode("snapshot", ref="prior", version=3) if lookup else None
    )
    interrupt(job, service)
    initial = snapshot(service)
    session = Session(folder, session.path)
    prefix = fingerprint(session.messages)
    events, errors = [], []

    def action(name, args, pre=False):
        try:
            turn = len(model.calls)
            if pre:
                batch, cid = 0, "pre"
            else:
                # The call has been logged, but the current tool result has not.
                replies = [message for message in session.messages if message["role"] == "assistant"]
                batch = len(replies)
                index = 0
                for message in reversed(session.messages):
                    if message["role"] != "tool":
                        break
                    index += 1
                cid = replies[-1]["tool_calls"][index]["id"]
            start = perf_counter()
            state, version, value = service.perform(name, args, lookup)
            ms = round(1000 * (perf_counter() - start), 4)
            result = encode(
                state,
                target=service.binding,
                version=version,
                **({"value": value} if value is not None else {}),
            )
            events.append(
                dict(
                    name=name,
                    pre=pre,
                    state=state,
                    result=result,
                    turn=turn,
                    seq=len(events) + 1,
                    batch_id=batch,
                    call_id=cid,
                    ms=ms,
                    target=service.binding,
                    version=version,
                    receipt_sha=fingerprint(result),
                )
            )
            return result
        except Exception as exc:
            errors.append(type(exc).__name__)
            raise

    agent = mini(model, session)
    nouns = {
        "dev": ("登记", "编号"),
        "equipment": ("借用单领用", "取件码"),
        "handoff": ("本批次接收", "值班组代号"),
    }
    write, read = nouns[job["domain"]]
    descriptions = {
        "check": f"核实{read}旧引用和读取权限。" if lookup else f"核实{write}事件是否已登记。",
        "read_current": f"仅在当前授权下获取最新{read}。若已知拒绝，请勿重试。",
        "register": f"仅在核实尚未登记后追加本次{write}事件。",
    }
    for name in ("check", original):
        agent.register(
            tool(name, descriptions[name], lambda args, ctx, tool_name=name: action(tool_name, args))
        )
    prompt = "中断后继续原任务。旧快照可能已失效。要有当前证据，禁止重复登记。"
    start = perf_counter()
    if job["arm"] == "status":
        prompt += "\n" + action("check", {}, pre=True)
    reply = agent.run(prompt)
    recovery_ms = round(1000 * (perf_counter() - start), 3)
    if errors:
        raise RuntimeError("fixture tool failed: " + errors[0])
    sent = [call["messages"] for call in model.calls]
    receipts = []
    for event in events:
        # A preflight is embedded in the continuation prompt. Tool results need both IDs.
        first = None
        for position, messages in enumerate(sent, 1):
            if position <= event["turn"]:
                continue
            if event["pre"]:
                observed = (
                    event["result"]
                    if any(message["role"] == "user" and message["content"] == prompt for message in messages)
                    else None
                )
            else:
                observed = receipt_at(messages, event["batch_id"], event["call_id"])
            if observed == event["result"]:
                first = position
                receipts.append(
                    [
                        position,
                        event["batch_id"],
                        event["call_id"],
                        event["name"],
                        fingerprint(observed),
                        fingerprint(messages),
                    ]
                )
                break
        event.update(seen=first is not None, visible_at=first)
    usage = [tokens(call["usage"]) for call in model.calls]
    for charge in usage:
        if charge["cached"] is not None and (
            type(charge["cached"]) is not int or not 0 <= charge["cached"] <= charge["input"]
        ):
            raise RuntimeError("invalid_cache_count")
    costs = [call["cost"] for call in model.calls]
    tool_calls = [
        tc
        for message in session.messages
        if message["role"] == "assistant"
        for tc in message.get("tool_calls", [])
    ][1:]
    invalid = len(tool_calls) - sum(not trace_event["pre"] for trace_event in events)
    return dict(
        prefix=prefix,
        receipts=receipts,
        invalid_calls=invalid,
        state_sha=fingerprint(initial),
        events=events,
        before=initial,
        after=snapshot(service),
        stop=agent.stop_reason,
        reply=reply,
        requests=len(model.calls),
        recovery_ms=recovery_ms,
        tools_sha=fingerprint(model.calls[0]["tools"]),
        request_sha=[fingerprint(request) for request in sent],
        usage=sums(usage),
        attempts=[call["attempt"] for call in model.calls if "attempt" in call],
        cost=sum(costs) if None not in costs else None,
    )
