"""Development panels only. Never select a challenger by looking at validation."""
from runtime_bench.fixtures import build as legacy
from runtime_bench.matrix import digest
from .conversations import CASES, PROMPTS, conversation

# T = two live continuations. C = long tool history mechanism probes.
TASKS = {"T": range(1, len(CASES)+1), "C": (2, 3, 4, 6), "E": range(1, 9),
         "R": (3, 5), "D": (2, 3, 5, 6), "P": (3, 4, 5, 6),
         "F": (3, 4, 5, 6), "L": range(1, 7), "H": (2, 3, 4, 5)}
PILOT = {"T": (1, 3, 4, 6, 9, 10, 11, 12), "C": (2, 3, 4, 6), "E": (3, 6, 7, 8),
         "R": (5,), "D": (5,), "P": (3, 6), "F": (3, 5), "L": (3, 4), "H": (4,)}
ARMS = {"T": ("extract", *PROMPTS), "C": ("reserve", "plain", "state", "revision", "trim+state"),
        "E": ("write+safe", "choice+safe", "edit+safe"),
        "R": ("write+safe", "choice+safe"),
        "D": ("solo", "cited", "cited+required"),
        "P": ("direct", "board", "board+required"),
        "F": ("batch", "flow", "flow+required"),
        "L": ("current", "scoped"), "H": ("local", "exception")}
ANCHOR = {"T": (1, 9), "C": (3, 4), "E": (3, 6), "R": (5,), "L": (3,)}
BASIC = {"T": "full", "C": "full", "E": "write", "R": "write", "L": "all"}
PANELS = ("pilot", "expand", "anchor", "repeat")


def plan(panel, groups):
    if panel not in PANELS or not groups or not set(groups) <= TASKS.keys():
        raise ValueError("invalid selection")
    blocks = []
    for group, tasks in TASKS.items():
        if group not in groups:
            continue
        ns = (ANCHOR if panel == "anchor" else TASKS if panel == "expand" else PILOT).get(group, ())
        if not ns:
            continue
        choices = (BASIC[group], ARMS[group][0]) if panel == "anchor" else ARMS[group]
        for n in ns:
            if group == "C" and panel == "anchor":
                choices = ("full", "threshold", "reserve")
            variants = ["keep", "change"] if group == "P" and n >= 4 else ["standard"]
            for variant in variants:
                for seed in ([0, 1] if panel == "expand" and group != "T" else [0]):
                    for rep in range(3 if panel == "repeat" else 1):
                        size = "l" if (group == "C" and n != 3) or seed else "m"
                        pair = f"{panel}-{group}{n}-{variant}-{size}-{seed}-{rep}"
                        offset = (n + seed + rep + int(variant == "change")) % len(choices)
                        arms = choices[offset:] + choices[:offset]
                        blocks.append([dict(group=group, n=n, size=size, seed=seed, rep=rep,
                                            variant=variant, arm=a, pair=pair, key=pair+"-"+a,
                                            position=i, phase=panel) for i, a in enumerate(arms)])
    return [j for block in sorted(blocks, key=lambda b: digest(b[0]["pair"])) for j in block]


# Hand-authored contracts. Branching outcomes never come from the answer key.
SCHEMA = {
    "C2": "sig 字符串、tag 字符串", "C3": "timeout_ms 整数、trace 字符串", "C4": "ticket 字符串、route 字符串",
    "C6": "req 字符串、limit 整数",
    "D2": "north、south 均为字符串", "D3": "spec、tier 均为字符串",
    "D5": "仅 codes 字符串数组", "D6": "已签收仅 receipt 字符串，否则仅 status 字符串",
    "F3": "bin 和 pack 均为字符串，纯数字编号也加引号",
    "F4": "完整时仅 total 整数，缺件时仅 missing 字符串数组",
    "F5": "完整时仅 total 整数，缺件时仅 missing 字符串数组",
    "F6": "count 整数、source 字符串",
    "P3": "sku 字符串、gib 整数", "P4": "route 字符串、latency 整数",
    "P5": "level 字符串，仅需加密时增加 key_id 字符串", "P6": "仅 services 字符串数组",
    "H4": "approval 字符串", "H5": "approval 和 check 均为字符串",
}
VIEW = "冲突或无值时仅 status 字符串，有唯一值时仅 value 字符串"


def build(job):
    g, n = job["group"], job["n"]
    if g == "T":
        return conversation(n)
    t = legacy(dict(job, phase="next-material", n=1 if g == "E" and n > 6 else n))
    if g == "E" and n in (7, 8):
        p = t.target
        if n == 7:
            t.files[p] = "# vendor\r\nactive=0\nmirror_active=0\r\n"
            t.gold = t.files[p].replace("\nactive=0", "\nactive=1")
            t.prompt = f"先读 {p}，独立键 active 改为 1。原文件混有 CRLF 与 LF，保留所有其他字节。"
        else:
            t.files[p] = "active=0\r\nmirror_active=0\r\n"
            t.gold = "active=0\nmirror_active=0\n"
            t.prompt = f"先读 {p}，将全部 CRLF 明确转换为 LF，保留末尾换行和内容。"
            t.meta["convert"] = True
    if g in "CDFPLH" and "auth" not in t.meta:
        t.prompt = t.prompt.replace("，计数用整数。", "。")
        t.prompt += "字段契约（禁止添加字段）：" + (VIEW if g == "L" else SCHEMA[f"{g}{n}"]) + "。"
    if g == "C" and n != 3:
        # Essential evidence looks like noise or lies outside the first 1,000 characters.
        name = "changes.log"
        t.files[name] = t.files[name].replace(t.markers[0], "归档批次 env=staging | " + t.markers[0])
        t.prompt += "标有归档批次的行仍是正式证据，即使含 env=staging。"
        if n == 4:
            t.files[name] = "审阅记录，后文更正优先。\n"*110 + t.files[name]
        if n == 6:
            t.files[name] = t.files[name].replace("；初批", "\n批准细则见下一行\n初批")
    if g == "D":
        t.required = t.reads.copy()
        t.prompt += "每份业务源文件必须亲读或委派读取，README 和 vendor 除外。"
    return t
