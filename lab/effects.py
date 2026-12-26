"""四组同题比较。按模板和输入条件分层，任何缺失都拒绝出差值。"""

import csv
from collections import defaultdict
from statistics import mean

from .paired import CELLS, STUDIES


def validate(tasks, reports):
    config = reports["control"]["config"]
    study = config["study"]
    groups, first_flag, second_flag, _ = STUDIES[study]
    if config["axes"] != [list(first_flag), list(second_flag)]:
        raise ValueError("实验因素定义发生变化")
    ids = [task["id"] for task in tasks]
    if config["ids"] != ids or len(set(ids)) != len(ids):
        raise ValueError("题号与快照不一致")
    expected = {(key, position) for key in ids for position in range(1, config["repeat"] + 1)}
    models = set()
    index = {}
    for label, (position, cell) in CELLS.items():
        report = reports[label]
        options = {
            **config["options"],
            first_flag[0]: first_flag[1 + position],
            second_flag[0]: second_flag[1 + cell],
        }
        if report["config"] != dict(config, options=options):
            raise ValueError(f"{label} 的模型、版本或实验配置不匹配")
        rows = report["trials"]
        index[label] = {(record["id"], record["trial"]): record for record in rows}
        if (
            not report["complete"]
            or len(rows) != len(expected)
            or index[label].keys() != expected
            or any(
                record["error"] or record["status"] != ("pass" if record["passed"] else "fail")
                for record in rows
            )
        ):
            raise ValueError(f"{label} 存在重复、缺失或错误尝试，请检查并续跑")
        for row in rows:
            models.update(row["returned_models"])
    if len(models) > 1:
        raise ValueError("实际返回的模型标识不一致")
    pairs = defaultdict(dict)
    for task in tasks:
        if task["study"] != study or task["group"] not in groups or task["side"] in pairs[task["pair"]]:
            raise ValueError("重复或不匹配的配对题")
        pairs[task["pair"]][task["side"]] = task
    for pair in pairs.values():
        if set(pair) != {"clean", "stress"} or any(
            pair["clean"].get(key) != pair["stress"].get(key)
            for key in ("prompt", "answer", "outputs", "group", "split", "layout_case")
        ):
            raise ValueError("配对不完整或目标不一致")
    return config, index, pairs


def effects(tasks, reports):
    cfg, index, pairs = validate(tasks, reports)
    strata = defaultdict(list)
    for pair in pairs.values():
        task = pair["clean"]
        strata[task["group"], task.get("layout_case", "all")].append(pair)

    def rate(label, task):
        return mean(index[label][task["id"], number]["passed"] for number in range(1, cfg["repeat"] + 1))

    def pp(value):
        return round(100 * value, 3)

    for (group, layout), items in strata.items():
        for side in ("clean", "stress"):
            row = dict(
                study=cfg["study"],
                group=group,
                layout=layout,
                side=side,
                offline=cfg["offline"],
                model=cfg["model"],
                pairs=len(items),
                repeat=cfg["repeat"],
            )
            scores = {}
            for label in CELLS:
                scores[label] = [rate(label, item[side]) for item in items]
                rows = [
                    index[label][item[side]["id"], number]
                    for item in items
                    for number in range(1, cfg["repeat"] + 1)
                ]
                tokens = [record["tokens"]["total"] for record in rows]
                row[label + "_pct"] = pp(mean(scores[label]))
                row[label + "_turns"] = round(mean(record["turns"] for record in rows), 3)
                row[label + "_tokens"] = round(mean(tokens), 2) if None not in tokens else None
                if side == "stress":
                    row[label + "_drop_pp"] = pp(
                        mean(rate(label, item["clean"]) - rate(label, item[side]) for item in items)
                    )
            control_rate, first_rate, second_rate, ab = (mean(scores[cell]) for cell in CELLS)
            changes = [
                combined_score - original_score
                for original_score, combined_score in zip(scores["control"], scores["ab"])
            ]
            row.update(
                a_vs_control_pp=pp(first_rate - control_rate),
                b_vs_control_pp=pp(second_rate - control_rate),
                ab_vs_control_pp=pp(ab - control_rate),
                interaction_pp=pp(ab - first_rate - second_rate + control_rate),
                improved=sum(change > 0 for change in changes),
                regressed=sum(change < 0 for change in changes),
            )
            yield row


def write_effects(root, tasks, reports):
    rows = list(effects(tasks, reports))
    path = root / "effects.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(dict.fromkeys(key for record in rows for key in record))
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    key: "'" + value
                    if isinstance(value, str) and value.startswith(("=", "+", "-", "@"))
                    else value
                    for key, value in row.items()
                }
            )
            if row["side"] == "stress":
                print(
                    row["group"],
                    row["layout"],
                    "挑战侧通过率 (%)",
                    " ".join(f"{cell}={row[cell + '_pct']:g}" for cell in CELLS),
                    f"交互项 {row['interaction_pp']:+g} 个百分点",
                )
    print(path)
