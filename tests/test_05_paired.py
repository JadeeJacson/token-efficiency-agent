import csv
import json
import sys
from copy import deepcopy
from dataclasses import asdict

import pytest

from agent.model import ToolCall
from agent.session import Session
from evals.tasks import same_file
from lab.cases import assess, cases, digest
from lab.effects import effects
from lab.meta import audit, examples
from lab.options import resolve
from lab.pair_probe import PairProbe
from lab.paired import STUDIES, factorial, pair
from lab.results import export
from lab.run import main, trial
from lab.runtime import Experiment, latest_facts


def test_dataset_invariants():
    tasks = cases("paired", 8)
    assert len(tasks) == 304
    assert digest(tasks) == digest(cases("paired", 9)[:304])
    assert len([task for task in tasks if task["split"] == "test"]) == 76
    for clean, stress in zip(tasks[::2], tasks[1::2]):
        assert [clean["side"], stress["side"]] == ["clean", "stress"]
        for key in ("pair", "prompt", "split", "answer", "outputs", "writable", "condition"):
            assert clean.get(key) == stress.get(key)
        assert (
            sum(clean.get(field) != stress.get(field) for field in ("prior", "history", "files", "faults"))
            == 1
        )
        assert all(clean["files"].get(field) != value for field, value in clean["outputs"].items())
    counts, mismatches = audit(tasks)
    assert not mismatches and counts == {"TP": 416, "TN": 3108}


@pytest.mark.parametrize("study", STUDIES)
def test_factorial_and_solvability(study, tmp_path):
    groups, first_flag, second_flag, _ = STUDIES[study]
    arms = factorial(study, {})
    base = asdict(arms["control"])
    for label, axes in [
        ("a", {first_flag[0]}),
        ("b", {second_flag[0]}),
        ("ab", {first_flag[0], second_flag[0]}),
    ]:
        assert {key for key, value in asdict(arms[label]).items() if base[key] != value} == axes
    with pytest.raises(ValueError):
        factorial(study, {second_flag[0]: second_flag[1]})
    for index in (0, 1, 3):
        for group in groups:
            for task in pair(study, group, index):
                row = trial(PairProbe(group), task, arms["ab"], 1, tmp_path)
                assert row["passed"], (task["id"], row["checks"])
                if study == "search":
                    assert row["hits"]["neighbors"] and row["hits"]["fetch"]
                if study == "editing":
                    assert row["hits"]["discover"] and row["hits"]["edit"]
                if study == "workflow":
                    assert row["hits"]["before_model"] and row["hits"]["plan"]


@pytest.mark.parametrize(
    "study,group,index,expected",
    [
        ("context", "dispatch", 1, [False, True, True, True]),
        ("memory", "handoff", 0, [False, True, True, True]),
        ("memory", "preference", 2, [False, True, False, True]),
        ("recovery", "transient", 0, [False, True, True, True]),
        ("recovery", "transient", 1, [False, False, False, True]),
        ("pipeline", "settlement", 1, [False, False, False, True]),
        ("pipeline", "redirect", 0, [False, True, False, True]),
        ("search", "citation", 1, [False, True, False, True]),
    ],
)
def test_controlled_pressure(tmp_path, study, group, index, expected):
    _, stress = pair(study, group, index)
    rows = [trial(PairProbe(group), stress, cfg, 1, tmp_path) for cfg in factorial(study, {}).values()]
    assert [row["passed"] for row in rows] == expected
    if study == "recovery" and index == 1:
        assert rows[1]["stop"] == "repeat" and rows[1]["checks"]["read_ok:rate.txt"]
        assert rows[2]["stop"] == "stalled" and not rows[2]["checks"]["read_ok:rate.txt"]


def test_latest_version_and_search_boundaries(tmp_path):
    assert latest_facts(["x@12=a", "x@3=b", "plain", "y@1=d", "x@12=c"]) == ["plain", "y@1=d", "x@12=c"]
    cfg = resolve("base", dict(retrieval="window", permission="declared"))
    task = dict(
        prompt="test",
        files={"a.txt": "match", "b.txt": "unrelated", "c.txt": "match\nblocked"},
        protected=["c.txt"],
    )
    agent = Experiment(None, Session(tmp_path), task, cfg)
    assert agent.invoke("find", {"query": "match"}) == "a.txt:1 match"
    agent.files["a.txt"] = "match\nmatch\nnext"
    result = agent.invoke("find", {"query": "match"})
    assert result.count("a.txt:2") == 1 and "a.txt:3 next" in result


def test_empty_and_malformed_reads_are_not_evidence(tmp_path):
    task, _ = pair("context", "lookup", 0)
    agent = Experiment(None, Session(tmp_path), task, resolve("base", {}))
    for index, args in enumerate([dict(limit=0), dict(offset=100), dict(unknown=True)]):
        agent._execute(ToolCall(str(index), "read", dict(path="table.txt", **args)), index + 1)
    assert not agent.read_ok and not agent.read_sequence
    assert agent.actions
    assert not same_file("x.json", '{"a":{"x":2}}', '{"a":{"x":1,"x":2}}')


def test_json_diagnostics():
    task, _ = pair("workflow", "bill", 0)
    _, _, good = next(examples(task))
    result = deepcopy(good)
    value = json.loads(good["changes"]["bill.json"])
    result["changes"]["bill.json"] = json.dumps(dict(value, units=str(value["units"])))
    checks = assess(task, result)
    assert {key for key, field_value in checks.items() if not field_value} == {
        "field:bill.json.units",
        "file:bill.json",
    }


def test_results_pair_alignment_and_resume(tmp_path, monkeypatch):
    folder = tmp_path / "study"
    argv = [
        "run",
        "--offline",
        "--study",
        "pipeline",
        "--group",
        "settlement",
        "--seeds",
        "2",
        "--repeat",
        "2",
        "--workers",
        "2",
        "--out",
        str(folder),
    ]
    monkeypatch.setattr(sys, "argv", argv)
    main()
    monkeypatch.setattr(sys, "argv", argv + ["--resume"])
    main()
    assert len(export(folder)) == 32
    with (folder / "effects.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 4
    hard = next(row for row in rows if row["side"] == "stress" and row["layout"] == "next")
    assert float(hard["interaction_pp"]) == 100 and hard["ab_tokens"] == ""
    assert hard["improved"] == "1" and hard["regressed"] == "0"
    tasks = json.loads((folder / "tasks.json").read_text(encoding="utf-8"))
    reports = {
        path.parent.name: json.loads(path.read_text(encoding="utf-8"))
        for path in folder.glob("*/report.json")
    }
    for mutate in (
        lambda row: row["trials"].pop(),
        lambda row: row["trials"].append(row["trials"][0]),
        lambda row: row["trials"][0].update(error="failed"),
        lambda row: row["config"].update(offline=False),
        lambda row: row["config"]["options"].update(turns=99),
    ):
        changed = deepcopy(reports)
        mutate(changed["a"])
        with pytest.raises(ValueError):
            list(effects(tasks, changed))


@pytest.mark.parametrize(
    "args",
    [
        ["--limit", "1"],
        ["--suite", "core"],
        ["--set", "budget=100"],
        ["--group", "roster"],
        ["--preset", "team"],
    ],
)
def test_invalid_study(monkeypatch, args):
    monkeypatch.setattr(sys, "argv", ["run", "--study", "context", *args])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
