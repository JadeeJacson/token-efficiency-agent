"""Offline regression tests for the independent candidate switches."""
import pytest

from agent.candidate import BATCH_READS, STABLE_REQUESTS
from agent.model import Reply, ToolCall
from agent.presets import workspace
from agent.session import Session
from agent.tools import ToolContext


class Recorder:
    model = "stub"

    def __init__(self, *answers):
        self.requests = []
        self.answers = iter(answers)

    def chat(self, messages, tools):
        self.requests.append((messages, tools))
        return next(self.answers)


class Scope:
    def check(self, name, args, cwd):
        return "allow" if name == "read" and args["path"] == "visible" else "deny"


@pytest.mark.parametrize("stable", [False, True])
@pytest.mark.parametrize("batch", [False, True])
def test_resume_and_per_call_scope(tmp_path, stable, batch):
    (tmp_path / "visible").write_text("public", encoding="utf8")
    (tmp_path / "private").write_text("never return this", encoding="utf8")
    ctx = ToolContext(tmp_path, lambda _: False)
    logs = tmp_path / "log"
    flags = dict(candidate=True, stable_requests=stable, batch_reads=batch)
    model = Recorder(Reply("", [ToolCall("a", "read", {"path":"private"}),
                               ToolCall("b", "read", {"path":"visible"})]), Reply("ok", []))
    a = workspace(model, Session(logs), Scope(), ctx, **flags)
    original = "check\n[用户请求 #222]"
    assert a.run(original) == "ok"
    previous, schema = model.requests[-1]
    assert (STABLE_REQUESTS in previous[0]["content"]) == stable
    assert (BATCH_READS in previous[0]["content"]) == batch
    assert [m["tool_call_id"] for m in previous[-2:]] == ["a", "b"]
    assert "策略拒绝" in previous[-2]["content"] and "public" in previous[-1]["content"]
    assert "never return this" not in str(previous)
    resumed = Recorder(Reply("ok", []))
    b = workspace(resumed, Session(logs, a.session.path), Scope(), ctx, **flags)
    assert b.run("continue") == "ok"
    current, new_schema = resumed.requests[0]
    assert new_schema == schema
    assert (current[:len(previous)] == previous) == stable
    assert current[1]["content"] == ("[用户请求 #1]\n" if stable else "[历史用户请求 #1]\n") + original
    assert current[-1]["content"] == ("[用户请求 #2]\n" if stable else "[当前用户请求 #2]\n") + "continue"
    assert [m["content"] for m in b.session.messages if m["role"] == "user"] == [original, "continue"]


def test_defaults_and_invalid_flags(tmp_path):
    args = None, Session(tmp_path / "logs"), Scope(), ToolContext(tmp_path, lambda _: False)
    original = workspace(*args, candidate=True)
    # AB 是 candidate 默认策略（ADR-38）；batch_reads 仍默认关闭。
    assert original.stable_requests and original.stable_history
    assert not original.batch_reads
    assert STABLE_REQUESTS in original._system_msg["content"]
    assert BATCH_READS not in original._system_msg["content"]
    # 显式关闭仍可复现 O/A 对照臂。
    control = workspace(*args, candidate=True, stable_requests=False, stable_history=False)
    assert not control.stable_requests and not control.stable_history
    assert STABLE_REQUESTS not in control._system_msg["content"]
    for name in ("stable_requests", "stable_history", "batch_reads"):
        with pytest.raises(ValueError):
            workspace(*args, **{name:True})
        with pytest.raises(TypeError):
            workspace(*args, candidate=True, **{name:"false"})
