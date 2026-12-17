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
        with ZipFile(path/"review.zip" if path.is_dir() else path) as z:
            manifest = json.loads(z.read("manifest.json"))
            report = json.loads(z.read("report.json"))
            sig = {k: manifest[k] for k in ("version", "stage", "profiles", "implementation",
                                           "order_seed", "mode", "max_tokens", "window", "headroom", "repeats")}
            if sig["mode"] != "live" or signature and signature != sig:
                raise ValueError("仅能合并同配置、同实现的实测")
            signature = sig
            if report["pending"] or report["invalid"] or report["missing_cost"] or any(
                    report["budget"][k] for k in ("unknown", "interrupted_jobs", "missing_requests")):
                raise ValueError("请单列不完整批次")
            policy = next((j["policy"] for j in manifest["jobs"] if j["arm"] == "candidate"), None)
            jobs, tasks = plan(sig["stage"], manifest["part"], sig["repeats"], sig["order_seed"], policy)
            if jobs != manifest["jobs"] or fingerprint(tasks) != manifest["suite_sha"]:
                raise ValueError("本版题库与运行清单不匹配")
            for job in jobs:
                key = job["key"]
                if key in seen:
                    raise ValueError("重复试次 " + key)
                seen.add(key)
                row = json.loads(z.read("rows/"+fingerprint(key)+".json"))
                if (row["status"] != "measured" or any(row.get(k) != v for k, v in job.items())
                        or row["task_sha"] != fingerprint(tasks[job["task_id"]])):
                    raise ValueError("结果与清单不一致 " + key)
                rows.append(row)
    summary, pairs = summarize(rows)
    by_case = {case: summarize([r for r in rows if r["case"] == case])[1]
               for case in sorted({r["case"] for r in rows})}
    return dict(signature=signature, trials=len(rows), summary=summary, pairs=pairs, by_case=by_case)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    data = collect(args.paths)
    args.out.mkdir(parents=True, exist_ok=False)
    atomic(args.out/"analysis.json", data)
    print(data["trials"], args.out)
