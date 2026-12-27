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
    model = Recorder(
        Reply("", [ToolCall("a", "read", {"path": "private"}), ToolCall("b", "read", {"path": "visible"})]),
        Reply("ok", []),
    )
    agent = workspace(model, Session(logs), Scope(), ctx, **flags)
    original = "check\n[用户请求 #222]"
    assert agent.run(original) == "ok"
    previous, schema = model.requests[-1]
    assert (STABLE_REQUESTS in previous[0]["content"]) == stable
    assert (BATCH_READS in previous[0]["content"]) == batch
    assert [message["tool_call_id"] for message in previous[-2:]] == ["a", "b"]
    assert "策略拒绝" in previous[-2]["content"] and "public" in previous[-1]["content"]
    assert "never return this" not in str(previous)
    resumed = Recorder(Reply("ok", []))
    resumed_agent = workspace(resumed, Session(logs, agent.session.path), Scope(), ctx, **flags)
    assert resumed_agent.run("continue") == "ok"
    current, new_schema = resumed.requests[0]
    assert new_schema == schema
    assert (current[: len(previous)] == previous) == stable
    assert current[1]["content"] == ("[用户请求 #1]\n" if stable else "[历史用户请求 #1]\n") + original
    assert current[-1]["content"] == ("[用户请求 #2]\n" if stable else "[当前用户请求 #2]\n") + "continue"
    assert [
        message["content"] for message in resumed_agent.session.messages if message["role"] == "user"
    ] == [original, "continue"]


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
    for name in ("stable_requests", "stable_history", "batch_reads", "verify_writes"):
        with pytest.raises(ValueError):
            workspace(*args, **{name: True})
        with pytest.raises(TypeError):
            workspace(*args, candidate=True, **{name: "false"})


class Allow:
    def check(self, name, args, cwd):
        return "allow"


def efficient(tmp_path, *groups, policy=None):
    replies = [Reply("", list(group)) for group in groups]
    model = Recorder(*replies, Reply("ok", []))
    agent = workspace(
        model,
        Session(tmp_path / "logs"),
        policy or Allow(),
        ToolContext(tmp_path, lambda _: False),
        candidate=True,
        batch_reads=True,
        verify_writes=True,
    )
    assert agent.run("update") == "ok"
    return agent, [message["content"] for message in agent.session.messages if message["role"] == "tool"]


def test_batch_and_verified_receipt(tmp_path):
    (tmp_path / "a").write_bytes(b"one")
    (tmp_path / "b").write_bytes(b"two\r\n")
    agent, results = efficient(
        tmp_path,
        [ToolCall("a", "read", {"path": "a"}), ToolCall("b", "read", {"path": "b"})],
        [ToolCall("c", "edit", {"path": "b", "old": "two", "new": "one"})],
    )
    assert len(agent.model.requests) == 3
    assert agent.operations["read_batches"] == agent.operations["verified_writes"] == 1
    assert results[-1] == "已写入 b（字节已核对）"
    assert (tmp_path / "b").read_bytes() == b"one\r\n"
    assert BATCH_READS in agent.model.requests[0][0][0]["content"]
    assert "必要测试" in agent.model.requests[0][0][0]["content"]


def test_counts_and_fresh_turn(tmp_path):
    write = {"path": "a", "content": "one"}
    agent, results = efficient(
        tmp_path,
        [ToolCall("a", "write", write)],
        [ToolCall("b", "write", write)],
        [ToolCall("c", "read", {"path": "a"})],
    )
    assert agent.operations["verified_writes"] == agent.operations["unchanged_writes"] == 1
    assert agent.operations["rereads_after_write"] == 1
    assert "内容一致" in results[1]
    agent.model = Recorder(
        Reply("", [ToolCall("d", "write", dict(write, content="changed"))]), Reply("ok", [])
    )
    agent.run("next")
    assert not any(agent.operations.values())
    assert "请先重新 read" in agent.session.messages[-2]["content"]
    assert (tmp_path / "a").read_bytes() == b"one"


def test_intervening_writer_is_not_overwritten(tmp_path, monkeypatch):
    from agent import guarded_files

    original = guarded_files.atomic_write

    def race(path, data, before):
        original(path, data, before)
        path.write_bytes(b"peer")

    monkeypatch.setattr(guarded_files, "atomic_write", race)
    path = tmp_path / "a"
    path.write_bytes(b"before")
    agent, results = efficient(
        tmp_path,
        [ToolCall("a", "read", {"path": "a"})],
        [ToolCall("b", "write", {"path": "a", "content": "one"})],
        [ToolCall("c", "write", {"path": "a", "content": "two"})],
    )
    assert agent.operations["unverified_writes"] == 1 and not agent.operations["verified_writes"]
    assert "未确认" in results[1] and "请先重新 read" in results[2]
    assert path not in agent.versions and path.read_bytes() == b"peer"


def test_denied_read_never_becomes_a_receipt(tmp_path):
    class WriteOnly:
        def check(self, name, args, cwd):
            return "allow" if name == "write" else "deny"

    agent, results = efficient(
        tmp_path, [ToolCall("a", "write", {"path": "a", "content": "x"})], policy=WriteOnly()
    )
    assert results[0].startswith("Error:") and agent.operations["unverified_writes"] == 1
    assert not agent.versions


def test_version_conflict_rejects_stale_write(tmp_path):
    path = tmp_path / "a"
    path.write_bytes(b"before")

    class Concurrent(Allow):
        def check(self, name, args, cwd):
            if name == "write":
                path.write_bytes(b"peer")
            return "allow"

    agent, results = efficient(
        tmp_path,
        [ToolCall("a", "read", {"path": "a"})],
        [ToolCall("b", "write", {"path": "a", "content": "overwrite"})],
        policy=Concurrent(),
    )
    assert path.read_bytes() == b"peer" and "请先重新 read" in results[1]
    assert path not in agent.versions and agent.operations["version_conflicts"] == 1


def test_shell_invalidates_verified_version(tmp_path):
    agent, results = efficient(
        tmp_path,
        [ToolCall("a", "write", {"path": "a", "content": "x"})],
        [ToolCall("b", "bash", {"command": "echo ok"})],
        [ToolCall("c", "write", {"path": "a", "content": "y"})],
    )
    assert "请先重新 read" in results[-1]
    assert not agent.versions and not agent.confirmed_writes
