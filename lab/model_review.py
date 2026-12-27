"""离线补价并重算，或严格对齐实时与 Batch 的相同请求。"""

import argparse
from pathlib import Path

from evals.provenance import check_versions
from .cases import digest
from .model_score import contrast, report
from .models import load
from .run import atomic


def read(root):
    manifest = load(root / "manifest.json")
    if digest(load(root / "tasks.json")) != manifest["suite"]:
        raise ValueError("任务快照不一致")
    rows = [load(stream) for stream in (root / "results").glob("*.json")]
    if len(rows) != len(manifest["jobs"]) or any(row["error"] for row in rows):
        raise ValueError("请先补齐有效结果")
    return manifest, rows


def compare(live, batch):
    live_config, live_rows = read(live)
    batch_config, batch_rows = read(batch)
    if (live_config["mode"], batch_config["mode"]) != ("live", "batch") or live_config["study"] == "agent":
        raise ValueError("需要相同单轮实验的实时与 Batch 目录")
    for key in ("study", "implementation", "suite", "jobs", "arms", "maximum"):
        if live_config[key] != batch_config[key]:
            raise ValueError(key + " 不一致")
    check_versions(live_config, batch_config)

    def fingerprints(rows):
        return {row["uid"]: [call["request_sha"] for call in row["calls"]] for row in rows}

    if fingerprints(live_rows) != fingerprints(batch_rows):
        raise ValueError("请求参数或内容不一致")
    data = {}
    for label in live_config["arms"]:
        left = [row for row in live_rows if row["arm"] == label]
        right = [row for row in batch_rows if row["arm"] == label]
        data[label] = contrast(left, right, live_config["blocks"])
        print(label, "Batch 减实时", data[label])
    atomic(batch / "batch-vs-live.json", data)
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    opt = parser.add_mutually_exclusive_group(required=True)
    opt.add_argument("--prices", type=Path)
    opt.add_argument("--batch", type=Path)
    args = parser.parse_args()
    if args.batch:
        compare(args.root, args.batch)
    else:
        report(args.root, *read(args.root), load(args.prices))
