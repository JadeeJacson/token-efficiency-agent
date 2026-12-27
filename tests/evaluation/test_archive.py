import csv
import json
import sys

import pytest

from evals import run
from evals.archive import archive, verify
from lab import run as lab_run
from lab.results import export


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


@pytest.mark.parametrize("lab", [True, False])
def test_archive_roundtrip(tmp_path, monkeypatch, lab):
    source, parent = tmp_path / "run", tmp_path / "exports"
    args = ["run", "--offline", "--out", str(source)]
    if lab:
        args += ["--group", "patch", "--seeds", "1"]
    monkeypatch.setattr(sys, "argv", args)
    (lab_run if lab else run).main()
    if lab:
        export(source)
    (source / "config.toml").write_text("private")
    (source / "unrelated.json").write_text("{}")
    dest = archive(source, "first", parent)
    verify(dest)
    assert not (dest / "config.toml").exists() and not (dest / "unrelated.json").exists()
    rows = read(dest / "index.csv")
    assert len(rows) == (1 if lab else 3)
    for row in rows:
        assert row["execution_path"] and row["schema_version"] == "2"
        for key in ("trace", "outcome", "raw"):
            assert (dest / row[key]).read_bytes() == (source / row[key]).read_bytes()
    for step in read(dest / "steps.csv"):
        lines = (dest / step["file"]).read_text(encoding="utf-8").splitlines()
        assert json.loads(lines[int(step["location"][1:]) - 1])["event"] == step["event"]
    with pytest.raises(FileExistsError):
        archive(source, "first", parent)
    (dest / "index.csv").write_text("")
    with pytest.raises(ValueError):
        verify(dest)


def test_reject_secret_and_unsafe_paths(tmp_path, monkeypatch):
    source, parent = tmp_path / "run", tmp_path / "exports"
    monkeypatch.setattr(sys, "argv", ["run", "--offline", "--out", str(source)])
    run.main()
    path = source / "report.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["key"] = "sk-" + "x" * 24
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="凭据"):
        archive(source, "test", parent)
    del data["key"]
    data["trials"][0]["trace"] = "../other.jsonl"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        archive(source, "test", parent)
    with pytest.raises(ValueError):
        archive(source, "../bad", parent)
    assert not list(parent.iterdir())
