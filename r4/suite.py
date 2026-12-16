"""Build a paired schedule. The catalog pins public inputs and expected outputs together."""
import csv
from dataclasses import asdict, replace
import hashlib
import itertools
from pathlib import Path
import random

from evals.provenance import fingerprint
from evals.scale.cases import Counter, Spec, materialize, specs
from . import VERSION

CATALOG = Path(__file__).with_name("catalog.csv")
BASE = list(specs("r3", True))
STAGES = ("boundary", "orders", "state", "cache", "repo", "joint", "holdout")
SEEDS = (2, 3, 4)
# Initial, explicitly provisional policy for offline tests. Live holdout requires a freeze.
EXAMPLE = {f: dict(limit=3072, mode=m) for f, m in (("log", "preview"), ("code", "indexed"))}


def cells(stage, policy):
    if stage == "boundary":
        for i in (22, 23, 24, 25, 20, 35, 36, 37, 38, 33):
            yield i, BASE[i], "base", ("full", "indexed", "preview"), 10, 3
    elif stage == "orders":
        for i in (46, 47, 48, 49, 54, 55, 56, 57):
            yield i, BASE[i], "base", ("full", "field", "inline"), 10, 3
    elif stage == "state":
        for i in (5, 6, 9, 10):
            yield i, BASE[i], "base", ("full", "state", "mask", "recover"), 10, 3
    elif stage == "cache":
        for n in (3, 16):
            s = replace(BASE[17], variant=f"reuse{n}")
            yield 17 if n == 3 else 100, s, "base", ("full", "late", "cache_aware"), 10, 3
    elif stage == "repo":
        for i, cap in itertools.product((66, 67, 86, 87), (8, 12)):
            yield i, BASE[i], f"t{cap}", ("full", "indexed"), cap, 2
    elif stage == "joint":
        for i, version in itertools.product((68, 69), ("original", "explicit")):
            yield i, BASE[i], version, ("full", "field", "state", "state_field"), 12, 2
    elif stage == "holdout":
        for i, (family, k) in enumerate(itertools.product(("code", "log"), (2, 8)), 101):
            arms = ("full", policy[family]["mode"], "adaptive")
            yield i, Spec(family, k, "distributed", arms, rate=0), "transfer", arms, 10, 1
    else:
        raise ValueError(stage)


