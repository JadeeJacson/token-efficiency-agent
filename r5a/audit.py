"""Combine disjoint runs from directories or review.zip, rejecting drift and duplicates."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import statistics
from zipfile import ZipFile

from evals.engine import atomic
from evals.provenance import fingerprint
from .measure import summarize


def collect(paths):
    signature, rows, keys = None, [], set()
    for path in paths:
        with ZipFile(path/"review.zip" if path.is_dir() else path) as z:
            manifest = json.loads(z.read("manifest.json"))
            report = json.loads(z.read("report.json"))
            sig = {k: manifest[k] for k in ("version", "stage", "profile", "implementation", "policy",
                   "order_seed", "mode", "encoder", "max_tokens", "window", "headroom", "repeats")}
            if sig["mode"] != "live" or signature and signature != sig:
                raise ValueError("仅可合并同实现、同模型配置、同策略和同阶段的实测")
            signature = sig
            if report["pending"] or report["invalid"] or report["missing_cost"] or any(
                    report["budget"][k] for k in ("unknown", "interrupted_jobs", "missing_requests")):
                raise ValueError(f"请单列未完成、用量未知或被中断的批次 {path}")
            for job in manifest["jobs"]:
                key = job["key"]
                if key in keys:
                    raise ValueError("重复试次 " + key)
                keys.add(key)
                row = json.loads(z.read("rows/"+fingerprint(key)+".json"))
                if row["status"] != "measured" or any(row.get(k) != v for k, v in job.items()):
                    raise ValueError("结果与清单不一致 " + key)
                rows.append(row)
    summary, pairs = summarize(rows)
    by_key = {r["key"]: r for r in rows}
    groups = defaultdict(list)
    for pair in pairs:
        row, base = (by_key[pair[k]] for k in ("key", "base"))
        if row["task_sha"] != base["task_sha"]:
            raise ValueError("题目不匹配")
        groups[row["case"], row["arm"], pair["reference"]].append((row, base, pair))
    contrasts = []
    for (case, arm, reference), items in sorted(groups.items()):
        delta = [p["quality_delta"] for _, _, p in items]
        c, b = [sum(t[i]["cost"] for t in items) for i in (0, 1)]
        diffs = [r["ms"]-base["ms"] for r, base, _ in items]
        contrasts.append(dict(case=case, arm=arm, reference=reference, pairs=len(items), seeds=len({r["seed"] for r, _, _ in items}),
                              both_warm=sum(p["both_warm"] for _, _, p in items),
                              wins=delta.count(1), losses=delta.count(-1),
                              delta_pp=100*statistics.mean(delta), median_delta_ms=statistics.median(diffs),
                              saved_pct=100*(1-c/b) if b else None))
    return dict(signature=signature, trials=len(rows), summary=summary, pairs=pairs, contrasts=contrasts)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    data = collect(args.paths)
    args.out.mkdir(parents=True, exist_ok=False)
    atomic(args.out/"analysis.json", data)
    print("trials", data["trials"], "pairs", len(data["pairs"]), args.out)

