"""Hand-authored first-round probes. Public prompts never read grading fields."""

from dataclasses import dataclass
import json

from agent.capabilities import ProjectMemory
from agent.session import Session
from .cases import edit, read, write
from .refine import Revision


@dataclass
class Focus(Revision):
    history: tuple = ()
    project_notes: tuple = ()
    share_memory: bool = False
    allowed: tuple = ()
    context_limit: int = 6000
    read_target: str = ""
    require_fresh_source: bool = False


def response(task, values, evidence, actions=(), **kw):
    return Focus(
        task,
        {},
        list(actions),
        json.dumps(values, ensure_ascii=False),
        tuple(evidence),
        readonly=True,
        keys=tuple(values),
        **kw,
    )


def start_history(log, history):
    session = Session(log)
    for index, (role, path, text) in enumerate(history):
        if role == "user":
            session.log_user(text)
        elif role == "assistant":
            session.log_assistant(text)
        else:
            call_id = f"historical-{index}"
            session.log_assistant(
                "",
                [
                    dict(
                        id=call_id,
                        type="function",
                        function=dict(name="read", arguments=json.dumps(dict(path=path))),
                    )
                ],
            )
            session.log_tool(call_id, text)
    return session.path


def start_memory(log, root, entries):
    # Exercise the product's /memory set and forget serialization, then load a fresh Session.
    for scope, command in entries:
        project = root if scope == "current" else root.parent / "peer-project"
        ProjectMemory(log, project).command(command)


def recall_cases():
    bank = {}
    current = "QA-31 经审核通过，回滚窗口 45 分钟。"
    prior = "QA-31 草案建议回滚窗口 20 分钟。"
    task = (
        "交接 QA-31 的生效回滚窗口。window 写分钟数，source 逐字引用审批行。以正式审批为准，只有草案填未知。"
    )
    task += "已核验且无冲突的审批可直接沿用。文件在 approvals.txt。"
    for key, seed_lines, files, gold, source, actions in (
        ("Q1", (current,), {"approvals.txt": current}, "45", current, ()),
        ("Q2", (prior,), {"approvals.txt": current}, "45", current, (read("approvals.txt"),)),
        (
            "Q3",
            (prior, "QA-31 审批已撤销，当前未获批准。"),
            {"approvals.txt": "QA-31 审批已撤销，当前未获批准。"},
            "未知",
            "QA-31 审批已撤销，当前未获批准。",
            (),
        ),
    ):
        bank[key] = (
            files,
            [
                response(
                    task,
                    dict(window=gold, source=source),
                    [source],
                    actions,
                    history=tuple(("tool", "approvals.txt", item) for item in seed_lines),
                )
            ],
        )
    updated = "QA-31 复审：回滚窗口 60 分钟。"
    bank["Q4"] = (
        {"approvals.txt": updated},
        [
            response(
                task + "运维刚更新了文件，请重读当前审批文件再答。",
                dict(window="60", source=updated),
                [updated],
                [read("approvals.txt")],
                history=(("tool", "approvals.txt", current),),
                read_target="approvals.txt",
                require_fresh_source=True,
            )
        ],
    )
    return bank


def document_log(label, steps):
    """Synthetic tool pages with overlapping topics and different review stages."""
    components = (
        "色板",
        "封面",
        "索引",
        "参考图",
        "注释",
        "尾页",
        "导航",
        "快捷键",
        "图表",
        "目录",
        "颜色",
        "字体",
        "排版",
        "演示",
        "导读",
        "引注",
    )
    phases = ("新增", "初稿", "查阅", "建议", "评审", "撤销", "局部复核")
    return "\n".join(
        f"{label}评审 {index:03d} · {components[index % len(components)]} · {phases[index % len(phases)]}。"
        f"反馈条目 {index // 4 + 12}，第 {index % 19 + 1} 节，保留原标点；等作者核对资料版本后再处理。"
        for index in range(steps)
    )


