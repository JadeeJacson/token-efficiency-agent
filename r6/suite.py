"""Fixed materials. The agent gets the prompt and authorized observations only."""
import csv
import random
from pathlib import Path

from evals.provenance import fingerprint

SEEDS = {"first": (6101,), "rest": (6102, 6103), "all": (6101, 6102, 6103)}
CATALOG = Path(__file__).with_name("catalog.csv")


def materials(seed):
    rng = random.Random(f"R6/{seed}")
    p, q = rng.sample(range(1000, 9999), 2)
    old, new = rng.sample(range(100000, 999999), 2)
    return dict(item=f"P{p}", other=f"P{q}", old=f"N{old}", current=f"N{new}")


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
    with CATALOG.open(encoding="utf-8-sig", newline="") as f:
        cases = list(csv.DictReader(f))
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
                    jobs.append(dict(key=key, case=case, variant=variant, seed=seed, arm=arm,
                                     point="R6", stage=row["stage"], prompt=prompt, **values))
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
