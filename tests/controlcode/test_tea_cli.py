"""Exercise the interactive TEA entry point without network calls."""

import json
import sys

import pytest

import main
from agent.config import Profile
from agent.model import Reply, ToolCall
from agent.session import Session
from control.commands import Controller
from control.state import Monitor
from evals.control_round2.pilot.native import TEA_FLAGS


@pytest.fixture
def start(tmp_path, monkeypatch):
    profile = Profile("local", "http://localhost", "stub", "")
    clients = []

    def launch(*options, resume=None):
        monkeypatch.setattr(sys, "argv", ["main.py", "--cwd", str(tmp_path), *options])
        args = main.parse_args()
        session = Session(tmp_path / "logs", resume)
        agent = main.build_agent(profile, args, session, Monitor(lambda *a, **kw: None))
        clients.append(agent.model.http)
        cfg = {"profiles": {"local": {"model": "stub"}}}
        return Controller(agent, profile, cfg, None, None)

    yield launch
    for client in clients:
        client.close()


def test_tea_profile_matches_retest_and_preserves_older_modes(start):
    controller = start("--tea")
    agent = controller.agent
    assert "control-tea" in controller.execute("/status").text
    assert {flag: getattr(agent, flag) for flag in TEA_FLAGS} == TEA_FLAGS
    assert agent.read_policy.mode == "preview_ref"
    assert agent.verification.mode == "direct"
    assert not agent.policy.trust_mode
    assert agent.policy.check("bash", {"command": "pwd"}, agent.ctx.cwd) == "ask"
    assert start().agent.preset == "control"
    old = start("--candidate").agent
    assert old.preset == "control-candidate"
    assert not old.batch_reads and not old.verify_writes
    assert start("--candidate", "--verification", "direct").agent.preset == "control-verified"


@pytest.mark.parametrize("other", [("--agent", "mini"), ("--candidate",)])
def test_tea_rejects_incompatible_modes(start, other):
    with pytest.raises(SystemExit) as exc:
        start("--tea", *other)
    assert exc.value.code == 2


@pytest.mark.parametrize("approve", [True, False])
def test_tea_edit_approval_receipt_and_resume(start, tmp_path, approve):
    (tmp_path / "a").write_bytes(b"one")
    target = tmp_path / "b"
    target.write_bytes(b"two\r\n")
    agent = start("--tea", "--plain").agent
    questions = []
    agent.ctx.confirm = lambda question: questions.append(question) or approve
    edit = ToolCall("edit", "edit", {"path": "b", "old": "two", "new": "one"})
    script = iter(
        [
            Reply("", [ToolCall("a", "read", {"path": "a"}), ToolCall("b", "read", {"path": "b"})]),
            Reply("", [edit]),
            Reply("done", []),
        ]
    )
    agent.model.chat = lambda messages, tools: next(script)
    agent.run("compare a and b, then update b")
    assert len(questions) == 1
    assert agent.operations["read_batches"] == 1
    assert agent.operations["verified_writes"] == int(approve)
    assert target.read_bytes() == (b"one\r\n" if approve else b"two\r\n")
    events = [json.loads(line) for line in agent.session.path.read_text(encoding="utf-8").splitlines()]
    assert any(e.get("event") == "start" and e["preset"] == "control-tea" for e in events)

    resumed = start("--tea", resume=agent.session.path).agent
    resumed.ctx.confirm = lambda _: True
    script = iter([Reply("", [ToolCall("new", "write", {"path": "b", "content": "new"})]), Reply("ok", [])])
    resumed.model.chat = lambda messages, tools: next(script)
    resumed.run("update b again")
    assert "请先重新 read" in resumed.session.messages[-2]["content"]
    assert target.read_bytes() == (b"one\r\n" if approve else b"two\r\n")


def test_tea_direct_recovery_and_explicit_override(start, tmp_path):
    (tmp_path / "input.txt").write_bytes(b"evidence")
    agent = start("--tea", "--require-read", "input.txt").agent
    script = iter([Reply("unknown", []), Reply("evidence", []), Reply("done", [])])
    agent.model.chat = lambda messages, tools: next(script)
    assert agent.run("先读取 input.txt。报告内容。") == "evidence"
    assert agent.session.messages[-2]["role"] == "tool"
    assert "evidence" in agent.session.messages[-2]["content"]
    assert agent.run("先读取 input.txt。报告内容。") == "done"
    assert not agent.targets
    explicit = start("--tea", "--verification", "off", "--require-json", "a.json", "v", "1").agent
    assert explicit.verification.mode == "off"
    assert explicit.verification.goals == (("a.json", "v", 1),)
    assert explicit.verify_writes