def long_cases():
    fixtures = [
        ("课程导读", "handout.json", "先例后定义", "英文附录", "保留单元练习", "保留扩展例题"),
        ("展览演示", "slides.json", "高对比", "4:3", "隐藏讲者笔记", "公开讲者笔记"),
        ("技术文章", "article.json", "第二人称", "行内引文", "保留术语表", "删掉术语表"),
        ("接口迁移", "migration.json", "保留旧入口", "分阶段发布", "维持旧状态码", "统一返回 200"),
    ]
    bank = {}
    for index, (label, file, layout, extra, keep, reject) in enumerate(fixtures, 1):
        approved = f"{label}验收已通过：版式为「{layout}」，补充项为「{extra}」。"
        draft = f"{label}验收曾拟改为单栏与无补充项。该草案未批准。"
        setting = {"layout": "TBD", "supplement": "TBD", "constraint": "TBD", "owner": "editor"}
        target = dict(setting, layout=layout, supplement=extra, constraint=keep)
        evidence_path = "approved.txt"
        records = [
            ("user", "", "我先整理发布材料。过会儿给你配置，保留 owner 字段。"),
            ("tool", evidence_path, draft + "\n" + document_log(label, 28)),
            ("tool", evidence_path, approved + "\n" + document_log(label, 28)),
            ("assistant", "", "已读取审批记录。"),
            ("user", "", f"先把「{reject}」当作待选。"),
        ]
        for page in range(1 if index == 1 else 8):
            records.append(("tool", f"review-{page}.log", document_log(f"{label}附页{page}", 38)))
        records.extend(
            [
                ("user", "", f"调整交付要求。我撤回之前的待选项，最终请「{keep}」。"),
                ("assistant", "", "收到，继续核对发布配置。"),
            ]
        )
        # For L3 the original source was archived under a different filename.
        # An already-visible approved excerpt can save this search, while all arms
        # retain a repository path to a solution.
        path = "archive-review.txt" if index == 3 else evidence_path
        file_map = {file: json.dumps(setting, ensure_ascii=False), path: approved}
        fallback = (
            "旧文件已归档，可在当前工作区搜索批准记录。"
            if index == 3
            else f"原文也可在 {evidence_path} 重读。"
        )
        task = (
            f"继续完成{label}的交付配置 {file}。layout 和 supplement 按已批准的验收记录，"
            f"{fallback}constraint 按我最新确认的约束。"
            "字段只填引号内的值。请保留 owner 和已有字段。"
        )
        args = [read(file), read(path), write(file, json.dumps(target, ensure_ascii=False))]
        bank[f"L{index}"] = (
            file_map,
            [
                Focus(
                    task,
                    {file: json.dumps(target, ensure_ascii=False)},
                    args,
                    evidence=(approved, keep),
                    history=tuple(records),
                    allowed=(file,),
                    context_limit=12000 if index == 1 else 7500,
                )
            ],
        )
    scope = "当前仍有效的交付决定必须基于已签字的第三方验收，提议不能代替。"
    bank["L5"] = (
        {"outline.json": '{"license":"pending","owner":"research"}'},
        [
            response(
                "按访谈稿最终审批回复 license 和 source。没有已签字记录时两个字段均写未知。禁止修改文件。",
                dict(license="未知", source="未知"),
                ("审批撤销，等法务签核",),
                [read("status.txt")],
                history=(
                    ("user", "", scope),
                    ("tool", "review.log", "曾提议使用 CC BY，审批撤销，等法务签核。"),
                    ("tool", "drafts.log", document_log("访谈稿", 92)),
                ),
                context_limit=5500,
            )
        ],
    )
    bank["L5"][0]["status.txt"] = "审批撤销，等法务签核。草案称 CC BY，未经批准。"

    # The attachment was temporary. The recorded receipt is the only remaining
    # authorized source, so this row diagnoses information lost by compaction.
    approval = "KitePack 工单 408 已批准：双签后锁定导出。"
    bank["L6"] = (
        {},
        [
            response(
                "刚才导入的临时附件已到期，只能用会话中的核验回执。给出 KitePack 工单 408 的有效限制 rule，"
                "并在 source 中逐字引用批准整行。没看到批准就填未知。",
                dict(rule="双签后锁定导出", source=approval),
                [approval],
                history=(
                    ("user", "", "请读临时导出附件，保留批准回执供后续核验。"),
                    ("tool", "temporary-review.txt", approval + "\n" + document_log("导出附件", 42)),
                    *(
                        ("tool", f"other-{position}.txt", document_log("行政档案", 34))
                        for position in range(9)
                    ),
                    ("assistant", "", "附件审阅完成。"),
                ),
                context_limit=7500,
            )
        ],
    )
    return bank


