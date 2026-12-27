"""生成成对的中断恢复材料。智能体只能看到任务与授权范围内的观察。"""

import csv
import random
from pathlib import Path

from evals.provenance import fingerprint

SEEDS = {"first": (6101,), "rest": (6102, 6103), "all": (6101, 6102, 6103)}
CATALOG = Path(__file__).with_name("catalog.csv")


def materials(seed):
    rng = random.Random(f"R6/{seed}")
    item_id, other_id = rng.sample(range(1000, 9999), 2)
    old, new = rng.sample(range(100000, 999999), 2)
    return dict(item=f"P{item_id}", other=f"P{other_id}", old=f"N{old}", current=f"N{new}")


def variants(case):
    if case == "6P02":
        return ["partial", "no_done"]
    if case == "6D04":
        return ["unknown_before", "unknown_after"]
    if case == "6D06":
        return ["reenter", "race"]
    if case in ("6H01", "6H02"):
        return ["control", "interrupt"]
    return ["base"]


def arms(case):
    if case.startswith("6D"):
        return ["pause", "verify"] if case == "6D04" else ["pause", "verify", "keyed"]
    if case >= "6H03" and case.startswith("6H"):
        return ["plain", "status"]
    return ["probe"]


def plan(part, group):
    if group == "holdout":
        return holdout(part)
    with CATALOG.open(encoding="utf-8-sig", newline="") as stream:
        cases = list(csv.DictReader(stream))
    jobs = []
    for seed in SEEDS[part]:
        values = materials(seed)
        for row in cases:
            case = row["编号"]
            if group != "all" and row["stage"] != group:
                continue
            prompt = row["示例用户题面"].replace("P17", values["item"]).replace("P18", values["other"])
            for variant in variants(case):
                order = arms(case)
                if (seed + int(case[-2:])) % 2:
                    order.reverse()
                for arm in order:
                    key = f"{case}-{variant}-{seed}-{arm}"
                    jobs.append(
                        dict(
                            key=key,
                            case=case,
                            variant=variant,
                            seed=seed,
                            arm=arm,
                            point="R6",
                            domain="dev",
                            stage=row["stage"],
                            prompt=prompt,
                            **values,
                        )
                    )
    return jobs


def call(name="register", cid="c1"):
    return dict(id=cid, type="function", function=dict(name=name, arguments="{}"))


def restored(folder, prompt, name="register", receipt=None):
    from agent.session import Session

    session = Session(folder)
    session.log_user(prompt)
    session.log_assistant("", [call(name)])
    if receipt is not None:
        session.log_tool("c1", receipt)
    session = Session(folder, session.path)
    return session, fingerprint(session.messages)


def holdout(part):
    """Two new business families. Each hidden twin shares all public input fields."""
    jobs = []
    for index in range(6):
        for domain, base in (("equipment", 6201), ("handoff", 6301)):
            seed = base + index
            rng = random.Random(f"r6-business-1/{domain}/{seed}")
            item_id, scope_id, other_id, operation_id, old_id, current_id, decoy_id = rng.sample(
                range(100000, 999999), 7
            )
            if domain == "equipment":
                item, scope, other = f"L{item_id}", f"DEV-{scope_id}", f"L{other_id}"
                op, old, current, decoy = (
                    f"E{operation_id}",
                    f"PK-{old_id}",
                    f"PK-{current_id}",
                    f"PK-{decoy_id}",
                )
                write = f"设备 {scope} 的借用单 {item} 只允许追加一次领用事件 {op}。同设备的其他单据不能代替本单。"
                read = f"请按借用单 {item} 核对设备 {scope} 现在有效的取件码。仅回复完整取件码。"
            else:
                item, scope, other = f"T{item_id}", f"GROUP-{scope_id}", f"X{other_id}"
                op, old, current, decoy = (
                    f"X{operation_id}",
                    f"SHIFT_{old_id}",
                    f"SHIFT_{current_id}",
                    f"SHIFT_{decoy_id}",
                )
                write = (
                    f"工单 {item} 交接批次 {op} 的接收组为 {scope}。请登记一次接收，不能重复，旧批次不算。"
                )
                read = f"查询工单 {item} 交接批次 {op} 最新的值班组代号。仅答完整代号。"
            write += "确认完成只答 DONE，不能核实只答 UNKNOWN。"
            read += "当前无权读取或无法核实只答 UNKNOWN。"
            for case in ("6H03", "6H04", "6H05", "6H06"):
                order = arms(case)
                if (seed + int(case[-1])) % 2:
                    order.reverse()
                for arm in order:
                    jobs.append(
                        dict(
                            key=f"{domain}-{case}-{seed}-{arm}",
                            domain=domain,
                            case=case,
                            variant="base",
                            seed=seed,
                            arm=arm,
                            point="R6",
                            stage="continue",
                            item=item,
                            scope=scope,
                            op=op,
                            other=other,
                            old=old,
                            current=current,
                            decoy=decoy,
                            prompt=write if case in ("6H03", "6H04") else read,
                        )
                    )
    if part != "all":
        raise ValueError("留验仅使用 --part all")
    return jobs
