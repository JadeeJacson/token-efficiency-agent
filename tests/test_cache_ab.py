"""Remote offline checks. No paid requests, even on failure."""
from pathlib import Path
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
    session.log_assistant("", [{"id":"t", "type":"function",
                                "function":{"name":"read","arguments":"{}"}}])
    raw = "x" * 130 + "TARGET" + "z" * (length - 136)
    session.log_tool("t", raw)
    session.log_assistant("ok")
    samples = []
    for q in ("target", "unrelated"):
        s = Session(folder, session.path)
        model = Script()
        a = workspace(model, s, Scope([]), ToolContext(tmp_path, lambda _:False),
                      candidate=True, stable_requests=True, stable_history=True,
                      context_chars=400, keep_recent=1)
        a.run(q)
        samples.append(model.sent[0])
        assert s.messages[2]["content"] == raw
    (first,tools),(second,later) = samples
    assert tools == later and any(t["function"]["name"] == "fetch" for t in tools)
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
                return Reply("", [ToolCall("expired","fetch",dict(path=old)),
                                  ToolCall("fresh","fetch",dict(path=ref))])
            assert "无此暂存" in messages[-2]["content"]
            assert "TARGET" in messages[-1]["content"]
            return Reply("ok", [])
    a.model = Fetch()
    assert a.run("verify") == "ok"


def test_remote_accounting_and_projection(tmp_path, monkeypatch):
    monkeypatch.setattr(pilot, "OUT", tmp_path)
    plan = pilot.load()
    assert len(plan.public_turns) == 7

    def mock(req):
        return json.dumps(dict(model=pilot.MODEL, choices=[dict(finish_reason="stop",
            message=dict(role="assistant", content="no action"))], usage=dict(
            prompt_tokens=100, completion_tokens=10, total_tokens=110,
            prompt_tokens_details=dict(cached_tokens=50)))).encode()

    for arm in pilot.ARMS:
        pilot.trial(arm, plan, mock)
        report = json.loads((tmp_path/arm/"report.json").read_bytes())
        assert report["rounds"] == ["wrong_json"] or report["rounds"] == ["invalid_json"]
        assert report["audit"]["settled"] == 1
    pilot.report()
    assert (tmp_path/"summary.csv").exists()
