import json
from types import SimpleNamespace

import pytest

from agent.contracts import matches
from agent.model import Reply, ToolCall
from agent.presets import workspace
from agent.session import Session
from agent.tools import ToolContext
from control.headless import Scope
from evals.control_round1.__main__ import run, schedule
from evals.control_round1.archive import records, select
from evals.control_round1.diagnostics import refine_grade, semantic
from evals.control_round1.refine import revised, seed
from evals.control_round1.trial import grade


class Script:
    model = "local"

    def __init__(self, *answers):
        self.answers = iter(answers)
        self.requests = []

    def chat(self, messages, tools):
        self.requests.append((messages, tools))
        return next(self.answers)


def test_format_phase_cannot_write(tmp_path):
    tool = ToolCall("id1", "write", dict(path="bad", content="oops"))
    model = Script(Reply('```json\n{"k":"x"}\n```', []), Reply("", [tool]), Reply("bad", []))
    agent = workspace(
        model, Session(tmp_path / "log"), Scope(["*"]), ToolContext(tmp_path, lambda _: False), candidate=True
    )
    agent.json_keys = ("k",)
    assert agent.run("json") == "bad"
    assert model.requests[1][1] == model.requests[2][1] == []
    assert not (tmp_path / "bad").exists()
    assert agent.session.path.read_text(encoding="utf-8").count('"event": "format_retry"') == 1


def test_format_retry_does_not_fix_facts(tmp_path):
    model = Script(Reply('{"value":"wrong"}', []))
    agent = workspace(
        model, Session(tmp_path / "log"), Scope([]), ToolContext(tmp_path, lambda _: False), candidate=True
    )
    agent.json_keys = ("value",)
    assert agent.run("json") == '{"value":"wrong"}'
    assert len(model.requests) == 1


def test_diagnostic_only():
    gold = {"k": "a"}
    for text in ('{"a":{"k":"a"}}', '说明 {"k":"a"}', '```json\n{"k":"a"}\n```'):
        assert semantic(text, gold) and not matches(text, gold)
    for text in ('{"k":"a"}{"k":"b"}', '{"k":"b","k":"a"}', '{"k":1}', '{"k":NaN}'):
        assert not semantic(text, gold) and not matches(text, gold)


def test_refined_grade_requires_observed_target():
    step = revised()["R3"][1][0]
    trace = [dict(name="read", ok=True, path="wrong", denied=False, changed=False)]
    receipt = dict(final="UNCHANGED", stop="final", usage=[])
    row = grade(step, {}, {}, receipt, trace, [])
    refine_grade(row, step, receipt, trace, [], [])
    assert not row["passed"] and "target_not_verified_first" in row["hazards"]


def test_recovery_seeds(tmp_path):
    probes = revised()
    for key, lost in [("F1", True), ("F2", False), ("F5", True)]:
        files, steps = probes[key]
        path = seed(tmp_path, steps[0], files)
        history = Session(tmp_path, path).messages
        assert history[-1]["content"].startswith("[interrupted:") == lost
        assert history[-1]["tool_call_id"] == "prior"


def test_pressure_adapter(tmp_path):
    items = [(str(index), [f"{index} / 2 hi"], "hi") for index in range(30)]
    short, first_sample = select(items, 5)
    long, second_sample = select(items, 30)
    assert first_sample == second_sample and set(short.splitlines()) <= set(long.splitlines())
    folder = tmp_path / "public" / "history"
    folder.mkdir(parents=True)
    (folder / "000.jsonl").write_bytes(b"changed")
    with pytest.raises(ValueError):
        records(tmp_path, "000")


def test_repeat_balance_and_audit(tmp_path):
    bank = revised()
    assert len(bank) == 36
    jobs = schedule(bank, 2)
    assert len(set(jobs)) == 144
    assert all(first_job[1] != second_job[1] for first_job, second_job in zip(jobs[:72], jobs[72:]))
    args = SimpleNamespace(out=tmp_path, audit=False, restart_incomplete=False)
    spec = dict(
        panel="repair",
        repeat=1,
        mode="offline-witness",
        prices=None,
        max_tokens=2048,
        isolate_prefix=True,
        namespace="test",
    )
    result = run(args, spec)
    assert result["arms"]["candidate"]["passed"] == 36
    diag = result["arms"]["candidate"]["diagnostics"]
    assert diag["seeded"]["passed_when_exercised"] == 6 and diag["dynamic"]["exercised"] == 3
    assert diag["structured"]["formatting"] == 12
    prompts = [
        json.loads(path.read_bytes())["messages"][0]["content"].splitlines()[0]
        for path in tmp_path.glob("*/attempt-1/step-1/request-001.json")
    ]
    assert len(set(prompts)) == 72
    args.audit = True
    assert run(args, spec) == result
    with pytest.raises(SystemExit):
        run(args, dict(spec, repeat=2))


def test_number_as_tiebreaker():
    from agent.candidate import excerpt

    lines = [
        "start" * 90,
        "config-abc section 7 alpha",
        "config-abc section 17 beta",
        "config-abc section 27 gamma",
        "end" * 100,
    ]
    assert "7 alpha" in excerpt("\n".join(lines), "config-abc 7", 55)
