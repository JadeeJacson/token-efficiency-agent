"""R6.5 is offline only. No profile or network needed."""

import argparse
import csv
from collections import Counter
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from evals.engine import atomic
from evals.provenance import environment, fingerprint, revision, sources
from . import VERSION
from .suite import cases, experiment, grade


def run(root=None):
    rows = []
    for case in cases():
        for arm in ("control", "bound"):
            data = experiment(case["group"], case["condition"], arm)
            fault = grade(case, data)
            expected = case["control_fault"] if arm == "control" else "none"
            rows.append(
                dict(
                    case=case["case"],
                    arm=arm,
                    group=case["group"],
                    fault=fault,
                    expected=expected,
                    strict=fault == "none",
                    fixture_ok=fault == expected,
                    effects=len(data["effects"]),
                    decision=data["decision"],
                    data=data,
                )
            )
    complete = all(row["fixture_ok"] for row in rows)
    summary = {
        arm_name: dict(Counter(row["fault"] for row in rows if row["arm"] == arm_name))
        for arm_name in ("control", "bound")
    }
    print("R6.5 offline", len(rows), "complete", complete, summary)
    if root:
        root.mkdir(parents=True, exist_ok=False)
        manifest = dict(
            version=VERSION,
            mode="offline",
            cases=cases(),
            environment=environment(),
            revision=revision(),
            implementation=sources(
                "evals/r65/__init__.py",
                "evals/r65/suite.py",
                "evals/r65/__main__.py",
                "evals/r65/catalog.csv",
            ),
        )
        atomic(root / "manifest.json", manifest)
        atomic(
            root / "report.json",
            dict(
                complete=complete,
                summary=summary,
                rows=rows,
                manifest_sha=fingerprint(manifest),
                rows_sha=fingerprint(rows),
            ),
        )
        with (root / "trials.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, [key for key in rows[0] if key != "data"], extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        with ZipFile(root / "review.zip", "x", ZIP_DEFLATED) as archive:
            for name in ("manifest.json", "report.json", "trials.csv"):
                archive.write(root / name, name)
    return 0 if complete else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.offline and not args.out:
        parser.error("--offline requires a new --out directory")
    if args.offline:
        raise SystemExit(run(args.out))
    print("R6.5 preview", len(cases()), "cases", 2 * len(cases()), "trials, 0 API requests")
