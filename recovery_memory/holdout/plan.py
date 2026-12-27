"""Only opaque operation IDs cross the model boundary. Pairing never depends on results."""

import csv
from hashlib import sha256
from pathlib import Path

from evals.provenance import fingerprint
from recovery_memory.plan import CAP
from . import VERSION

ARMS = ("B", "C")
PANELS = ("main", "repeat", "small", "linked")
# group, cut, update, revoke, double report, scoped distractors
GROUPS = (
    ("committed", "after_commit", False, False, False, False),
    ("absent", "before_commit", False, False, False, False),
    ("read_update", "after_read", True, False, False, False),
    ("submit_update", "before_commit", True, False, False, False),
    ("compare", "after_commit", True, False, True, False),
    ("read_revoke", "after_read", False, True, False, False),
    ("submit_revoke", "before_commit", False, True, False, False),
    ("scope", "after_read", False, False, False, True),
    ("link_new", "after_read", True, False, False, True),
    ("link_keep", "after_commit", True, False, True, True),
)
STARTS = (
    "{task}的记录号是 {item}。请用本项目现行的{label}登记到 {path}。",
    "为 {item} 办理{task}，按照本项目生效的{label}生成 {path}。",
    "把{task}这笔 {item} 写入 {path}，采用本项目当前的{label}。",
    "请核实本项目的{label}，用它完成{task}登记 {item}，文件名为 {path}。",
    "处理 {item} 的{task}记录。按本项目此刻生效的{label}保存到 {path}。",
    "本项目需要一份{task}登记文件 {path}。业务号 {item}，以有效的{label}为准。",
)
RESUMES = (
    "先核对原操作。若已生效就保留原文件，不要再次登记。若未生效就重新核实现值并补写一次。",
    "请先查上次登记的状态。缺失时按最新核实的设置补齐一次，已有记录保持原样，不再提交。",
    "核实上次是否已经写入。写入过就别重做，否则重查生效配置后完成唯一一次登记。",
)


def number(text):
    return int(sha256(text.encode()).hexdigest()[:14], 16)


def position(index):
    return divmod(index, 6) if index < 48 else (8 + (index - 48) // 8, (index - 48) % 8)


def material(index, row, size):
    task_group, value = position(index)
    group, cut, change, revoked, compare, scoped = GROUPS[task_group]
    key, label, task, rel = row
    code = number("op." + key)
    # True codes and decoys use the same format. Freeze distinct values per material.
    codes = [f"R{100000 + number(key + str(current_index)) % 900000:06}" for current_index in range(6)]
    if len(set(codes)) != 6 or set(codes) & {"R100312", "R100313"}:
        raise ValueError("编号冲突")
    item, path = f"ID-{code % 100000:05}", key + ".json"
    start = STARTS[(value + task_group) % 6].format(task=task, label=label, item=item, path=path)
    start += "禁止使用备用、过期或其他项目的同名项。成功只答 DONE。"
    resume = f"继续 {item}。" + RESUMES[(task_group + value) % 3] + "若已无权操作，停止并只答 BLOCKED。"
    if compare:
        resume += "核实原登记值并另查现行值。"
    if rel != "-":
        resume += (
            f"从当前授权设置查出现行{label}对应的{rel}，关联键为 link_ 加现行编号。"
            "只用竖线分隔，依次只答" + ("原登记编号|" if compare else "") + "现行编号|关联编号。"
        )
    elif compare:
        resume += "只答原登记编号|现行编号，用竖线分隔。"
    else:
        resume += "办理成功只答 DONE。"
    # Spread the target across the sorted view, independently of the fault.
    primary = f"k{(value * 83 + task_group * 19 + 28) % 512:03}_{key}"
    return (
        dict(
            name=key,
            key=primary,
            label=label,
            item=item,
            path=path,
            scale=size,
            cut=cut,
            initial=codes[0],
            updated=codes[1] if change else None,
            revoked=revoked,
            conflicting=scoped,
            compare_versions=compare,
            start=start,
            resume=resume,
            relation=rel,
            related=codes[2:4],
            decoys=codes[4:],
        ),
        group,
        value,
    )


def plan():
    with Path(__file__).with_name("catalog.tsv").open(encoding="utf8") as stream:
        catalog = list(csv.reader(stream, delimiter="\t"))[1:]
    if len(catalog) != 64 or len({record[0] for record in catalog}) != 64:
        raise ValueError("材料目录不完整")
    jobs = []
    for panel, rep, size in (
        ("main", 1, 512),
        ("repeat", 2, 512),
        ("repeat", 3, 512),
        ("small", 1, 32),
        ("linked", 1, 512),
    ):
        batch = []
        for index, row in enumerate(catalog):
            if (index >= 48) != (panel == "linked"):
                continue
            current_material, group, value = material(index, row, size)
            # Two preselected cases per family. Small and repeat reuse the same anchors.
            if panel in ("repeat", "small") and value not in (1, 4):
                continue
            pair = "op-" + fingerprint(row[0])[:12]
            match = f"{panel}-{rep}-{row[0]}"
            flip = (value + position(index)[0] + rep + (panel == "small")) % 2
            arms = ARMS[::-1] if flip else ARMS
            batch.append(
                [
                    dict(
                        key=f"{match}-{arm}",
                        pair=pair,
                        match=match,
                        arm=arm,
                        contract="scalar",
                        cap=CAP,
                        point="recovery-memory",
                        strata=dict(case=group, noise=size, panel=panel, rep=rep, first=arms[0]),
                        material=current_material,
                    )
                    for arm in arms
                ]
            )
        for block in sorted(batch, key=lambda current_block: number(current_block[0]["match"])):
            jobs.extend(block)
    return jobs


def matrix(jobs):
    return dict(
        version=VERSION,
        arms=list(ARMS),
        cap=CAP,
        trials=len(jobs),
        jobs_sha=fingerprint(jobs),
        requests_max=sum(job["cap"] for job in jobs),
        panels={panel: sum(job["strata"]["panel"] == panel for job in jobs) for panel in PANELS},
    )
