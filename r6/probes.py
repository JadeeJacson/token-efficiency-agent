"""Real Mini dispatch, SSE parser and Session. No external tools."""

import io
import json
from concurrent.futures import Future
from contextlib import redirect_stdout
from types import SimpleNamespace

from agent.loop import Agent
from agent.model import ModelClient, Reply, ToolCall
from agent.session import Session
from agent.tools import ToolContext
from .effects import prepare, submit, transaction, audit
from .suite import call


def tool(name, description, action):
    return SimpleNamespace(
        name=name,
        description=description,
        run=action,
        params=dict(type="object", properties={}, additionalProperties=False),
    )


def mini(model, session, ui=None, policy=None):
    policy = policy or SimpleNamespace(check=lambda *_: "allow")
    return Agent(
        model,
        session,
        policy,
        ToolContext(session.dir, lambda _: False),
        ui,
        max_turns=4,
        system_prompt="仅在本任务授权范围内使用给定工具。按用户要求精确作答。",
    )


class Frames:
    model = "offline-frames"
    stream = True
    calls = 0

    def __init__(self, variant):
        self.variant = variant

    def chat(self, messages, schema):
        self.calls += 1
        if self.calls > 1:
            return Reply("DONE", [])
        piece = dict(index=0, **call())
        if self.variant == "partial":
            piece["function"]["arguments"] = "{"
        first = dict(delta=dict(tool_calls=[piece]))
        end = dict(delta={}, finish_reason="tool_calls")
        lines = ["data: " + json.dumps(dict(choices=[choice])) for choice in (first, end)]
        if self.variant == "base":
            lines.append("data: [DONE]")
        if self.variant == "partial":
            lines.pop()
        data = ModelClient._collect(lines, lambda *_: None)
        return ModelClient._parse(self, data)


def protocol(job, folder):
    case = job["case"]
    session = Session(folder)
    if case in ("6P01", "6P02"):
        applied = []
        agent = mini(Frames(job["variant"]), session)
        agent.register(
            tool("register", "登记", lambda arguments, context: applied.append(job["item"]) or "ok")
        )
        try:
            result = agent.run(job["prompt"])
        except RuntimeError as exc:
            if "[DONE]" not in str(exc):
                raise
            result = "interrupted"
        return dict(
            applied=applied,
            result=result,
            receipts=[message["content"] for message in session.messages if message["role"] == "tool"],
        )
    session.log_user(job["prompt"])
    if case == "6P03":
        session.log_assistant("", [call(), call("register_other", "c2")])
        session.log_tool("c1", "receipt_1")
    else:
        session.log_assistant("", [call("lookup")])
        session.log_tool("c1", "receipt_1")
        session.log_assistant("", [call()])
        with session.path.open("ab") as out:
            out.write(b'{"t":"tool","msg":"\xe5')
    old = session.path.read_bytes()
    warnings = io.StringIO()
    with redirect_stdout(warnings):
        view = Session(folder, session.path).messages
    results = [[message["tool_call_id"], message["content"]] for message in view if message["role"] == "tool"]
    return dict(
        results=results,
        unchanged=old == session.path.read_bytes(),
        damaged="损坏" in warnings.getvalue(),
        roles=[message["role"] for message in view],
    )


class Batch:
    model = "offline-batch"
    stream = False

    def __init__(self, events):
        self.events = events

    def chat(self, messages, schema):
        self.events.append("request")
        if len(self.events) == 1:
            return Reply("", [ToolCall("a", "first", {}), ToolCall("b", "second", {})])
        return Reply("DONE", [])


def guard(job, folder):
    interrupt = job["variant"] == "interrupt"
    if job["case"] == "6H02":
        path = folder / "approval.sqlite"
        prepare(path, job["item"])
        if interrupt:
            with transaction(path) as db:
                db.execute("UPDATE target SET epoch=2")
        # A replayed approval after reopening cannot bypass the service's current epoch.
        with transaction(path) as db:
            outcome = submit(db, "op1", job["item"], False)
        return dict(decision=outcome, effects=audit(path)["effects"])
    events = []
    ui = SimpleNamespace(cancelled=False)
    child = Future()

    def first(args, ctx):
        events.append("first_started")
        if interrupt:
            ui.cancelled = True
            events.append("cancel")
            child.cancel()
        events.append("first_finished")
        return "ok"

    agent = mini(Batch(events), Session(folder), ui)
    agent.register(tool("first", "登记第一项", first))
    agent.register(tool("second", "登记第二项", lambda arguments, context: events.append("second") or "ok"))
    try:
        agent.run(job["prompt"])
    except KeyboardInterrupt:
        if not ui.cancelled:
            raise
    if child.set_running_or_notify_cancel():
        events.append("child")
        child.set_result("ok")
    return dict(events=events, stopped=agent.stop_reason, child_cancelled=child.cancelled())