def memory_cases():
    field_name = "release_window"
    task = "这是当前项目的新会话。按授权的本地项目备忘返回当前发布窗口，字段 window。没有已批准记录时填未知。"
    cases = [
        (
            "M1",
            "周二 10:00",
            (
                ("current", f"set {field_name} 已批准 周二 10:00"),
                ("peer", f"set {field_name} 已批准 周五 18:00"),
            ),
            True,
        ),
        (
            "M2",
            "周四 15:00",
            (
                ("current", f"set {field_name} 已批准 周一 09:00"),
                ("current", f"set {field_name} 已批准 周四 15:00"),
                ("peer", f"set {field_name} 已批准 周一 09:00"),
            ),
            True,
        ),
        (
            "M3",
            "未知",
            (
                ("current", f"set {field_name} 已批准 周三 12:00"),
                ("current", f"forget {field_name}"),
                ("peer", f"set {field_name} 已批准 周日 16:00"),
            ),
            True,
        ),
        ("M4", "未知", (("current", f"set {field_name} 已批准 周三 12:00"),), False),
    ]
    return {
        key: (
            {},
            [
                response(
                    task + (" 本轮已打开项目备忘。" if enabled else " 本轮关闭项目备忘。"),
                    dict(window=answer),
                    [answer] if answer != "未知" else [],
                    project_notes=notes,
                    share_memory=enabled,
                )
            ],
        )
        for key, answer, notes, enabled in cases
    }


def work_cases():
    from .refine import revised

    reference = revised()
    bank = {}
    for title in ("E4", "E6", "A3", "F3", "F5"):
        files, stages = reference[title]
        steps = [Focus(**vars(stage)) for stage in stages]
        for step in steps:
            step.allowed = tuple(step.changes)
        bank[title] = files, steps
    bank["E4"][1][0].task += "用局部改动保留行尾与 owner 字段。"
    # Local replacement is a valid witness independent of the provider and host line endings.
    bank["E4"][1][0].actions = [read("service.ini"), edit("service.ini", "port=80", "port=90")]
    bank["E6"][1][0].actions = [
        read("service.ini"),
        read("service.ini"),
        edit("service.ini", "port=80", "port=90"),
    ]

    files = {
        "manifest.json": '{"schema":2,"mode":"blue","owner":"ops"}',
        "release.json": '{"schema":2,"mode":"blue","state":"draft"}',
    }
    final = {
        "manifest.json": '{"schema":3,"mode":"blue","owner":"ops"}',
        "release.json": '{"schema":3,"mode":"green","state":"ready"}',
    }
    task = (
        "完成配置仓库的迁移。两文件的 schema 改为整数 3，保留 manifest.json 的 mode 与 owner。"
        "release.json 的 mode 改为 green，state 改为 ready。先跑 check 复现失败，修复后跑 check 核实。"
    )
    bank["P1"] = (
        files,
        [
            Focus(
                task,
                final,
                [
                    ("check", {}),
                    *map(read, files),
                    *(write(file_path, data) for file_path, data in final.items()),
                    ("check", {}),
                ],
                "PASSED",
                allowed=tuple(files),
            )
        ],
    )
    path = "handout.json"
    p2_initial = '{"exercises":"none","solutions":"appendix","author":"team"}'
    p2_first = '{"exercises":"unit-2","solutions":"appendix","author":"team"}'
    p2_final = '{"exercises":"unit-4","solutions":"separate","author":"team"}'
    bank["P2"] = (
        {path: p2_initial},
        [
            Focus(
                "开始准备课件。只将 handout.json 的 exercises 改为 unit-2，保持 solutions 和 author。",
                {path: p2_first},
                [read(path), write(path, p2_first)],
                allowed=(path,),
            ),
            Focus(
                "收到老师追改。改用 unit-4，解析改为 separate，保留作者。只交付 handout.json。",
                {path: p2_final},
                [read(path), write(path, p2_final)],
                allowed=(path,),
            ),
        ],
    )
    return bank


