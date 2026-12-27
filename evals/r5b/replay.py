"""Replay first-stop decisions only. Do not synthesize subsequent model responses."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from evals.engine import atomic
from evals.provenance import fingerprint
from .hooks import End, stop
from .suite import ARMS


def replay(row):
    if row["first_state"] is None:
        return None
    state = End(**row["first_state"])
    decisions = {}
    for mode in ARMS["stop"]:
        reason, hint = stop(mode, state)
        decisions[mode] = dict(reason=reason, remind=bool(hint and state.remaining >= 2))
    return decisions


def compare(path):
    with ZipFile(path / "review.zip" if path.is_dir() else path) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        records = {}
        for job in manifest["jobs"]:
            name = "rows/" + fingerprint(job["key"]) + ".json"
            if name not in archive.namelist():
                continue
            row = json.loads(archive.read(name))
            if row["key"] != job["key"]:
                raise ValueError("试次不匹配")
            if row["status"] in ("measured", "replayed"):
                records[row["key"]] = replay(row)
    return dict(mode=manifest["mode"], planned=len(manifest["jobs"]), decisions=records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    data = compare(args.source)
    args.out.mkdir(parents=True, exist_ok=False)
    atomic(args.out / "decisions.json", data)
    print(len(data["decisions"]), "/", data["planned"], args.out)
