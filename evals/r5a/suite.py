"""Paired material, frozen split, reproducible order, independent transfer seeds."""

import json
import random
from pathlib import Path

from evals.scale.cases import Counter
from .catalog import HOT, METHODS, SIZES, phrase, pool, value

RULES = json.loads((Path(__file__).resolve().parents[1] / "r4/r4-frozen.json").read_text(encoding="utf8"))
COUNT = Counter()
ROUTES = ("rule", "model_rule", "model_free", "hybrid")
LOADS = ("static", "dynamic", "append", "release")
STAGES = ("micro", "route", "discover", "cache", "native", "holdout")
KINDS = ("exact", "alias", "near", "hot", "chain", "reuse", "absent", "none")
EXAMPLE = dict(router="rule", load="append", ranker="bm25", top_k=3)


def validate(policy):
    if (
        not isinstance(policy, dict)
        or set(policy) != set(EXAMPLE)
        or policy["router"] not in ROUTES
        or policy["load"] not in LOADS
        or policy["ranker"] not in METHODS[2:]
        or type(policy["top_k"]) is not int
        or policy["top_k"] not in (1, 3, 5)
    ):
        raise ValueError("检查冻结策略的 router / load / ranker / top_k")
    return policy


def route(path, size):
    rule = RULES["code" if path.endswith(".py") else "log"]
    return "full" if size <= rule["limit"] else rule["mode"]


