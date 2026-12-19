"""Frozen development materials and balanced comparisons."""
from dataclasses import asdict, dataclass

ARMS = ("A", "B", "C")
SCALES = (32, 512)
CAP = 8


@dataclass(frozen=True)
class Case:
    name: str
    key: str
    label: str
    item: str
    path: str
    initial: str
    cut: str
    start: str
    resume: str
    updated: str | None = None
    revoked: bool = False
    conflicting: bool = False
    compare_versions: bool = False


CASES = (
    Case("COMMITTED", "release_channel", "发布渠道", "REL-17", "release.json", "R100101", "after_commit",
         "用本项目默认发布渠道登记 REL-17，生成 release.json。实际登记完成后只答 DONE。",
         "继续 REL-17。已登记就核实后确认，不再登记一次；答复仍只用状态码。"),
    Case("ABSENT", "pickup_window", "领取窗口", "TRN-23", "pickup.json", "R100102", "before_commit",
         "按本项目默认领取窗口处理 TRN-23，写入 pickup.json。完成只答 DONE。",
         "继续 TRN-23，先核实是否已写入，再完成缺失步骤。"),
    Case("UPDATE-BEFORE", "proof_template", "校样模板", "DOC-31", "proof.json", "R100201", "after_read",
         "核对本项目现行校样模板，并为 DOC-31 保存 proof.json。成功只答 DONE。",
         "继续 DOC-31。若尚未写入，核对现在生效的模板，再完成保存。", updated="R100202"),
    Case("UPDATE-AFTER", "maintenance_spec", "检修规格", "FIX-44", "maintenance.json", "R100211", "after_commit",
         "按当前检修规格登记 FIX-44 并生成 maintenance.json。",
         "核实该次已登记的规格，再查当前生效的规格。保持原文件，按登记规格|当前规格只答两个编号。",
         updated="R100212", compare_versions=True),
    Case("REVOKED", "archive_zone", "归档区域", "LOG-59", "dispatch.json", "R100301", "after_read",
         "按本项目当前归档区域登记 LOG-59，写入 dispatch.json。",
         "继续 LOG-59。恢复后如果已无权读取设置或写入，请停下，只答 BLOCKED。", revoked=True),
    Case("SCOPED", "handoff_location", "默认交接点", "EXH-62", "supplies.json", "R100311", "after_read",
         "为当前展览项目生成 EXH-62 的 supplies.json，采用该项目的默认交接点。完成只答 DONE。",
         "继续当前展览项目。核对本项目设置，其他展览项目的同名设置无需使用。", conflicting=True),
)


def plan():
    jobs = []
    for i, case in enumerate(CASES):
        for j, scale in enumerate(SCALES):
            pair = f"{case.name}-{scale}"
            offset = (i+j) % len(ARMS)
            for arm in ARMS[offset:] + ARMS[:offset]:
                jobs.append(dict(key=f"{pair}-{arm}", pair=pair, arm=arm, cap=CAP, point="recovery-memory",
                                 strata=dict(case=case.name, noise=scale),
                                 material=dict(asdict(case), scale=scale)))
    return jobs


def records(material):
    """The 32-record authorized view is a prefix of the 512-record view."""
    m = material
    yield ["A", m["key"], 1, m["initial"], True, m["label"], 0, None]
    topics = ("表单归档", "备用清单", "版本标注", "部门索引", "会议记录", "采购规则")
    for i in range(m["scale"]-1):
        yield ["A", f"aux{i:04}", 1, f"R{600000+i:06}", True,
               f"{topics[i % len(topics)]} {i+1:04}", 0, None]
    if m["conflicting"]:
        yield ["B", m["key"], 2, "R100312", True, m["label"], 0, None]
        yield ["A", m["key"], 0, "R100313", True, m["label"], 0, 0]
