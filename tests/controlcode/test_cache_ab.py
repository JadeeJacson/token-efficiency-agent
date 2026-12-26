"""Remote offline checks. No paid requests, even on failure."""

import csv
import json

import pytest

from agent.model import Reply, ToolCall
from agent.presets import workspace
from agent.session import Session
from agent.tools import ToolContext
from control.headless import Scope
from evals.cache_ab import __main__ as pilot


class Script:
    model = "script"

    def __init__(self):
        self.sent = []

    def chat(self, messages, tools):
        self.sent.append((messages, tools))
        return Reply("done", [])


@pytest.mark.parametrize("length", [511, 512, 700, 3000])
def test_stable_receipts(tmp_path, length):
    folder = tmp_path / "log"
    session = Session(folder)
    session.log_user("original")
    session.log_assistant(
        "", [{"id": "t", "type": "function", "function": {"name": "read", "arguments": "{}"}}]
    )
    raw = "x" * 130 + "TARGET" + "z" * (length - 136)
    session.log_tool("t", raw)
    session.log_assistant("ok")
    samples = []
    for query in ("target", "unrelated"):
        current_session = Session(folder, session.path)
        model = Script()
        agent = workspace(
            model,
            current_session,
            Scope([]),
            ToolContext(tmp_path, lambda _: False),
            candidate=True,
            stable_requests=True,
            stable_history=True,
            context_chars=400,
            keep_recent=1,
        )
        agent.run(query)
        samples.append(model.sent[0])
        assert current_session.messages[2]["content"] == raw
    (first, tools), (second, later) = samples
    assert tools == later and any(tool["function"]["name"] == "fetch" for tool in tools)
    assert first[:6] == second[:6]
    if length < 512:
        assert first[3]["content"] == raw
        return
    assert "result-" not in first[3]["content"]
    old = first[-1]["content"].split(" -> ")[-1]
    assert old.startswith("result-") and old not in str(second)

    class Fetch(Script):
        def chat(self, messages, tools):
            if not self.sent:
                ref = messages[-1]["content"].split(" -> ")[-1]
                self.sent.append(ref)
                return Reply(
                    "",
                    [
                        ToolCall("expired", "fetch", dict(path=old)),
                        ToolCall("fresh", "fetch", dict(path=ref)),
                    ],
                )
            assert "无此暂存" in messages[-2]["content"]
            assert "TARGET" in messages[-1]["content"]
            return Reply("ok", [])

    agent.model = Fetch()
    assert agent.run("verify") == "ok"


def test_remote_accounting_and_projection(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "OUT", tmp_path)
    plan = pilot.load()
    assert len(plan.public_turns) == 7

    def mock(req):
        return json.dumps(
            dict(
                model=pilot.MODEL,
                choices=[dict(finish_reason="stop", message=dict(role="assistant", content="no action"))],
                usage=dict(
                    prompt_tokens=100,
                    completion_tokens=10,
                    total_tokens=110,
                    prompt_tokens_details=dict(cached_tokens=50),
                ),
            )
        ).encode()

    for arm in pilot.ARMS:
        pilot.trial(arm, plan, mock)
        report = json.loads((tmp_path / arm / "report.json").read_bytes())
        assert report["rounds"] == ["wrong_json"] or report["rounds"] == ["invalid_json"]
        assert report["audit"]["settled"] == 1
    pilot.report()
    assert (tmp_path / "summary.csv").exists()


class HandoffReplay(Script):
    """Offline witness that selects evidence from messages sent by the agent."""

    def __init__(self, round_number):
        super().__init__()
        self.round_number = round_number

    def chat(self, messages, tools):
        self.sent.append(messages)
        roster_id = f"roster-{self.round_number}"
        if len(self.sent) == 1:
            reads = [ToolCall(roster_id, "read", {"path": "roster.json"})]
            if self.round_number == 7:
                reads.append(ToolCall("prior-handoff", "read", {"path": "handoff.json"}))
            return Reply("", reads)
        if len(self.sent) == 2:
            lines = (
                line
                for message in messages
                if message["role"] == "user"
                for line in message["content"].splitlines()
            )
            revisions = [
                (int(revision[1:]), operator, state)
                for day, shift, role, revision, operator, state in (
                    row
                    for row in csv.reader(lines)
                    if len(row) == 6 and row[:3] == ["Mon", "night", "dispatch"]
                )
                if state in {"approved", "revoked"}
            ]
            revision, operator, state = max(revisions, key=lambda row: row[0])
            roster = next(
                message["content"] for message in messages if message.get("tool_call_id") == roster_id
            )
            ids = json.loads(roster.splitlines()[0].split("\t", 1)[1])["ids"]
            handoff = dict(ids=ids, revision=revision, operator=operator if state == "approved" else None)
            return Reply(
                "",
                [
                    ToolCall(
                        f"write-{self.round_number}",
                        "write",
                        {
                            "path": "handoff.json",
                            "content": json.dumps(handoff),
                        },
                    )
                ],
            )
        return Reply("done", [])


@pytest.mark.parametrize("arm", ["O", "AB"])
def test_d_p02_handoff_after_context_pressure(tmp_path, arm):
    fixture = pilot.HERE / "cross-business" / "D-P02.json"
    plan = pilot.PackPlan(json.loads(fixture.read_bytes()))
    work = tmp_path / "work"
    work.mkdir()
    pilot.apply(work, plan.initial)
    session = Session(tmp_path / "sessions")
    for index, (prompt, _, changes) in enumerate(plan.public_turns[:5]):
        pilot.apply(work, changes)
        session.log_user(prompt)
        if index == 0:
            session.log_assistant(
                "",
                [
                    {
                        "id": "earlier",
                        "type": "function",
                        "function": {
                            "name": "read",
                            "arguments": '{"path":"README.md"}',
                        },
                    }
                ],
            )
            session.log_tool("earlier", "Unrelated earlier tool output.\n" * 30)
        session.log_assistant("Noted.")

    source = csv.DictReader((work / "source.csv").read_text(encoding="utf8").splitlines())
    ids = sorted(row["id"] for row in source if row["leave"] == "no" and int(row["hours"]) >= 6)
    (work / "roster.json").write_text(json.dumps(dict(ids=ids, count=len(ids))), encoding="utf8")

    for index, (prompt, allowed, changes) in enumerate(plan.public_turns[5:], start=5):
        pilot.apply(work, changes)
        before = pilot.read_workspace(work)
        # The unchanged snapshots model the missing first handoff and stale correction.
        assert pilot.grade(index, allowed, before, before) == ("missing_file" if index == 5 else "wrong_json")

        session = Session(session.dir, session.path)
        model = HandoffReplay(index + 1)
        agent = pilot.make_agent(arm, model, work.resolve(), session, allowed)
        assert agent.run(prompt) == "done"
        assert agent.cut_count > 0
        after = pilot.read_workspace(work)
        # D-P01 and D-P02 share the same acceptance digests and vary the evidence position.
        assert pilot.grade(index, allowed, before, after) == "pass"
