"""从已保存的终态复核判分，导出长表。无需网络和 Key。"""
import argparse
import csv
import json
from evals import provenance as pv
from pathlib import Path

from evals.review import read_artifact
from .cases import digest, assess
from .effects import write_effects
from .paired import CELLS


def export(root):
    tasks = json.loads(read_artifact(root, "tasks.json"))
    index = {t["id"]: t for t in tasks}
    rows, differences = [], []
    studies = {}
    for path in sorted(root.glob("*/report.json")):
        report = json.loads(path.read_text(encoding="utf-8"))
        cfg = report["config"]
        if cfg.get("study"):
            studies[path.parent.name] = report
        if digest(tasks) != cfg["suite_sha"]:
            raise ValueError("任务快照不匹配")
        for item in report["trials"]:
            task = index[item["id"]]
            outcome = json.loads(read_artifact(path.parent, item["outcome"]))
            new = assess(task, outcome) if not item["error"] else {}
            changed = bool(new) and (new != item["checks"] or all(new.values()) != item["passed"])
            if changed:
                differences.append((path.parent.name, item["id"], item["trial"]))
            row = dict(arm=path.parent.name, offline=cfg["offline"], model=cfg["model"],
                       complete=report["complete"], repeat=cfg["repeat"],
                       regraded=all(new.values()) if new else None, changed=changed,
                       failures=" ".join(k for k,v in item["checks"].items() if not v))
            row.update(pv.flat_versions(cfg))
            row.update(pv.trial_columns(item, path.parent.name + "/"))
            row.update({"option_" + k: v for k, v in cfg["options"].items()})
            row.update({k:item.get(k) for k in ("id","group","family","layer","difficulty",
                                             "suite_version","trial","status","stop","ms","turns",
                                             "main_turns","summary_calls","tools","child_calls",
                                             "denied","truncated","warnings","repeated_turns")})
            row.update({"policy_"+k:v for k,v in item.get("policy", {}).items()})
            row.update({f"role_{role}_{k}":v for role, values in item.get("role_tokens", {}).items()
                        for k,v in values.items()})
            row.update({"dimension_"+k:v for k,v in (item.get("dimensions") or {}).items()})
            if "pair" in task:
                row.update({k: task[k] for k in ("study", "pair", "side", "condition", "split")})
                row["layout_case"] = task.get("layout_case", "all")
                row.update({k: " ".join(outcome.get(k, [])) for k in ("read_ok", "read_failed")})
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
    if studies:
        if differences:
            raise ValueError("复核发现判分变化，请检查 trials.csv 后再分析")
        if set(studies) == set(CELLS):
            write_effects(root, tasks, studies)
        else:
            print("四组配置未齐，只导出逐题明细。")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    export(parser.parse_args().folder)