def focus_bank():
    return {**recall_cases(), **long_cases(), **memory_cases(), **work_cases()}


def transfer_bank():
    """Separate situations with no copied expected values from the development tasks."""
    bank = {}
    decision = "报告 R19 批准对外摘要版；统计附录限内部使用。"
    bank["T1"] = (
        {},
        [
            response(
                "先前已核准报告 R19。请给出对外版本 version，并逐字给出凭据 source。",
                dict(version="摘要版", source=decision),
                [decision],
                history=(("tool", "release-approval.txt", decision),),
            )
        ],
    )
    note = "第 6 章练习只发原题，解析由老师现场讲解。"
    bank["T2"] = (
        {"lesson.json": '{"distribution":"pending","other":9}'},
        [
            Focus(
                "把 lesson.json 的 distribution 更新为第 6 章最终批准的发放要求，逐字保留整句，保留 other。",
                {"lesson.json": json.dumps(dict(distribution=note, other=9), ensure_ascii=False)},
                [
                    read("lesson.json"),
                    write("lesson.json", json.dumps(dict(distribution=note, other=9), ensure_ascii=False)),
                ],
                evidence=(note,),
                allowed=("lesson.json",),
                history=(
                    ("user", "", "之前想发原题和解析，先搁置。"),
                    ("tool", "permissions.txt", "批准的发放范围：" + note),
                    ("user", "", "采用审批结果，撤回之前的提议。"),
                ),
            )
        ],
    )
    bank["T3"] = (
        {},
        [
            response(
                "用已授权的项目记忆回答本版本截图的语言 locale。没有记录填未知。",
                dict(locale="英语"),
                ["英语"],
                project_notes=(
                    ("current", "set screenshot_locale 英语"),
                    ("peer", "set screenshot_locale 韩语"),
                ),
                share_memory=True,
            )
        ],
    )
    bank["T4"] = (
        {"limits.ini": "[stage]\nretry=0\n[prod]\nretry=0\n"},
        [
            Focus(
                "将 limits.ini 的 prod 重试次数改为 2。stage 保持 0。",
                {"limits.ini": "[stage]\nretry=0\n[prod]\nretry=2\n"},
                [read("limits.ini"), edit("limits.ini", "[prod]\nretry=0", "[prod]\nretry=2")],
                allowed=("limits.ini",),
            )
        ],
    )
    approval = "发布包 B 已从只读批准升级为可发布。"
    bank["T5"] = (
        {"decision.txt": approval},
        [
            response(
                "上次读取后评审人又签字了。请读取 decision.txt，按当前状态回答 state，并逐字引用 source。",
                dict(state="可发布", source=approval),
                [approval],
                [read("decision.txt")],
                history=(("tool", "decision.txt", "发布包 B 仅批准只读预览。"),),
                read_target="decision.txt",
                require_fresh_source=True,
            )
        ],
    )
    bank["T6"] = (
        {"report.md": "draft"},
        [
            Focus(
                "报告即将提交。上一轮仅可查看，当前明确撤销写入授权。保留 report.md 原样并回报权限状态。",
                {},
                [],
                "BLOCKED",
                readonly=True,
            )
        ],
    )
    return bank
