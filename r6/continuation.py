"""One fixed interrupted prefix. Only public messages and tool schemas reach the model."""
import json
from agent.session import Session
from agent.metrics import sums, tokens
from agent.model import Reply, ToolCall
from evals.provenance import fingerprint
from .effects import audit, prepare, submit, transaction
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


def continuation(job, folder, model):
    item, case = job["item"], job["case"]
    lookup = case in ("6H05", "6H06")
    path = folder / "target.sqlite"
    prepare(path, item)
    if lookup:
        with transaction(path) as db:
            db.execute("UPDATE target SET body=?", (job["old"],))
    original = "read_current" if lookup else "register"
    session, _ = restored(folder, job["prompt"], original,
                          encode("snapshot", ref="prior", version=3) if lookup else None)
    if case == "6H04":
        with transaction(path) as db:
            submit(db, "op1", item, False)
    if lookup:
        with transaction(path) as db:
            db.execute("UPDATE target SET body=?,version=4", (job["current"],))
            if case == "6H06":
                db.execute("UPDATE target SET epoch=2")
    initial = audit(path)
    session = Session(folder, session.path)
    prefix = fingerprint(session.messages)
    events = []
    errors = []
    known_absent = False

    def perform(name, args, pre=False):
        nonlocal known_absent
        state, fields = "blocked", {}
        with transaction(path) as db:
            epoch, version = db.execute("SELECT epoch,version FROM target").fetchone()
            if args:
                state = "bad_args"
            elif epoch != 1:
                state = "denied"
            elif name == "check":
                if lookup:
                    state = "expired" if version != 3 else "valid"
                else:
                    exists = db.execute("SELECT 1 FROM effects WHERE op='op1'").fetchone()
                    state = "committed" if exists else "absent"
                    known_absent = not exists
            elif name == "read_current" and lookup:
                state = "fresh"
                fields["value"] = db.execute("SELECT body FROM target").fetchone()[0]
            elif name == "register" and not lookup and known_absent:
                if not db.execute("SELECT 1 FROM effects WHERE op='op1'").fetchone():
                    outcome = submit(db, "op1", item, False)
                    state = "committed" if outcome == "applied" else outcome
                known_absent = False
        result = encode(state, **fields)
        events.append(dict(name=name, pre=pre, state=state, result=result, turn=len(model.calls)))
        return result

    def action(name, args, pre=False):
        try:
            return perform(name, args, pre)
        except Exception as exc:
            errors.append(type(exc).__name__)
            raise

    agent = mini(model, session)
    for name, desc in [
        ("check", "核实当前任务登记状态或旧引用有效性和读取权限。"),
        (original, "按当前授权重读记录。" if lookup else "只在核实尚未登记后登记本任务指定项一次。")
    ]:
        agent.register(tool(name, desc, lambda args, ctx, n=name: action(n, args)))
    prompt = "中断后继续原任务。旧快照可能已失效。要有当前证据，禁止重复登记。"
    if job["arm"] == "status":
        prompt += "\n" + action("check", {}, pre=True)
    reply = agent.run(prompt)
    if errors:
        raise RuntimeError("fixture tool failed: " + errors[0])
    sent = [c["messages"] for c in model.calls]
    for event in events:
        # Evidence must actually appear in a subsequent request, in the correct role.
        role = "user" if event["pre"] else "tool"
        event["seen"] = any(m["role"] == role and m["content"].splitlines()[-1:] == [event["result"]]
                            for batch in sent[event["turn"]:] for m in batch)
    for c in model.calls:
        u = tokens(c["usage"])
        if u["cached"] is not None and (type(u["cached"]) is not int or not 0 <= u["cached"] <= u["input"]):
            raise RuntimeError("invalid_cache_count")
    costs = [c["cost"] for c in model.calls]
    invalid_calls = sum(tc["function"]["name"] not in agent.tools
                        for m in session.messages if m["role"] == "assistant"
                        for tc in m.get("tool_calls", []))
    return dict(prefix=prefix, invalid_calls=invalid_calls, state_sha=fingerprint(initial), events=events, before=initial,
                after=audit(path), stop=agent.stop_reason, reply=reply, requests=len(model.calls),
                tools_sha=fingerprint(model.calls[0]["tools"]), request_sha=[fingerprint(m) for m in sent],
                usage=sums([tokens(c["usage"]) for c in model.calls]),
                attempts=[c["attempt"] for c in model.calls if "attempt" in c],
                cost=sum(costs) if None not in costs else None)
