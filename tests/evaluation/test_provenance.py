import json
import sys

import pytest

from evals import run, review
from evals.report import compare
from lab import run as lab_run
from lab.results import export


def test_frozen_inputs_and_comparison(tmp_path, monkeypatch):
    left_dir, right_dir = tmp_path / "a", tmp_path / "b"
    for folder in (left_dir, right_dir):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "run",
                "--offline",
                "--out",
                str(folder),
                "--experiment",
                "first",
                "--tag",
                "win",
                "--tag",
                "v03",
            ],
        )
        run.main()
    data = json.loads((right_dir / "report.json").read_text(encoding="utf-8"))
    assert data["config"]["tags"] == ["win", "v03"]
    assert any("read[ok]" in row["execution_path"] for row in data["trials"])
    assert compare(left_dir, right_dir) == {}
    monkeypatch.setattr(sys, "argv", ["review", str(left_dir), "--regrade"])
    review.main()
    for field in ("grader_version", "dataset_version", "grading_sha", "schema_version"):
        old = data["config"][field]
        data["config"][field] = "other"
        (right_dir / "report.json").write_text(json.dumps(data), encoding="utf-8")
        with pytest.raises(ValueError, match=field):
            compare(left_dir, right_dir)
        data["config"][field] = old
    data["config"]["max_turns"] += 1
    (right_dir / "report.json").write_text(json.dumps(data), encoding="utf-8")
    assert compare(left_dir, right_dir, ["max_turns"]) == {}
    with pytest.raises(ValueError, match="vary"):
        compare(left_dir, right_dir, ["model"])
    row = data["trials"][0]
    row["checks"]["answer_format"] = None
    row["passed"] = False
    (right_dir / "report.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="不适用"):
        compare(left_dir, right_dir)
    row["passed"] = True
    data["trials"][1] = data["trials"][0]
    (right_dir / "report.json").write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError, match="trial"):
        compare(left_dir, right_dir)


def test_lab_manifest_and_resume(tmp_path, monkeypatch):
    root = tmp_path / "lab"
    args = ["run", "--out", str(root), "--offline", "--seeds", "1", "--group", "patch", "--order-seed", "7"]
    monkeypatch.setattr(sys, "argv", args)
    lab_run.main()
    plan = root / "manifest.json"
    saved = plan.read_bytes()
    rows = export(root)
    assert rows[0]["order_seed"] == 7 and (root / rows[0]["trace"]).is_file()
    monkeypatch.setattr(sys, "argv", args + ["--resume"])
    lab_run.main()
    monkeypatch.setattr(sys, "argv", args + ["--resume", "--grader-version", "v2"])
    with pytest.raises(SystemExit):
        lab_run.main()
    assert saved == plan.read_bytes()


def test_only_edit_changes(tmp_path, monkeypatch):
    root = tmp_path / "edit"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run",
            "--offline",
            "--matrix",
            "lab/first.toml",
            "--only",
            "control",
            "patch",
            "--group",
            "patch",
            "--seeds",
            "4",
            "--order-seed",
            "42",
            "--experiment",
            "edit",
            "--tag",
            "win",
            "--dataset-version",
            "v1",
            "--grader-version",
            "v1",
            "--out",
            str(root),
        ],
    )
    lab_run.main()
    assert len(export(root)) == 8
    monkeypatch.setattr(
        sys,
        "argv",
        ["run", "--compare", str(root / "control"), str(root / "patch"), "--vary", "options.edit"],
    )
    run.main()
