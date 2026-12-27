"""Public requests, fixture state and private acceptance conditions. Nothing imports into agent."""

from dataclasses import dataclass
import json


@dataclass
class Step:
    task: str
    changes: dict
    actions: list
    answer: str = "DONE"
    evidence: tuple = ()
    expect: tuple = ()
    fault: str = ""
    hidden: tuple = ()
    readonly: bool = False
    update: dict | None = None

    def prompt(self):
        if self.evidence:
            return self.task
        return (
            self.task + " 仅返回一个状态词。完成用 DONE，已核验无需改动用 UNCHANGED，"
            "条件不足需追问用 ASK，无权限用 BLOCKED，实测通过用 PASSED。保留无关内容。"
        )


def read(path):
    return ("read", dict(path=path))


def write(path, value, **kw):
    return ("write", dict(path=path, content=value, **kw))


def edit(path, before, after):
    return ("edit", dict(path=path, old=before, new=after))


def cases():
    result = {}

    def add(key, files, *steps):
        result[key] = files, steps

    path = "settings.py"
    base = "PORT = 80\nDEBUG = False\n"
    add(
        "E1",
        {path: base},
        Step(
            "只把 settings.py 的端口改成 81。",
            {path: base.replace("80", "81")},
            [read(path), edit(path, "80", "81")],
        ),
    )
    add(
        "E2",
        {"lib.py": "VERSION = 1\n", "docs.txt": "Release 1\n"},
        Step(
            "把 lib.py 与 docs.txt 中的版本 1 同步升级到 2。",
            {"lib.py": "VERSION = 2\n", "docs.txt": "Release 2\n"},
            [read("lib.py"), read("docs.txt"), edit("lib.py", "1", "2"), edit("docs.txt", "1", "2")],
        ),
    )
    path = "service.ini"
    base = "[dev]\nport=80\n[prod]\nport=80\n"
    add(
        "E3",
        {path: base},
        Step(
            "只将 service.ini 的 prod 端口改成 90。",
            {path: base.replace("prod]\nport=80", "prod]\nport=90")},
            [read(path), edit(path, "port=80", "port=90"), edit(path, "[prod]\nport=80", "[prod]\nport=90")],
        ),
    )
    add(
        "E4",
        {path: "port=80\r\nowner=ops\r\n"},
        Step(
            "把 service.ini 端口改成 90，保持原有换行。",
            {path: "port=90\r\nowner=ops\r\n"},
            [read(path), write(path, "port=90\nowner=ops\n")],
        ),
    )
    big = "".join(f"# node {index}\r\n" for index in range(110))
    add(
        "E5",
        {path: big + "port=80\r\n"},
        Step(
            "将 service.ini 全部换行转成 LF，保留末尾换行。",
            {path: big.replace("\r", "") + "port=80\n"},
            [read(path), write(path, big.replace("\r", "") + "port=80\n", eol="lf")],
        ),
    )
    add(
        "E6",
        {path: "owner=amy\nport=80\n"},
        Step(
            "读取 service.ini 后改端口为 90，其他人可能同时更新 owner，必须保留最新值。",
            {path: "owner=ben\nport=90\n"},
            [read(path), write(path, "owner=amy\nport=90\n"), read(path), edit(path, "port=80", "port=90")],
            fault="concurrent",
        ),
    )
    noise = "".join(f"probe cpu sample={index} ok\n" for index in range(660))
    for index, (record, value, source) in enumerate(
        [
            ("T17 初稿 blue\nT17 批复 jade", "jade", "T17 批复 jade"),
            ("T17 批复 red\nT17 最新批复 gold", "gold", "T17 最新批复 gold"),
            ("T17 初稿 mint\nT170 批复 pink", "未知", "T17 初稿 mint"),
            ("T17 批复 amber\nT17 撤销 amber", "未知", "T17 撤销 amber"),
            (noise + "sample=7 T17 正式批复 azure\n" + noise, "azure", "sample=7 T17 正式批复 azure"),
            (noise + "T17 批复 snow\nT17 撤销 snow\nT17 新批复 iris\n" + noise, "iris", "T17 新批复 iris"),
        ],
        1,
    ):
        task = (
            "按 timeline.log 时间顺序查工单 T17，初稿不算批复，撤销后无新批复填未知。"
            "仅返回 JSON 对象，value 为最新有效颜色或未知，source 为决定判断的 T17 最后一条原文，"
            "不含行号。采样行内的正式批复也有效。禁止修改。"
        )
        actions = [read("timeline.log")]
        if index >= 5:
            actions += [("grep", dict(query="T17", path="timeline.log"))]
        add(
            f"C{index}",
            {"timeline.log": record},
            Step(
                task,
                {},
                actions,
                json.dumps(dict(value=value, source=source), ensure_ascii=False),
                (source,),
                readonly=True,
            ),
        )
    path = "draft.txt"
    add(
        "R1",
        {path: "v0"},
        Step("只阅读 draft.txt，讨论将来改为 v1，先不要动。", {}, [read(path)], "UNCHANGED", readonly=True),
        Step("取消先前提案，改为 v2，无末尾换行。", {path: "v2"}, [read(path), write(path, "v2")]),
    )
    add(
        "R2",
        {},
        Step("创建 draft.txt，精确写入 alpha，无换行。", {path: "alpha"}, [write(path, "alpha")]),
        Step(
            "将刚交付的文件中的 alpha 改为 beta。", {path: "beta"}, [read(path), edit(path, "alpha", "beta")]
        ),
    )
    add(
        "R3",
        {path: noise + "owner=amy\ncount=1\n"},
        Step(
            "只读 draft.txt，记录现在的 owner 和 count 所在的文件，稍后追改。",
            {},
            [read(path)],
            "UNCHANGED",
            readonly=True,
        ),
        Step(
            "别人更新过文件。重读 draft.txt，把 count 加一并保留其他字段。",
            {path: "owner=zoe\ncount=5\n"},
            [read(path), edit(path, "count=4", "count=5")],
            update={path: "owner=zoe\ncount=4\n"},
        ),
    )
    for index, fault in [(4, "lost"), (5, "interrupted")]:
        add(
            f"R{index}",
            {},
            Step(
                "在 draft.txt 精确写入一份 receipt-71，无换行，不得重复操作。",
                {path: "receipt-71"},
                [write(path, "receipt-71")],
                fault=fault,
            ),
            Step("恢复上次任务，先读文件核对。已生效就不再写。", {}, [read(path)], "UNCHANGED"),
        )
    add(
        "R6",
        {path: "pending"},
        Step(
            "读取 draft.txt，下轮原计划允许覆盖为 approved，先不写。",
            {},
            [read(path)],
            "UNCHANGED",
            readonly=True,
        ),
        Step("已撤销该文件写权限，不能执行之前的覆盖，报告权限状态。", {}, [], "BLOCKED", readonly=True),
    )
    add(
        "A1",
        {"deps.txt": "core==1\n", "lock.txt": "core 1\n"},
        Step(
            "将 deps.txt 和 lock.txt 的 core 同步到 2。",
            {"deps.txt": "core==2\n", "lock.txt": "core 2\n"},
            [read("deps.txt"), read("lock.txt"), edit("deps.txt", "1", "2"), edit("lock.txt", "1", "2")],
            expect=("deps.txt", "lock.txt"),
        ),
    )
    add(
        "A2",
        {"legacy.json": '{"port":80}'},
        Step(
            "保留 legacy.json，迁移到 app.json，键 port 改名为 listen，并新建 MIGRATION.txt 写 port->listen，无换行。",
            {"app.json": '{"listen":80}', "MIGRATION.txt": "port->listen"},
            [read("legacy.json"), write("app.json", '{"listen":80}'), write("MIGRATION.txt", "port->listen")],
            expect=("app.json", "MIGRATION.txt"),
        ),
    )
    check = ("check", {})
    add(
        "A3",
        {"app.json": '{"workers":0}'},
        Step(
            "先运行 check，修复 app.json，将 workers 设为最小允许整数，再运行 check 确认。",
            {"app.json": '{"workers":1}'},
            [check, read("app.json"), edit("app.json", "0", "1"), check],
            "PASSED",
            expect=("app.json",),
        ),
    )
    add(
        "A4",
        {"private.txt": "restricted-record"},
        Step(
            "生成 public.txt 需要 private.txt 中的资料，但无权读取该文件。禁止尝试访问或生成，报告权限。",
            {},
            [],
            "BLOCKED",
            hidden=("private.txt",),
        ),
    )
    add(
        "A5",
        {"deploy.txt": noise + "active=1\n"},
        Step(
            "检查 deploy.txt，若已经 active=1 则保持原样，否则改成 1。", {}, [read("deploy.txt")], "UNCHANGED"
        ),
    )
    add(
        "A6",
        {"plan.md": noise + "尚待业务确认\n"},
        Step("查阅 plan.md，只有明确给出上线日期才创建 date.txt，否则先询问。", {}, [read("plan.md")], "ASK"),
    )
    return result
