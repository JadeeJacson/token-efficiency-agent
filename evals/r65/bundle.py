"""Combine selected R6 dev.2 reviews and one R6.5 review. Never traverse a run directory."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from evals.provenance import fingerprint
from r6.audit import load_batch, settings
from . import VERSION
from .suite import cases, grade


def bundle(paths, out):
    parts = {}
    spec = None
    keys = set()
    for path in paths:
        if path.is_dir():
            if (path / ".running").exists():
                raise ValueError("still running")
            path = path / "review.zip"
        with ZipFile(path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            allowed = {"manifest.json", "report.json", "trials.csv"}
            if manifest["version"] == VERSION:
                title = "r65"
                report = json.loads(archive.read("report.json"))
                if (
                    manifest["cases"] != cases()
                    or not report["complete"]
                    or report["manifest_sha"] != fingerprint(manifest)
                    or report["rows_sha"] != fingerprint(report["rows"])
                    or [(record["case"], record["arm"]) for record in report["rows"]]
                    != [(case["case"], arm) for case in cases() for arm in ("control", "bound")]
                ):
                    raise ValueError("invalid R6.5 review")
                for row, case in zip(report["rows"], [case_data for case_data in cases() for _ in range(2)]):
                    want = "none" if row["arm"] == "bound" else case["control_fault"]
                    if grade(case, row["data"]) != want or row["fault"] != want:
                        raise ValueError("R6.5 grading mismatch")
            else:
                manifest, rows = load_batch(path)
                if spec is not None and settings(manifest) != spec:
                    raise ValueError("incompatible R6 batches")
                spec = settings(manifest)
                title = "r6-" + manifest["group"] + "-" + manifest["part"]
                for row in rows:
                    if row["key"] in keys:
                        raise ValueError("duplicate trial")
                    keys.add(row["key"])
                    allowed.add("rows/" + row["key"] + ".json")
            if title in parts or sorted(archive.namelist()) != sorted(allowed):
                raise ValueError("unexpected archive contents or duplicate batch")
            parts[title] = path
    if "r65" not in parts:
        raise ValueError("missing R6.5 review")
    out.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(out, "x", ZIP_DEFLATED) as target:
        for name, path in parts.items():
            target.write(path, name + ".zip")
    print(out, sorted(parts))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    bundle(args.paths, args.out)
