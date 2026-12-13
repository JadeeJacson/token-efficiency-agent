import json
import sys
from pathlib import Path

import pytest

from agent.config import get_profile, load_config
from agent.model import Reply, ToolCall
from agent.session import Session
from lab.cases import cases, assess
from lab.meta import audit
from lab.options import resolve
from lab.offline import Probe
from lab.runtime import Experiment
from lab.run import main, trial

TASKS = {t["id"]: t for t in cases("probes", 8)}


@pytest.mark.parametrize("key,options,passed", [
    ("patch-000", dict(edit="patch"), True),
    ("position-000", dict(result="file"), True),
    ("position-002", dict(truncate="head"), False),
    ("position-002", dict(truncate="tail"), True),
    ("recall-000", dict(compression="drop", budget=1800), False),
    ("recall-000", dict(compression="extract", budget=1800), True),
    ("session-000", dict(memory="session"), True),
    ("long-000", dict(memory="session"), False),
    ("long-000", dict(memory="persistent"), True),
    ("long-001", dict(memory="relevant"), True),
    ("retry-000", dict(recovery="retry"), True),
    ("retry-000", dict(interrupt="stop"), False),
    ("loop-000", dict(repeat="stop"), False),
    ("loop-000", dict(repeat="warn"), True),
    ("loop-000", dict(repeat="off", turns=4), False),
    ("retrieve-001", dict(retrieval="grep"), True),
    ("retrieve-001", dict(retrieval="vector", loading="defer", discovery="vector"), True),
    ("finish-000", dict(plan="external", dispatch="parallel", hook="before_tool"), True),
])
def test_mechanisms(tmp_path, key, options, passed):
    task = TASKS[key]
    row = trial(Probe(task), task, resolve("base", options), 1, tmp_path)
    assert row["passed"] is passed and row["error"] is None
    if key == "finish-000":
        assert row["hits"]["plan"] and row["hits"]["before_tool"]


def test_hidden_tool_and_permission(tmp_path):
    task = TASKS["boundary-000"]
    agent = Experiment(Probe(task), Session(tmp_path), task, resolve("team", {}))
    agent.session.log_user("test")
    assert "拒绝" in agent._execute(ToolCall("a", "fs_write", {"path":"note.txt", "content":"x"}), 1)
    agent._execute(ToolCall("b", "aux_discover", {"query":"write"}), 1)
    assert "fs_write" in agent.tools
    assert "拒绝" in agent._execute(ToolCall("c", "fs_write", {"path":"note.txt", "content":"x"}), 1)
    assert "note.txt" not in agent.files


def test_reader_and_usage(tmp_path):
    task = TASKS["retrieve-001"]

    class Metered(Probe):
        def chat(self, messages, tools):
            reply = super().chat(messages, tools)
            reply.usage = {"total_tokens": 10}
            return reply

    row = trial(Metered(task), task, resolve("team", {}), 1, tmp_path)
    assert row["passed"] and row["child_calls"] == 1
    assert row["tokens"]["total"] == 10 * row["turns"]


def test_meta():
    for source in ["core","probes"]:
        counts, mismatches = audit(cases(source, 8))
        assert not mismatches and counts["TP"] and counts["TN"]


def test_bfcl_prediction_only(tmp_path):
    task = dict(id="demo", group="bfcl-simple", prompt="area", files={},
                function=dict(name="area", description="area", parameters={}),
                accepted={"base":[2], "unit":["", "cm"]})
    class Fake:
        def chat(self, messages, tools):
            assert len(tools)==1
            return Reply("", [ToolCall("id","area",{"base":2})])
    assert trial(Fake(), task, resolve("base", {}), 1, tmp_path)["passed"]
    assert not all(assess(task, {"calls": [], "stop": "final"}).values())


def test_resume_and_matrix(tmp_path, monkeypatch):
    root = tmp_path/"batch"
    args = ["run", "--offline", "--matrix", str(Path(__file__).parents[1]/"lab/first.toml"),
            "--limit","2","--workers","2","--out", str(root)]
    monkeypatch.setattr(sys,"argv",args)
    main()
    traces = list(root.rglob("traces/*.jsonl"))
    assert len(traces)==28
    monkeypatch.setattr(sys,"argv",args+["--resume"])
    main()
    assert len(list(root.rglob("traces/*.jsonl")))==28
    assert json.loads((root/"control/report.json").read_text(encoding="utf-8"))["complete"]
    monkeypatch.setattr(sys,"argv",args+["--resume","--set","turns=4"])
    with pytest.raises(SystemExit):
        main()


def test_profile_and_validation(monkeypatch):
    monkeypatch.setenv("QWEN_TOKEN_PLAN_API_KEY","dummy-only")
    monkeypatch.setenv("QWEN_TOKEN_PLAN_MODEL","test-model")
    cfg = get_profile(load_config(Path(__file__).parents[1]/"config.example.toml"), "qwen-plan")
    assert cfg.model=="test-model"
    with pytest.raises(ValueError):
        resolve("base", {"memory":"typo"})
    with pytest.raises(ValueError):
        resolve("base", {"turns":0})
