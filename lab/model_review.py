"""离线补价并重算，或严格对齐实时与 Batch 的相同请求。"""
import argparse
from pathlib import Path

from evals.provenance import check_versions
from .cases import digest
from .model_score import contrast, report
from .models import load
from .run import atomic


def read(root):
    manifest = load(root/"manifest.json")
    if digest(load(root/"tasks.json")) != manifest["suite"]:
        raise ValueError("任务快照不一致")
    rows = [load(f) for f in (root/"results").glob("*.json")]
    if len(rows) != len(manifest["jobs"]) or any(r["error"] for r in rows):
        raise ValueError("请先补齐有效结果")
    return manifest, rows


def compare(live, batch):
    a, x = read(live)
    b, y = read(batch)
    if (a["mode"], b["mode"]) != ("live", "batch") or a["study"] == "agent":
        raise ValueError("需要相同单轮实验的实时与 Batch 目录")
    for k in ("study", "implementation", "suite", "jobs", "arms", "maximum"):
        if a[k] != b[k]:
            raise ValueError(k+" 不一致")
    check_versions(a, b)
    def fingerprints(rows):
        return {r["uid"]: [c["request_sha"] for c in r["calls"]] for r in rows}
    if fingerprints(x) != fingerprints(y):
        raise ValueError("请求参数或内容不一致")
    data = {}
    for label in a["arms"]:
        left = [r for r in x if r["arm"] == label]
        right = [r for r in y if r["arm"] == label]
        data[label] = contrast(left, right, a["blocks"])
        print(label, "Batch 减实时", data[label])
    atomic(batch/"batch-vs-live.json", data)
    return data


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    opt = p.add_mutually_exclusive_group(required=True)
    opt.add_argument("--prices", type=Path)
    opt.add_argument("--batch", type=Path)
    args = p.parse_args()
    if args.batch:
        compare(args.root, args.batch)
    else:
        report(args.root, *read(args.root), load(args.prices))
