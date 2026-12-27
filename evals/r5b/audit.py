"""Recompute live summaries from disjoint first/rest archives."""

import argparse
import json
from pathlib import Path
from zipfile import ZipFile

from evals.engine import atomic
from evals.provenance import fingerprint
from .measure import summarize
from .suite import plan


def collect(paths):
    signature, rows, seen = None, [], set()
    for path in paths:
        with ZipFile(path / "review.zip" if path.is_dir() else path) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            report = json.loads(archive.read("report.json"))
            sig = {
                field: manifest[field]
                for field in (
                    "version",
                    "stage",
                    "profiles",
                    "implementation",
                    "order_seed",
                    "mode",
                    "max_tokens",
                    "window",
                    "headroom",
                    "repeats",
                )
            }
            if sig["mode"] != "live" or signature and signature != sig:
                raise ValueError("仅能合并同配置、同实现的实测")
            signature = sig
            if (
                report["pending"]
                or report["invalid"]
                or report["missing_cost"]
                or any(
                    report["budget"][field] for field in ("unknown", "interrupted_jobs", "missing_requests")
                )
            ):
                raise ValueError("请单列不完整批次")
            policy = next(
                (trial_job["policy"] for trial_job in manifest["jobs"] if trial_job["arm"] == "candidate"),
                None,
            )
            jobs, tasks = plan(sig["stage"], manifest["part"], sig["repeats"], sig["order_seed"], policy)
            if jobs != manifest["jobs"] or fingerprint(tasks) != manifest["suite_sha"]:
                raise ValueError("本版题库与运行清单不匹配")
            for job in jobs:
                key = job["key"]
                if key in seen:
                    raise ValueError("重复试次 " + key)
                seen.add(key)
                row = json.loads(archive.read("rows/" + fingerprint(key) + ".json"))
                if (
                    row["status"] != "measured"
                    or any(row.get(field) != value for field, value in job.items())
                    or row["task_sha"] != fingerprint(tasks[job["task_id"]])
                ):
                    raise ValueError("结果与清单不一致 " + key)
                rows.append(row)
    summary, pairs = summarize(rows)
    by_case = {
        case: summarize([record for record in rows if record["case"] == case])[1]
        for case in sorted({record["case"] for record in rows})
    }
    return dict(signature=signature, trials=len(rows), summary=summary, pairs=pairs, by_case=by_case)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    data = collect(args.paths)
    args.out.mkdir(parents=True, exist_ok=False)
    atomic(args.out / "analysis.json", data)
    print(data["trials"], args.out)
