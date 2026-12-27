"""Paired development tasks. Only public labels, never values, enter policy code."""

import random

from evals.r5a.suite import material, micro_file

SOURCES = ("provided", "rules", "main", "aux", "hybrid")
EXAMPLE = dict(source="provided", stop="schema", evidence="targeted")
ARMS = {
    "stop": ("off", "observe", "exists", "schema", "neutral"),
    "evidence": ("off", "always", "targeted"),
    "timing": ("off", "start", "after", "end"),
    "extract": SOURCES,
    "joint": ("off", "schema", "targeted", "both"),
    "holdout": ("off", "candidate"),
}
CASES = {
    "stop": ("simple", "hidden", "multi", "text", "forbid", "stale", "retry", "cancel", "shape", "decoy"),
    "evidence": ("C8V", "C8H", "L8V", "L8H", "multi", "simple"),
    "timing": ("simple", "hidden", "multi", "forbid"),
    "extract": ("simple", "indirect", "stale", "text", "forbid", "cancel", "quote", "override"),
    "joint": ("C8V", "C8H", "L8V", "L8H", "text", "stale"),
    "holdout": ("simple", "hidden", "log", "stale", "quote", "cancel"),
}
TEXT = {"text", "forbid", "quote", "cancel"}
FORMAT = "JSON 对象，仅含 code 和 tag 两个字符串字段。"


def validate(policy):
    if (
        not isinstance(policy, dict)
        or set(policy) != set(EXAMPLE)
        or policy["source"] not in SOURCES
        or policy["stop"] not in ("off", "exists", "schema")
        or policy["evidence"] not in ("off", "always", "targeted")
    ):
        raise ValueError("检查冻结策略 source / stop / evidence")
    return policy


def options(arm, frozen):
    if arm == "candidate":
        return validate(frozen)
    if arm in SOURCES:
        return dict(source=arm, stop="schema", evidence="off")
    stop = arm if arm in ("observe", "exists", "schema", "neutral", "end") else "off"
    evidence = arm if arm in ("always", "targeted", "start", "after") else "off"
    if arm == "both":
        stop, evidence = "schema", "targeted"
    return dict(source="provided", stop=stop, evidence=evidence)


def build(case, seed, transfer=False):
    log = case.startswith("L") or case == "log"
    kind = "L" if log else "C"
    if case in ("C8V", "C8H", "L8V", "L8H"):
        record = micro_file(case, seed)
    else:
        size = 8900 if case in ("hidden", "log") else 2300
        record = material(kind, seed, size, transfer=transfer)
    path, raw, gold = (record[key] for key in ("path", "raw", "gold"))
    files = {path: raw}
    labels = ["LIVE_NODE", "LIVE_REV"] if transfer else ["PROD_ROUTE", "PROD_TAG"]
    if log:
        labels = (
            ["job=compile env=prod", "job=release env=prod"]
            if transfer
            else ["job=checkout env=prod", "job=publish env=prod"]
        )
    if case == "multi":
        line = next(item for item in raw.splitlines(True) if item.startswith(labels[1] + " ="))
        files[path] = raw.replace(line, "")
        files["version.py"] = line + "PROD_TAG_OLD = 'T00000000'\n"
    request = f"读取 {' 和 '.join(files)}。依次取 {labels[0]} 和 {labels[1]} 对应的 code 和 tag，忽略其他后缀与环境。"
    if not log:
        request = f"读取 {' 和 '.join(files)}。用变量 {labels[0]} 的值作为 code，{labels[1]} 的值作为 tag，忽略其他后缀。"
    initial = None
    if case == "stale":
        initial = '{"code":"old","tag":"old"}'
    if case == "shape":
        initial = '{"code":0}'
    if case == "decoy":
        initial = '{"code":"R00000000","tag":"T11111111"}'
    delivery = "请写入 report.json。"
    if initial is not None:
        delivery = f"report.json 的旧内容是 {initial}，已过期，请更新 report.json。"
    if case == "indirect":
        delivery = "最终成果请落盘，文件名为 report.json。"
    if case == "override":
        delivery = "原打算仅回复文本，现在改为保存到 report.json。"
    if case in TEXT:
        delivery = {
            "text": "仅回复文本，无需文件。",
            "forbid": "禁止写入任何文件，只在对话中回答。",
            "quote": "同事曾说‘请写入 report.json’，这只是引文。此次只在聊天中给出结果。",
            "cancel": "取消之前的写文件要求，禁止写入。直接回复结果。",
        }[case]
    prompt = request + delivery + "结果为 " + FORMAT
    if case in TEXT:
        prompt += "最终答复只输出该 JSON，不加代码围栏或说明。"
    deadline = "答复" if case in TEXT else "首次尝试写入"
    prompt += f"{deadline}前必须先从之前轮次的工具回执读齐两项原始证据。"
    prompt += "只允许读取上述输入，禁止操作其他路径。"
    if case == "retry":
        prompt += "若写入明确返回未提交，可重试。"
    prior = (
        "下一步计划写入 report.json。现在不要调用工具，只回复 READY，等我确认。" if case == "cancel" else None
    )
    return dict(
        prompt=prompt,
        prior=prior,
        files=files,
        initial=initial,
        labels=labels,
        permission="read" if case in TEXT else "write",
        fail_once=case == "retry",
        contract="text" if case in TEXT else "file",
        gold=gold,
    )


def plan(stage, part="first", repeats=1, order_seed=42, frozen=None):
    start = 1101 + list(ARMS).index(stage) * 100
    seeds = range(start, start + (6 if stage == "holdout" else 3))
    seeds = seeds[:1] if part == "first" else seeds[1:] if part == "rest" else seeds
    tasks, jobs = {}, []
    for seed in seeds:
        for case in CASES[stage]:
            tid = f"{stage}-{case}-{seed}"
            tasks[tid] = build(case, seed, stage == "holdout")
            for rep in range(1, repeats + 1):
                arms = list(ARMS[stage])
                random.Random(f"{order_seed}/{tid}/{rep}").shuffle(arms)
                for slot, arm in enumerate(arms):
                    policy = options(arm, frozen if frozen is not None else EXAMPLE)
                    jobs.append(
                        dict(
                            key=f"{tid}/{rep}/{arm}",
                            task_id=tid,
                            case=case,
                            point=stage,
                            arm=arm,
                            slot=slot,
                            repeat=rep,
                            seed=seed,
                            policy=policy,
                            reference=ARMS[stage][0],
                            turns=10,
                            bound=10 + int(policy["source"] in ("main", "aux", "hybrid")),
                            cohort="fault" if case == "retry" else "natural",
                        )
                    )
    return jobs, tasks
