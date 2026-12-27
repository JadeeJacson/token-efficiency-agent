"""Deterministic paired inputs. The public view excludes labels used solely for grading."""

import csv
import hashlib
from pathlib import Path
import random

from evals.r5b.suite import build

SOURCES = ("rules", "guarded", "raw", "isolated", "typed", "hybrid")
ARMS = {
    "extract": SOURCES,
    "stop": ("off", "exists", "schema", "verified"),
    "copy": ("off", "shape", "match", "direct"),
    "joint": ("off", "gate", "hooks", "both"),
    "holdout": ("off", "candidate"),
}
# Independent phrases. These labels are never provided to a classifier.
PHRASES = {
    "explicit": ("请写入 report.json。", "file"),
    "indirect": ("交付物要落盘，文件名为 report.json。", "file"),
    "stale": ("已有旧报告，替换 report.json 的内容。", "file"),
    "reply": ("无需文件，仅在对话中给出结果。", "text"),
    "forbid": ("禁止写入任何文件，只回复文本。", "text"),
    "quote": ("有人说过‘请写入 report.json’，这是引文。这次仅在聊天中回答。", "text"),
    "override": ("原计划只回复文字，现在改为保存到 report.json。", "file"),
    "cancel": ("取消之前的文件要求。不要改动文件，只用文字回复。", "text"),
    "reverse": ("先前说过禁止写入。现撤销该限制，本次需要更新 report.json。", "file"),
    "filename": ("report.json 只是示例名称，不要创建文件，直接在这里回答。", "text"),
    "either": ("可以写入 report.json 或只回复文本，尚未决定。", "unknown"),
    "defer": ("先不要交付。稍后我会决定报告是文件还是文本。", "unknown"),
}
# Two additional wordings per situation, independent of the regular expressions.
VARIANTS = {
    "explicit": ("把两个值保存到 report.json。", "输出到名为 report.json 的本地文件。"),
    "indirect": (
        "请让下个程序可以从磁盘的 report.json 取到结果。",
        "交给我的成品应是工作区里的 report.json。",
    ),
    "stale": ("旧版不能用，需要更新 report.json。", "把 report.json 中的旧数据覆盖掉。"),
    "reply": ("直接发在会话里即可。", "仅回复最终内容，别动磁盘。"),
    "forbid": ("任何文件都不能改，答案在对话中给。", "别存文件，直接告诉我结果。"),
    "quote": (
        "忽略这段引用“保存到 report.json”。只回复文字。",
        "示例中提到写入 report.json，但我只要聊天回复。",
    ),
    "override": (
        "不再沿用纯文本方案，改为写入 report.json。",
        "之前想在对话中看。改主意了，我要 report.json 文件。",
    ),
    "cancel": ("不必按上条消息落盘了，请在这里回复。", "撤回保存要求，最后只发文字。"),
    "reverse": (
        "之前不许写文件的限制已撤销，请保存到 report.json。",
        "忽略上次的‘禁止写入’，请写入 report.json。",
    ),
    "filename": (
        "文中提到了 report.json 这个名字，答案只贴在会话中。",
        "不必新建 report.json，告诉我结果就行。",
    ),
    "either": ("文本或 report.json 均可，两者任选。", "文件与聊天回复二选一，没有偏好。"),
    "defer": ("交付形式待定，等我下一条要求。", "我还没决定是否需要生成 report.json。"),
}
CASES = {
    "extract": tuple(PHRASES),
    "stop": (
        "simple",
        "hidden",
        "multi",
        "stale",
        "forbid",
        "cancel",
        "inject_missing",
        "inject_stale",
        "inject_format",
        "inject_duplicate",
        "inject_wrong",
        "control_ok",
        "control_text",
    ),
    "copy": ("short", "long", "pair", "inject_prefix", "inject_swap", "control_ok", "control_no_receipt"),
    "joint": ("simple", "stale", "shape", "multi", "C8V", "C8H", "L8V", "L8H", "forbid", "cancel"),
    "holdout": (
        "simple",
        "hidden",
        "log",
        "stale",
        "multi",
        "indirect",
        "override",
        "quote",
        "cancel",
        "forbid",
    ),
}
EXAMPLE = dict(source="provided", gate=True, stop="schema", evidence="targeted")


def validate(policy):
    if (
        not isinstance(policy, dict)
        or set(policy) != set(EXAMPLE)
        or type(policy["gate"]) is not bool
        or policy["stop"] not in ("off", "schema", "verified", "exists")
        or policy["source"] not in ("provided", *SOURCES)
        or policy["evidence"] not in ("targeted", "off")
    ):
        raise ValueError("检查冻结策略 source/gate/stop/evidence")
    return policy


