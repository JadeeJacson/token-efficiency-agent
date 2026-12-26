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
    for name in ("stable_requests", "stable_history", "batch_reads", "verify_writes"):
        with pytest.raises(ValueError):
            workspace(*args, **{name:True})
        with pytest.raises(TypeError):
            workspace(*args, candidate=True, **{name:"false"})


class Allow:
    def check(self, name, args, cwd):
        return "allow"


def efficient(tmp_path, *groups, policy=None):
    replies = [Reply("", list(g)) for g in groups]
    model = Recorder(*replies, Reply("ok", []))
    agent = workspace(model, Session(tmp_path / "logs"), policy or Allow(),
                      ToolContext(tmp_path, lambda _: False), candidate=True,
                      batch_reads=True, verify_writes=True)
    assert agent.run("update") == "ok"
    return agent, [m["content"] for m in agent.session.messages if m["role"] == "tool"]


def test_batch_and_verified_receipt(tmp_path):
    (tmp_path / "a").write_bytes(b"one")
    (tmp_path / "b").write_bytes(b"two\r\n")
    a, results = efficient(tmp_path,
        [ToolCall("a", "read", {"path": "a"}), ToolCall("b", "read", {"path": "b"})],
        [ToolCall("c", "edit", {"path": "b", "old": "two", "new": "one"})])
    assert len(a.model.requests) == 3
    assert a.operations["read_batches"] == a.operations["verified_writes"] == 1
    assert results[-1] == "已写入 b（字节已核对）"
    assert (tmp_path / "b").read_bytes() == b"one\r\n"
    assert BATCH_READS in a.model.requests[0][0][0]["content"]
    assert "必要测试" in a.model.requests[0][0][0]["content"]


def test_counts_and_fresh_turn(tmp_path):
    write = {"path": "a", "content": "one"}
    a, results = efficient(tmp_path, [ToolCall("a", "write", write)],
                           [ToolCall("b", "write", write)], [ToolCall("c", "read", {"path":"a"})])
    assert a.operations["verified_writes"] == a.operations["unchanged_writes"] == 1
    assert a.operations["rereads_after_write"] == 1
    assert "内容一致" in results[1]
    a.model = Recorder(Reply("", [ToolCall("d", "write", dict(write, content="changed"))]), Reply("ok", []))
    a.run("next")
    assert not any(a.operations.values())
    assert "请先重新 read" in a.session.messages[-2]["content"]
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
    a, results = efficient(tmp_path, [ToolCall("a", "read", {"path":"a"})],
        [ToolCall("b", "write", {"path":"a", "content":"one"})],
        [ToolCall("c", "write", {"path":"a", "content":"two"})])
    assert a.operations["unverified_writes"] == 1 and not a.operations["verified_writes"]
    assert "未确认" in results[1] and "请先重新 read" in results[2]
    assert path not in a.versions and path.read_bytes() == b"peer"


def test_denied_read_never_becomes_a_receipt(tmp_path):
    class WriteOnly:
        def check(self, name, args, cwd):
            return "allow" if name == "write" else "deny"
    a, results = efficient(tmp_path, [ToolCall("a", "write", {"path":"a","content":"x"})],
                           policy=WriteOnly())
    assert results[0].startswith("Error:") and a.operations["unverified_writes"] == 1
    assert not a.versions


def test_version_conflict_rejects_stale_write(tmp_path):
    path = tmp_path / "a"
    path.write_bytes(b"before")

    class Concurrent(Allow):
        def check(self, name, args, cwd):
            if name == "write":
                path.write_bytes(b"peer")
            return "allow"

    a, results = efficient(tmp_path, [ToolCall("a", "read", {"path":"a"})],
                           [ToolCall("b", "write", {"path":"a", "content":"overwrite"})],
                           policy=Concurrent())
    assert path.read_bytes() == b"peer" and "请先重新 read" in results[1]
    assert path not in a.versions and a.operations["version_conflicts"] == 1


def test_shell_invalidates_verified_version(tmp_path):
    a, results = efficient(tmp_path,
        [ToolCall("a", "write", {"path":"a", "content":"x"})],
        [ToolCall("b", "bash", {"command":"echo ok"})],
        [ToolCall("c", "write", {"path":"a", "content":"y"})])
    assert "请先重新 read" in results[-1]
    assert not a.versions and not a.confirmed_writes
