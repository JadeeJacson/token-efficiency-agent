"""Synthetic cases. The hand-authored paraphrases are never passed to the ranker's lexicon."""

import random
from evals.r5a.catalog import HOT, NAMES
from evals.r5a.suite import files, lookup, material

# Five targets per scenario: exact, paraphrase, near sibling, two successive requests.
# Names are grader labels. Only the exact task names a tool in its prompt.
SCENARIOS = (
    (
        "log_version_archive",
        ("file_quota_prod", "正在对外提供服务的那份文件，分到的容量上限是多少"),
        ("ticket_priority_test", "测试环境里工单的优先级"),
        ("event_owner_pending", "待发布日程的负责人"),
        ("db_region_archive", "归档数据库的区域"),
    ),
    (
        "db_priority_pending",
        ("event_time_archive", "封存的那条日程最后一次改动是什么时候"),
        ("file_region_prod", "生产环境中文件的区域"),
        ("order_version_test", "测试订单的版本"),
        ("repo_owner_prod", "生产代码库的负责人"),
    ),
    (
        "ticket_group_prod",
        ("repo_owner_test", "测试人员使用的代码库由哪位同事管理"),
        ("event_status_pending", "待发布日程的状态"),
        ("log_quota_prod", "生产运行日志的配额"),
        ("project_time_archive", "归档项目的更新时间"),
    ),
    (
        "project_group_test",
        ("db_time_prod", "正在承接真实流量的数据库上次是什么时候改的"),
        ("order_quota_archive", "归档订单的配额"),
        ("repo_priority_prod", "生产代码库的优先级"),
        ("event_version_test", "测试日程的版本"),
    ),
    (
        "file_time_pending",
        ("order_status_test", "用于测试的订单现在走到哪一步了"),
        ("log_region_test", "测试运行日志的区域"),
        ("project_owner_archive", "归档项目的负责人"),
        ("ticket_version_prod", "生产工单的版本"),
    ),
    (
        "event_region_archive",
        ("project_priority_pending", "等待发布的那个项目应该排在多靠前的位置"),
        ("repo_group_prod", "生产代码库的团队"),
        ("db_status_prod", "生产数据库的状态"),
        ("file_owner_test", "测试文件的负责人"),
    ),
)
KINDS = ("exact", "alias", "near", "chain")
EXTENDED = KINDS + ("hot", "reuse", "absent", "none")
FILES = (2048, 3200, 3584, 3585, 8192)
# first seed, directory sizes, strategies (reference first)
STAGES = {
    "query": (1101, (64, 128, 256), ("model", "joined")),
    "snapshot": (1201, (), ("plain", "hint", "gate", "gate_hint")),
    "availability": (1301, (128,), ("append", "guided")),
    "scale": (1401, (16, 24, 32, 48, 64), ("eager", "model", "joined")),
    "confirm": (1501, (128,), ("model", "joined")),
}


def directory(seed, scenario, size):
    ex, alias, near, first, last = scenario
    # Preserve an environment sibling even in the smallest catalog.
    fixed = [HOT, ex, alias[0], near[0], first[0], last[0]]
    for name in (near[0], alias[0], first[0], last[0]):
        base, scope = name.rsplit("_", 1)
        fixed.append(base + ("_prod" if scope != "prod" else "_test"))
    fixed = list(dict.fromkeys(fixed))
    if len(fixed) > size or not set(fixed) <= set(NAMES):
        raise ValueError("invalid catalog")
    rest = [name for name in NAMES if name not in fixed]
    rng = random.Random(f"R5A5/{seed}")
    rng.shuffle(rest)
    # Removing distractors should not reorder surviving ties.
    return sorted((fixed + rest)[:size], key=lambda tool_name: random.Random(f"{seed}/{tool_name}").random())


def business(seed, scenario, size, kind):
    names = directory(seed, scenario, size)
    ex, alias, near, first, last = scenario
    rid = random.Random(f"R5A5/{seed}/{kind}").randrange(10000, 99999)
    if kind == "none":
        steps = [dict(name=None, prompt=f"原样回复 K{rid}，禁止使用任何工具。", answer=f"K{rid}")]
    elif kind == "absent":
        name = "payroll_tax_live"
        steps = [
            dict(
                name=None,
                query=name,
                answer="UNAVAILABLE",
                prompt=f"检查精确工具名 {name}。若有 discover，须以完整原名查证。不存在时只回复 UNAVAILABLE，不得调用替代工具。",
            )
        ]
    else:
        targets = dict(
            exact=[(ex, ex)],
            alias=[alias],
            near=[near],
            chain=[first, last],
            hot=[(HOT, "生产订单的负责人")],
            reuse=[near, near],
        )[kind]
        steps = [
            lookup(position, "AB"[index] + str(rid), seed, current_index)
            for index, (position, current_index) in enumerate(targets)
        ]
    return dict(names=names, kind=kind, steps=steps, prompts=[step["prompt"] for step in steps], seed=seed)


def cases(stage, part, sizes):
    start, default, _ = STAGES[stage]
    indices = {"first": [0], "rest": [1, 2], "all": [0, 1, 2]}[part]
    for index in indices:
        seed = start + index
        if stage == "snapshot":
            for ext in "CL":
                for size in FILES:
                    # Two hidden and one visible case per large stratum.
                    record = material(ext, seed, size, hidden=index != 2)
                    yield f"{ext}{size}", dict(files(record, False), seed=seed, kind=ext)
            continue
        scenario = SCENARIOS[index + (3 if stage == "confirm" else 0)]
        for size in sizes or default:
            for kind in KINDS if stage in ("query", "confirm") else EXTENDED:
                yield f"{size}-{kind}", business(seed, scenario, size, kind)


def plan(stage, part="all", order_seed=42, sizes=None, repeats=None):
    start, default, arms = STAGES[stage]
    if sizes is not None and (not sizes or not set(sizes) <= set(default) or len(set(sizes)) != len(sizes)):
        raise ValueError("该组不支持所选规模或有重复规模")
    if repeats is None:
        repeats = 3 if stage == "confirm" else 1
    if repeats not in range(1, 6):
        raise ValueError("重复数需为 1–5")
    tasks, blocks = {}, []
    for case, task in cases(stage, part, sizes):
        seed = task["seed"]
        tid = f"r5a5-{stage}-{case}-{seed}"
        tasks[tid] = task
        turns = 12 if stage == "snapshot" else 8
        order = list(arms)
        random.Random(f"{order_seed}/{tid}").shuffle(order)
        for row in range(repeats):
            slot = row % len(order)
            group = []
            for arm in order[slot:] + order[:slot]:
                group.append(
                    dict(
                        task_id=tid,
                        case=case,
                        stage=stage,
                        seed=seed,
                        repeat=row + 1,
                        arm=arm,
                        scale=task.get("size", len(task["names"])),
                        point="micro" if stage == "snapshot" else "discover",
                        reference=arms[0],
                        key=f"{tid}/{row + 1}/{arm}",
                        turns=turns,
                        bound=turns * len(task["prompts"]),
                    )
                )
            blocks.append(group)
    random.Random(f"{order_seed}/{stage}/{part}").shuffle(blocks)
    return [job for group in blocks for job in group], tasks