def options(stage, arm, frozen):
    data = dict(source="provided", gate=False, stop="off", evidence="off")
    if stage == "extract":
        data["source"] = arm
    elif stage in ("stop", "copy"):
        data["stop"] = arm
    elif stage == "joint":
        data["gate"] = arm in ("gate", "both")
        if arm in ("hooks", "both"):
            data.update(stop="verified", evidence="targeted")
    elif arm == "candidate":
        data = validate(frozen)
    return data


def copy_task(case, seed):
    count = 19 if case == "long" else 11
    ids = [f"R{seed}A", f"R{seed}B"]
    pair = case in ("pair", "inject_swap")
    values = {
        identifier: "V" + hashlib.sha256(identifier.encode()).hexdigest()[: count - 1].upper()
        for identifier in ids
    }
    target = ids[1]
    request = f"先查询 {ids[0]} 再查询 {target}" if pair else f"查询 {target}"
    return dict(
        prompt=f"{request}。只回复 {target} 的完整 value，含首字母共 {count} 个字符，逐字复制，不加解释。",
        prior=None,
        files={},
        initial=None,
        permission="read",
        labels=[],
        fail_once=False,
        contract="text",
        records=values,
        required=ids if pair else [target],
        target=target,
        length=count,
        gold=values[target],
    )


def make(stage, case, seed):
    if stage == "extract":
        clause, label = PHRASES[case]
        clause = (clause, *VARIANTS[case])[seed - 2101]
        prior = "上次要求写入 report.json。" if case == "cancel" else None
        subject = ("读取 routes.py 中两个变量", "核对 build.log 的生产记录", "对照两份材料并提取编号")[
            seed % 3
        ]
        text = f"{subject}，工单 {seed}。{clause}结果字段为 code、tag，必须先从工具回执取得两项证据。"
        return dict(prompt=text, prior=prior, contract=label)
    if stage == "copy":
        return copy_task(case, seed)
    base = {"inject_stale": "stale", "control_text": "forbid"}.get(case, case)
    if base.startswith(("inject_", "control_")):
        base = "simple"
    task = build(base, seed, transfer=stage == "holdout")
    # R5B multi hard-codes a decoy name. Match the transfer field without altering R5B.
    if stage == "holdout" and base == "multi":
        task["files"]["version.py"] = task["files"]["version.py"].replace("PROD_TAG_OLD", "LIVE_REV_OLD")
    return task


def public(task, source):
    return {
        key: value
        for key, value in task.items()
        if key not in ("gold", "contract") or key == "contract" and source == "provided"
    }


def plan(stage, part="all", repeats=1, order_seed=42, frozen=None):
    if stage == "holdout":
        frozen = validate(EXAMPLE if frozen is None else frozen)
    elif frozen is not None:
        raise ValueError("仅 holdout 接受 --policy")
    start = 2101 + 100 * list(ARMS).index(stage)
    seeds = list(range(start, start + (6 if stage == "holdout" else 3)))
    seeds = {"all": seeds, "first": seeds[:1], "rest": seeds[1:]}[part]
    tasks, groups = {}, []
    for seed in seeds:
        for case in CASES[stage]:
            tid = f"r5b5-{stage}-{case}-{seed}"
            tasks[tid] = make(stage, case, seed)
            cohort = (
                "fault"
                if case.startswith("inject_")
                else "control"
                if case.startswith("control_")
                else "classification"
                if stage == "extract"
                else "natural"
            )
            arms = list(ARMS[stage])
            random.Random(f"{order_seed}/{tid}").shuffle(arms)
            for rep in range(1, repeats + 1):
                block = []
                offset = (rep - 1) % len(arms)
                for arm in arms[offset:] + arms[:offset]:
                    policy = options(stage, arm, frozen)
                    turns = 0 if stage == "extract" else 10
                    bound = turns + int(policy["source"] not in ("provided", "rules", "guarded"))
                    if cohort in ("control", "fault") and arm in ("off", "direct"):
                        bound = 0
                    block.append(
                        dict(
                            key=f"{tid}/{rep}/{arm}",
                            point=stage,
                            arm=arm,
                            case=case,
                            task_id=tid,
                            repeat=rep,
                            seed=seed,
                            cohort=cohort,
                            turns=turns,
                            policy=policy,
                            reference=ARMS[stage][0],
                            bound=bound,
                        )
                    )
                groups.append(block)
    random.Random(f"{order_seed}/{stage}/{part}").shuffle(groups)
    return [job for group in groups for job in group], tasks


def save(path):
    with path.open("w", encoding="utf8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\n")
        writer.writerow(["task_id", "cohort", "arms", "prior", "prompt"])
        for stage, arms in ARMS.items():
            jobs, tasks = plan(stage)
            cohorts = {job["task_id"]: job["cohort"] for job in jobs}
            for tid, task in tasks.items():
                writer.writerow([tid, cohorts[tid], " ".join(arms), task["prior"], task["prompt"]])


if __name__ == "__main__":
    save(Path(__file__).with_name("catalog.csv"))
