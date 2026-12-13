"""四组同题比较。按模板和输入条件分层，任何缺失都拒绝出差值。"""
import csv
from collections import defaultdict
from statistics import mean

from .paired import CELLS, STUDIES


def validate(tasks, reports):
    config = reports["control"]["config"]
    study = config["study"]
    groups, x, y, _ = STUDIES[study]
    if config["axes"] != [list(x), list(y)]:
        raise ValueError("实验因素定义发生变化")
    ids = [t["id"] for t in tasks]
    if config["ids"] != ids or len(set(ids)) != len(ids):
        raise ValueError("题号与快照不一致")
    expected = {(key, i) for key in ids for i in range(1, config["repeat"]+1)}
    models = set()
    index = {}
    for label, (i, j) in CELLS.items():
        report = reports[label]
        options = {**config["options"], x[0]: x[1+i], y[0]: y[1+j]}
        if report["config"] != dict(config, options=options):
            raise ValueError(f"{label} 的模型、版本或实验配置不匹配")
        rows = report["trials"]
        index[label] = {(r["id"], r["trial"]): r for r in rows}
        if (not report["complete"] or len(rows) != len(expected) or index[label].keys() != expected
                or any(r["error"] or r["status"] != ("pass" if r["passed"] else "fail") for r in rows)):
            raise ValueError(f"{label} 存在重复、缺失或错误尝试，请检查并续跑")
        for row in rows:
            models.update(row["returned_models"])
    if len(models) > 1:
        raise ValueError("实际返回的模型标识不一致")
    pairs = defaultdict(dict)
    for t in tasks:
        if t["study"] != study or t["group"] not in groups or t["side"] in pairs[t["pair"]]:
            raise ValueError("重复或不匹配的配对题")
        pairs[t["pair"]][t["side"]] = t
    for pair in pairs.values():
        if set(pair) != {"clean", "stress"} or any(
                pair["clean"].get(k) != pair["stress"].get(k)
                for k in ("prompt", "answer", "outputs", "group", "split", "layout_case")):
            raise ValueError("配对不完整或目标不一致")
    return config, index, pairs


def effects(tasks, reports):
    cfg, index, pairs = validate(tasks, reports)
    strata = defaultdict(list)
    for pair in pairs.values():
        task = pair["clean"]
        strata[task["group"], task.get("layout_case", "all")].append(pair)

    def rate(label, task):
        return mean(index[label][task["id"], n]["passed"] for n in range(1, cfg["repeat"]+1))

    def pp(value):
        return round(100 * value, 3)

    for (group, layout), items in strata.items():
        for side in ("clean", "stress"):
            row = dict(study=cfg["study"], group=group, layout=layout, side=side,
                       offline=cfg["offline"], model=cfg["model"], pairs=len(items), repeat=cfg["repeat"])
            scores = {}
            for label in CELLS:
                scores[label] = [rate(label, p[side]) for p in items]
                rows = [index[label][p[side]["id"], n] for p in items for n in range(1, cfg["repeat"]+1)]
                tokens = [r["tokens"]["total"] for r in rows]
                row[label+"_pct"] = pp(mean(scores[label]))
                row[label+"_turns"] = round(mean(r["turns"] for r in rows), 3)
                row[label+"_tokens"] = round(mean(tokens), 2) if None not in tokens else None
                if side == "stress":
                    row[label+"_drop_pp"] = pp(mean(rate(label, p["clean"]) - rate(label, p[side])
                                                      for p in items))
            c, a, b, ab = (mean(scores[k]) for k in CELLS)
            changes = [v-u for u, v in zip(scores["control"], scores["ab"])]
            row.update(a_vs_control_pp=pp(a-c), b_vs_control_pp=pp(b-c), ab_vs_control_pp=pp(ab-c),
                       interaction_pp=pp(ab-a-b+c), improved=sum(d > 0 for d in changes),
                       regressed=sum(d < 0 for d in changes))
            yield row


def write_effects(root, tasks, reports):
    rows = list(effects(tasks, reports))
    path = root / "effects.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "'"+v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v
                             for k, v in row.items()})
            if row["side"] == "stress":
                print(row["group"], row["layout"], "挑战侧通过率 (%)",
                      " ".join(f"{k}={row[k+'_pct']:g}" for k in CELLS),
                      f"交互项 {row['interaction_pp']:+g} 个百分点")
    print(path)
