"""按学习顺序导出当前生成器的完整题面和真值，保留原题 ID。"""

import argparse
from collections import defaultdict
import json
from pathlib import Path
from lab.cases import cases


def pages(seeds=1):
    for folder, suite in [
        ("01_core", "core"),
        ("02_probes", "probes"),
        ("03_paired", "paired"),
        ("04_models", "hard"),
        ("05_bridge", "bridge"),
        ("06_v2", "v2"),
    ]:
        groups = defaultdict(list)
        for row in cases(suite, seeds):
            groups["regression" if suite == "bridge" else row["group"]].append(row)
        for index, (name, items) in enumerate(groups.items(), 1):
            yield Path(folder) / f"{index:02}_{name}.json", items


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("eval-runs/local/lessons"))
    parser.add_argument("--seeds", type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.seeds <= 100:
        parser.error("seeds 取 1 到 100")
    for name, items in pages(args.seeds):
        path = args.out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(path, len(items))
