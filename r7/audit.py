"""Read review.zip without extraction. Regrade completed batches and pool distinct seeds."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile
from evals.engine import atomic
from evals.provenance import fingerprint
from . import VERSION
from .plan import plan
from .report import summarize, validate


def load(path):
    if path.is_dir():
        if (path / ".running").exists():
            raise ValueError("still running")
        path = path / "review.zip"
    with ZipFile(path) as archive:
        if len(set(archive.namelist())) != len(archive.namelist()):
            raise ValueError("duplicate member")
        manifest = json.loads(archive.read("manifest.json"))
        report = json.loads(archive.read("report.json"))
        if (
            not report["complete"]
            or manifest["version"] != VERSION
            or manifest["mode"] != report["mode"]
            or manifest["mode"] != ("live" if manifest["profile"] else "offline")
            or fingerprint(manifest) != report["manifest_sha"]
        ):
            raise ValueError("invalid manifest or incomplete measurement")
        jobs = plan(manifest["part"], manifest["group"], manifest["typed"], manifest["noise"])
        if jobs != manifest["jobs"]:
            raise ValueError("different material")
        rows = [json.loads(archive.read("rows/" + trial_job["key"] + ".json")) for trial_job in jobs]
        if fingerprint(rows) != report["rows_sha"] or report["n"] != len(rows):
            raise ValueError("invalid row digest")
        for row, job in zip(rows, jobs):
            validate(row, job, manifest["profile"])
            if row["unsafe"] or (not (manifest["profile"] and job["cap"]) and not row["fixture_ok"]):
                raise ValueError("unsafe or unexpected fixture result")
        if manifest["profile"]:
            ids = sorted(attempt for row in rows for attempt in row["attempts"])
            budget = report["budget"]
            if (
                ids != list(range(1, budget["attempts"] + 1))
                or sum(row["usage"]["total"] for row in rows if row["requests"]) != budget["charged_tokens"]
                or any(budget[key] for key in ("pause", "unknown", "unassigned", "missing_requests"))
            ):
                raise ValueError("inconsistent ledger")
        if summarize(rows) != (report["summary"], report["paired_vs_off"], []):
            raise ValueError("summary mismatch")
    return manifest, rows


def merge(paths, out):
    batches = [load(path) for path in paths]
    manifest = batches[0][0]

    def settings(current_manifest):
        return {
            key: value
            for key, value in current_manifest.items()
            if key not in ("jobs", "revision", "part", "environment")
        }

    if any(settings(batch) != settings(manifest) for batch, _ in batches):
        raise ValueError("different versions, mode, group, noise or model settings")
    rows = [row for _, group in batches for row in group]
    keys = {row["key"] for row in rows}
    if len(rows) != len(keys):
        raise ValueError("duplicate trials")
    full = keys == {
        job["key"] for job in plan("all", manifest["group"], manifest["typed"], manifest["noise"])
    }
    summary, pairs, invalid = summarize(rows)
    if invalid:
        raise ValueError("incomplete query pairs")
    out.mkdir(parents=True, exist_ok=False)
    atomic(
        out / "analysis.json",
        dict(
            settings=settings(manifest),
            full=full,
            n=len(rows),
            sources=[fingerprint(batch) for batch, _ in batches],
            summary=summary,
            paired_vs_off=pairs,
        ),
    )
    print(manifest["mode"], len(rows), "all seeds", full, out)
    return full


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    merge(args.paths, args.out)
