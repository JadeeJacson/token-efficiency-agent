"""从已保存的终态复核判分，导出长表。无需网络和 Key。"""
import argparse
import csv
import json
from pathlib import Path

from evals.review import read_artifact
from .cases import digest, assess


def export(root):
    tasks = json.loads(read_artifact(root, "tasks.json"))
    index = {t["id"]: t for t in tasks}
    rows, differences = [], []
    for path in sorted(root.glob("*/report.json")):
        report = json.loads(path.read_text(encoding="utf-8"))
        cfg = report["config"]
        if digest(tasks) != cfg["suite_sha"]:
            raise ValueError("任务快照不匹配")
        for item in report["trials"]:
            task = index[item["id"]]
            outcome = json.loads(read_artifact(path.parent, item["outcome"]))
            new = assess(task, outcome) if not item["error"] else {}
            changed = bool(new) and new != item["checks"]
            if changed:
                differences.append((path.parent.name, item["id"], item["trial"]))
            row = dict(arm=path.parent.name, offline=cfg["offline"], model=cfg["model"],
                       complete=report["complete"], repeat=cfg["repeat"],
                       regraded=all(new.values()) if new else None, changed=changed,
                       failures=" ".join(k for k,v in item["checks"].items() if not v))
            row.update({k:item[k] for k in ("id","group","trial","status","stop","ms","turns",
                                             "tools","child_calls","denied","truncated","warnings","repeated_turns")})
            row.update({"tokens_"+k:v for k,v in item["tokens"].items()})
            row.update({"hit_"+k:v for k,v in item["hits"].items()})
            rows.append(row)
    if not rows:
        raise ValueError("还没有已完成尝试")
    columns = list(dict.fromkeys(key for row in rows for key in row))
    with (root/"trials.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=columns)
        writer.writeheader()
        for row in rows:
            writer.writerow({k:"'"+v if isinstance(v,str) and v.startswith(("=", "+", "-", "@")) else v
                             for k,v in row.items()})
    print(root/"trials.csv", "尝试", len(rows), "运行错误", sum(r["status"]=="error" for r in rows),
          "复核判分项变化", len(differences), differences[:10])
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    export(parser.parse_args().folder)