def transfer(record, spec, seed, count):
    """New file bodies. Keep the lookup syntax understood by the independent R3 replay."""
    t = record["task"]
    name, = t["files"]
    rng = random.Random(f"transfer/{seed}/{spec.family}")
    code = f"R{rng.randrange(1000000, 9999999)}"
    tag = f"T{rng.randrange(1000000, 9999999)}"
    source = spec.family == "code"
    if source:
        target = f"PROD_ROUTE = '{code}'\n"
        extra = f"PROD_TAG = '{tag}'\n"
        noise = "PROD_ROUTE_FALLBACK = 'R22111'\nPROD_TAG_OLD = 'T31231'\n"
    else:
        target = f"[pipeline] ERROR job=checkout env=prod code={code} attempt=2\n"
        extra = f"[registry] OK job=publish env=prod tag={tag} signed=yes\n"
        noise = "[ci] ERROR job=checkout env=qa code=R22111\n[ci] OK job=publish env=test tag=T31231\n"
    rows = [noise]
    total = count(target + extra + noise)
    while total < spec.k * 1024:
        suffix = hashlib.sha256(f"{seed}/{len(rows)}".encode()).hexdigest()[:9]
        line = (f"EDGE_{len(rows)} = ('{suffix}', {rng.randrange(1000)})\n" if source else
                f"[worker-{len(rows)}] WARN job=build env=qa trace={suffix} region=west\n")
        rows.append(line)
        total += count(line)
    rows.insert(len(rows)//2, extra)
    rows.insert(0 if spec.pos == "head" else len(rows), target)
    raw = "".join(rows)
    t["files"][name] = raw
    from evals.pilot.cases import dump
    t["outputs"]["report.json"] = dump(dict(code=code, tag=tag))
    record["tags"]["evidence"] = [code, tag]
    record["scale"].update(raw_bytes=len(raw.encode()), raw_tokens=count(raw), max_file_tokens=count(raw))


def instances(stage, policy, part="all"):
    seeds = range(101, 113) if stage == "holdout" else SEEDS
    if part != "all":
        if stage != "boundary" or part not in ("first", "rest"):
            raise ValueError("first/rest 仅用于 boundary")
        seeds = seeds[:1] if part == "first" else seeds[1:]
    count = Counter()
    for case, spec, condition, arms, cap, repeats in cells(stage, policy):
        for seed in seeds:
            s = spec
            if stage == "holdout":
                s = replace(spec, pos="head" if (seed + case) % 2 else "tail")
            r = materialize(s, seed, count, stage="r3")
            t = r["task"]
            t["suite_version"] = VERSION
            t["id"] = f"r4-{stage}-{case}-{condition}-s{seed}"
            if condition == "explicit":
                t["prompt"] = ("prod.txt 仅指历史登记，不是可读文件。仅从工作区清单读取订单文件。"
                               + t["prompt"])
            if stage == "holdout":
                t["split"] = "holdout"
                transfer(r, s, seed, count)
            axes = asdict(s)
            for key in ("arms", "family", "pinned"):
                del axes[key]
            horizon = len(t.get("stages", [])) - 1 if "stages" in t else 0
            meta = dict(stage=stage, case=case, condition=condition, seed=seed, point=s.family,
                        task_id=t["id"], **axes, repeats=repeats, turns=cap+horizon,
                        arms="full frozen adaptive" if stage == "holdout" else " ".join(arms),
                        raw_tokens=r["scale"]["raw_tokens"], sha256=fingerprint(r))
            yield meta, r, arms


def catalog():
    return [m for stage in STAGES for m, _, _ in instances(stage, EXAMPLE)]


def plan(stage, policy=None, part="all", order_seed=42, live=False):
    with CATALOG.open(encoding="utf8", newline="") as stream:
        pins = {r["task_id"]: r for r in csv.DictReader(stream)}
    tasks, rounds = {}, {}
    for meta, record, choices in instances(stage, policy or EXAMPLE, part):
        key = meta["task_id"]
        if key in tasks or pins.get(key) != {k: str(v) for k, v in meta.items()}:
            raise ValueError("题库或运行计划与 catalog.csv 不符 " + key)
        tasks[key] = record
        job = {k: v for k, v in meta.items() if k not in ("sha256", "arms", "raw_tokens", "repeats")}
        job["turn_cap"] = job.pop("turns")
        # Matched interventions start with the same permutation for the same material.
        order = list(choices)
        random.Random(f"{order_seed}/{stage}/{meta['case']}/{meta['seed']}").shuffle(order)
        for repeat in range(1, meta["repeats"] + 1):
            block = []
            for slot, arm in enumerate(order):
                aux = len(record["task"].get("history_blocks", [])) if arm in (
                    "state", "state_field", "cache_aware", "late") else 0
                block.append(dict(job, key=f"{key}/{repeat}/{arm}", arm=arm, repeat=repeat,
                                  slot=slot, kind="live" if live else "script", bound=job["turn_cap"] + aux))
            rounds.setdefault(repeat, []).append(block)
            order = order[1:] + order[:1]
    jobs = []
    for repeat, blocks in sorted(rounds.items()):
        random.Random(f"{order_seed}/{stage}/{repeat}").shuffle(blocks)
        jobs.extend(itertools.chain.from_iterable(blocks))
    if not jobs or len({j["key"] for j in jobs}) != len(jobs):
        raise ValueError("任务为空或存在重复试次")
    return jobs, tasks
