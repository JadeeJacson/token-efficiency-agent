"""同一份合成难题，既可直接决策，也可作为 Agent 文件任务。"""

import itertools
import json
import random
from functools import lru_cache

GROUPS = ("portfolio", "calendar", "clearing")
HINTS = {
    "portfolio": "先检查类别覆盖、名额与预算，再比较可行组合和并列规则。",
    "calendar": "先按半开区间排除冲突，再比较总收益与并列规则。",
    "clearing": "先逐项抵扣与封顶，再给每项分别舍入，最后汇总。",
}
SCHEMA = (
    "台账 CSV。row 是行号，project 是项目，id 是项目内编号。"
    "每个 id 只取最高数字 rev 的行，再剔除 state=void 的项。行序无意义。"
    "只处理指定项目。所有数值都是整数。"
)
HEADER = "row,project,id,rev,state,kind,cost,value,start,end,refund"


@lru_cache(maxsize=12)
def catalog(group, split, block):
    rng = random.Random(f"hard-v1/{group}/{split}/{block}")
    records = []
    for path in range(10):
        project = f"P{rng.randrange(1000, 9999)}{path}"
        cancelled = rng.randrange(10)
        for offset in range(10):
            versions = rng.sample(range(1, 10), 2) + [rng.randint(10, 25)]
            for rev in versions:
                start = rng.randint(0, 16)
                row = [
                    project,
                    f"R{offset}",
                    rev,
                    "void" if offset == cancelled and rev >= 10 else "ok",
                    "ABC"[offset % 3],
                    rng.randint(6, 22),
                    rng.randint(15, 92),
                    start,
                    start + rng.randint(1, 6),
                    rng.randint(0, 18),
                ]
                records.append(row)
    rng.shuffle(records)
    return tuple((index, *row) for index, row in enumerate(records, 1))


def solve(group, active, limit):
    # 独立穷举所有合法集合，并按题面全序选择唯一解。
    if group == "clearing":
        amounts = {row[2]: (min(max(0, row[6] - row[10]), limit) * row[7] * 93 + 50) // 100 for row in active}
        return {"amounts": amounts, "total": sum(amounts.values())}
    options = []
    for size in range(1, 6):
        for rows in itertools.combinations(active, size):
            cost = sum(row[6] for row in rows)
            if group == "portfolio":
                if size != 4 or {row[5] for row in rows} != set("ABC") or cost > limit:
                    continue
            else:
                ordered = sorted(rows, key=lambda row: row[8])
                if cost > limit or any(
                    previous_row[9] > next_row[8] for previous_row, next_row in zip(ordered, ordered[1:])
                ):
                    continue
            options.append((-sum(row[7] for row in rows), cost, sorted(row[2] for row in rows)))
    if not options:
        return None
    value, cost, ids = min(options)
    return {"ids": ids, "cost": cost, "value": -value}


def make(group, seed):
    split = "test" if seed % 4 == 3 else "dev"
    index = seed // 4 if split == "test" else seed - seed // 4
    rows = catalog(group, split, index // 10)
    project = sorted({row[1] for row in rows})[index % 10]
    latest = {}
    for row in rows:
        if row[1] == project and (row[2] not in latest or row[3] > latest[row[2]][3]):
            latest[row[2]] = row
    active = [record for record in latest.values() if record[4] == "ok"]
    limit = 9 + seed % 5 if group == "clearing" else 52 + seed % 7
    answer = solve(group, active, limit)
    while answer is None:
        limit += 1
        answer = solve(group, active, limit)
    ask = f"项目 {project}。"
    if group == "clearing":
        ask += (
            f"逐项计算应收分数。数量为 cost 减 refund，下限 0，上限 {limit}。"
            "以 value 为单价，将数量乘单价后打 93 折，每项四舍五入到整数。"
            "返回 amounts（id 到应收整数，含零项）和 total（应收之和）。"
        )
    else:
        ask += (
            "选恰好四项且 kind 必须覆盖 A、B、C。"
            if group == "portfolio"
            else "选择一到五项，时间区间 [start,end) 互不重叠，允许首尾相接。"
        )
        ask += (
            f"总 cost 不超过 {limit}。最大化总 value，平局优先总 cost 更低，"
            "再选升序 id 列表字典序最小者。返回 ids（升序列表）、cost 和 value（均为总计整数）。"
        )
    lines = [",".join(map(str, record)) for record in rows]
    ledger = "\n".join([HEADER, *lines])
    return dict(
        id=f"hard-{group}-{seed:04}",
        group=group,
        split=split,
        query=ask,
        files={"ledger.csv": ledger},
        evidence=sorted(record[0] for record in latest.values()),
        prompt=SCHEMA + ask + "读取 ledger.csv，将结果对象写入 answer.json，禁止额外字段或改动。",
        writable=["answer.json"],
        outputs={"answer.json": json.dumps(answer, sort_keys=True)},
    )


def hard(count):
    for seed in range(count):
        for group in GROUPS:
            yield make(group, seed)