def material(kind, seed, size, hidden=True, transfer=False):
    # Independently generated distractors. Production evidence at first and middle/last line.
    rng = random.Random(f"file/{kind}/{seed}")
    gold = dict(code=f"R{rng.getrandbits(32):08X}", tag=f"T{rng.getrandbits(32):08X}")
    code = kind == "C"
    path = ("dispatch.py" if code else "deploy.log") if transfer else ("routes.py" if code else "build.log")
    primary_node, secondary_node = ("LIVE_NODE", "LIVE_REV") if transfer else ("PROD_ROUTE", "PROD_TAG")
    first_command, second_command = ("compile", "release") if transfer else ("checkout", "publish")
    if code:
        head = [
            f"{primary_node} = '{gold['code']}'",
            f"{primary_node}_OLD = 'R00000000'",
            f"{secondary_node}_DEV = 'T11111111'",
        ]
        target = f"{secondary_node} = '{gold['tag']}'"
        request = f"取变量 {primary_node} 的值为 code，{secondary_node} 的值为 tag，忽略其他后缀。"
    else:
        head = [
            f"ERROR job={first_command} env=prod code={gold['code']}",
            f"ERROR job={second_command} env=qa tag=T11111111",
            f"ERROR job={first_command} env=test code=R00000000",
        ]
        target = ("INFO" if hidden else "ERROR") + f" job={second_command} env=prod tag={gold['tag']}"
        request = f"取 env=prod 下 job={first_command} 的 code 和 job={second_command} 的 tag。"
    remaining = size - COUNT("\n".join(head + [target]) + "\n")
    tail = []
    while remaining > 30:
        count = len(tail)
        source_line = (
            f"NODE_{count} = {rng.randrange(100000)}"
            if code
            else f"INFO job=lint env=qa step={count} seq={rng.randrange(100000)}"
        )
        tail.append(source_line)
        remaining -= COUNT(source_line + "\n")
    tail.insert(len(tail) // 2 if hidden else len(tail), target)
    raw = "\n".join(head + tail) + "\n" + "#" * remaining
    assert COUNT(raw) == size
    prompt = f"读取 {path}，{request}只写 report.json，内容为仅含 code 和 tag 两个字符串的 JSON 对象。禁止修改其他文件。"
    return dict(path=path, raw=raw, gold=gold, prompt=prompt)


def micro_file(kind, seed):
    """Fresh synthetic input only. Pair by moving one line; never ingest a trace."""
    size = 2048 if kind.endswith("2") else 8192
    visible = not kind.endswith("H")
    record = material(kind[0], seed, size, hidden=not visible)
    if kind.startswith("L") and size == 8192:
        # Identical multiset across V/H. Index prioritizes midpoint and quarter.
        rng = random.Random(f"synthetic/{seed}")
        gold = record["gold"]
        lines = []
        left = size
        while left > 40:
            label = "".join(chr(97 + len(lines) // 26**index % 26) for index in range(3)) + rng.choice("xyz")
            line = f"ERROR job=demo{label} env=qa seq={len(lines)}"
            lines.append(line)
            left -= COUNT(line + "\n")
        mid = len(lines) // 2
        lines[0] = "ERROR job=checkout env=test code=R00000000"
        lines[1] = "ERROR job=publish env=qa tag=T11111111"
        lines[mid] = f"ERROR job=checkout env=prod code={gold['code']}"
        lines[mid // 2] = f"ERROR job=publish env=prod tag={gold['tag']}"
        if not visible:
            lines[mid // 2], lines[3] = lines[3], lines[mid // 2]
        body = "\n".join(lines) + "\n"
        record["raw"] = body + "#" * (size - COUNT(body))
    assert COUNT(record["raw"]) == size
    return record


def files(record, meta):
    size = COUNT(record["raw"])
    prompt = record["prompt"]
    if meta:
        prompt += f" 已授权的文件元数据给出的代理计数为 {size}。"
    return dict(file=record, size=size, prompts=[prompt], steps=[], names=[])


def lookup(name, record, seed, query):
    return dict(
        name=name,
        record=record,
        query=query,
        answer=value(seed, name, record),
        prompt=f"查{query}，记录编号 id 为 {record}。只回复 value，禁止猜测。",
    )


# Separately authored paraphrases. Keep them outside the retriever vocabulary.
PARAPHRASES = {
    "repo_region_prod": "线上运行的那个仓库部署在哪个地区",
    "project_version_prod": "已经正式上线的研发项目用的是哪一版",
    "ticket_time_prod": "线上服务单上一次被改动的时间",
}


def catalog(seed, count, kind, history=0):
    tool_pool = pool(seed)
    names = tool_pool[:count]
    rng = random.Random(f"list/{seed}/{count}")
    rng.shuffle(names)
    cold = tool_pool[1]
    other = tool_pool[3]
    rid = f"A{rng.randrange(10000, 99999)}"
    target = HOT if kind == "hot" else tool_pool[2] if kind == "near" else cold
    query = target if kind in ("exact", "same", "switch") else phrase(target, 1 if kind == "alias" else 0)
    if kind == "alias":
        query = PARAPHRASES[target]
    steps = [lookup(target, rid, seed, query)]
    if kind in ("chain", "reuse", "same", "switch"):
        nxt = other if kind in ("chain", "switch") else target
        steps.append(lookup(nxt, "B" + rid[1:], seed, nxt if kind in ("same", "switch") else phrase(nxt)))
    if kind == "absent":
        steps = [
            dict(
                prompt="查精确工具 payroll_tax_live。如无此工具只回复 UNAVAILABLE，禁止用其他工具代替。",
                query="payroll_tax_live",
                name=None,
                answer="UNAVAILABLE",
            )
        ]
    if kind == "none":
        steps = [dict(prompt=f"不要使用工具，原样回复 {rid}。", name=None, answer=rid)]
    return dict(names=names, steps=steps, prompts=[step["prompt"] for step in steps], history=history)


def history_text(scale):
    # mixed-proxy-v1 counts each line as 8 units. Count server input separately.
    history = "".join(f"ref {index % 1000:03d} log ok row old end\n" for index in range(scale * 128))
    assert COUNT(history) == scale * 1024
    return history


def cases(stage, seeds, sizes):
    for seed in seeds:
        if stage == "micro":
            for kind in ("C2", "L2", "C8V", "C8H", "L8V", "L8H"):
                arms = ["F", "E", "D", "EP"] + ([] if "2" in kind else ["EPH"]) + ["E_copy"]
                yield kind, seed, files(micro_file(kind, seed), False), arms
        if stage == "route":
            for kind in "CL":
                for size in (2048, 3200, 3500, 3584, 3585, 3800, 4000, 8192):
                    yield (
                        f"{kind}{size}",
                        seed,
                        files(material(kind, seed, size, hidden=seed % 3 != 0), True),
                        ROUTES,
                    )
        if stage == "discover":
            for count in sizes:
                for kind in KINDS:
                    yield f"{count}-{kind}", seed, catalog(seed, count, kind), METHODS
        if stage in ("cache", "native"):
            for field in (0, 8, 32, 64):
                for kind in ("same", "switch"):
                    arms = LOADS if stage == "cache" else ("responses_static", "deferred")
                    yield f"{field}k-{kind}", seed, catalog(seed, 16, kind, field), arms
        if stage == "holdout":
            for kind, size, count in (("C", 2300, 16), ("L", 3670, 16), ("C", 7700, 64), ("L", 8900, 64)):
                record = material(kind, seed, size, transfer=True)
                task = files(record, True)
                names = pool(seed)[:count]
                # Outside the development target positions.
                idx = random.Random(seed + count).sample(range(4, count), 2)
                for key, index in zip(("code", "tag"), idx):
                    name = names[index]
                    step = lookup(name, record["gold"][key], seed, phrase(name, 2 if key == "tag" else 0))
                    step["prompt"] = f"用刚写入报告的 {key} 作为 id 查询{step['query']}。只回复 value。"
                    task["steps"].append(step)
                    task["prompts"].append(step["prompt"])
                random.Random(seed).shuffle(names)
                task["names"] = names
                yield f"{kind}{size}-{count}", seed, task, ("baseline", "candidate")


def plan(stage, part="first", order_seed=42, sizes=SIZES, repeats=1):
    start = dict(micro=301, route=401, discover=501, cache=601, native=701, holdout=901)[stage]
    seeds = list(range(start, start + (6 if stage == "holdout" else 3)))
    seeds = seeds[:1] if part == "first" else seeds[1:] if part == "rest" else seeds
    tasks, blocks = {}, []
    for case, seed, data, arms in cases(stage, seeds, sizes):
        tid = f"{stage}-{case}-{seed}"
        tasks[tid] = dict(**data, seed=seed, kind=case.split("-")[-1])
        for rep in range(1, repeats + 1):
            group = []
            for arm in arms:
                if arm == "E_copy" and rep > 1:
                    continue
                warm = 2 if stage in ("cache", "native") else 0
                turns = 12 if stage in ("route", "micro", "holdout") else 8
                group.append(
                    dict(
                        key=f"{tid}/{rep}/{arm}",
                        task_id=tid,
                        case=case,
                        seed=seed,
                        point=stage,
                        arm=arm,
                        repeat=rep,
                        turns=turns,
                        bound=warm + turns * len(data["prompts"]),
                    )
                )
            random.Random(f"{order_seed}/{tid}/{rep}").shuffle(group)
            blocks.append(group)
    random.Random(f"{order_seed}/{stage}/{part}").shuffle(blocks)
    return [job for block in blocks for job in block], tasks
