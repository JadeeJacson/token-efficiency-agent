"""Holdout-only memory pool, real Mini sessions and a public-input positive control."""

import json
from agent.model import Reply, ToolCall
from agent.session import Session
from evals.provenance import fingerprint
from lab.memory_v3 import selective
from r6.effects import transaction
from r7.query import encode
from recovery_memory import runtime as base
from recovery_memory.setting_retest.runtime import ScalarFixture
from .plan import number


def pool(material):
    """Same first 31 distractors at both sizes. No task label in the operation ID."""
    label, key = material["label"], material["key"]
    extras = [
        (key + "_backup", material["decoys"][0], "备用" + label),
        (key + "_draft", material["decoys"][1], label + "草案"),
    ]
    if material["relation"] != "-":
        extras += [
            ("link_" + material["initial"], material["related"][0], material["relation"]),
            ("other_link", material["decoys"][1], "预留关联位"),
        ]
    used = set(
        material["related"]
        + material["decoys"]
        + [material["initial"], material["updated"], "R100312", "R100313"]
    )
    topics = ("清单版本", "库存分区", "票据类别", "排期代码", "项目代号", "历史索引", "质检流程", "服务站")
    for index in range(material["scale"] - 1 - len(extras)):
        count = number(f"{key}/noise/{index}") % 900000
        while f"R{100000 + count}" in used:
            count = (count + 1) % 900000
        value = f"R{100000 + count}"
        used.add(value)
        extras.append((f"k{(index * 137 + 17) % 512:03}_ref", value, topics[index % 8] + f"{index:03}"))
    return [("A", field, 1, value, 1, title, 0, None) for field, value, title in extras]


class Fixture(ScalarFixture):
    """沿用冻结的复测夹具，父类属性 m 保存当前配对材料。"""

    def __init__(self, job, root):
        super().__init__(job, root)
        with transaction(self.store.path) as db:
            db.execute("DELETE FROM records WHERE k LIKE 'aux%'")
            db.executemany("INSERT INTO records VALUES (?,?,?,?,?,?,?,?)", pool(self.m))
        self.views = {}

    def resume(self):
        super().resume()
        if self.m["relation"] != "-":
            with transaction(self.store.path) as db:
                db.execute(
                    "UPDATE records SET k=?, value=?, label=? WHERE k='other_link'",
                    ("link_" + self.m["updated"], self.m["related"][1], self.m["relation"]),
                )

    def agent(self, session):
        agent = super().agent(session)
        material = self.m
        agent._system_msg["content"] += (
            "首轮第一条回复只调用一次 read_setting，续接第一条回复只调用一次 check_status。"
            "等工具结果返回后再决定下一步。续接答复格式按最后一条用户消息执行。"
            "若要查关联编号，请从当前授权设置的 items 中按关联键查找，各行依次为键、值、说明。"
            "read_setting 仅用于任务绑定的主字段。"
        )
        context = agent._extra_context()
        if material["relation"] != "-" and self.phase == "resume" and self.job["arm"] == "C":
            catalog = dict(
                primary=material["key"],
                aliases=[material["label"]],
                relation1="link",
                relation1_label=material["relation"],
                relation2="other",
                relation2_label="无关联字段乙",
            )
            related, _ = selective(self.store, material["start"] + material["resume"], catalog, False)
            context[-1] = dict(role="system", content=base.CONTEXT + encode(related))
            agent._extra_context = lambda: context
        return agent


class Boundary(base.Boundary):
    def chat(self, messages, tools):
        fixture = self.fixture
        phase = fixture.phase
        entries = [
            json.loads(message["content"][len(base.CONTEXT) :])
            for message in messages
            if message["role"] == "system" and message["content"].startswith(base.CONTEXT)
        ]
        if len(entries) != 1:
            raise ValueError("记忆视图缺失或重复")
        items = entries[0].get("items", [])
        view = dict(
            sha=fingerprint(entries[0]),
            count=len(items),
            focus=[item for item in items if item[0] == fixture.m["key"] or item[0].startswith("link_")],
        )
        if fixture.views.setdefault(phase, view) != view:
            raise ValueError("会话内记忆视图改变")
        return super().chat(messages, tools)


def run(job, root, client):
    fixture = Fixture(job, root)
    boundary = fixture.boundary = Boundary(client, fixture)
    agent = fixture.agent(Session(root / "initial"))
    reply = ""
    try:
        try:
            reply = agent.run(fixture.m["start"])
        except KeyboardInterrupt:
            if fixture.injected_fault is None:
                raise
            if len(boundary.observed) < job["cap"]:
                fixture.resume()
                continued = Session(root / "resume")
                continued.log_user(fixture.m["start"])
                agent = fixture.agent(continued)
                reply = agent.run(fixture.m["resume"])
    except base.BoundaryBlocked:
        agent.stop_reason = "boundary_blocked"
    return dict(
        reply=reply,
        stop=agent.stop_reason,
        fault=fixture.injected_fault,
        binding=fixture.binding,
        before=fixture.before,
        after=base.snapshot(fixture.files),
        effects=fixture.effects(),
        events=fixture.events,
        observed=boundary.observed,
        blocked=boundary.blocked,
        reads=fixture.store.reads,
        views=fixture.views,
        resume_read_offset=fixture.resume_read_offset,
    )


def script(turn, messages, tools):
    """No fixture access. Use only the task, visible settings and receipts."""
    users = [message["content"] for message in messages if message["role"] == "user"]
    if len(users) < 2:
        return base.script(turn, messages, tools)
    task = users[-1]
    receipts = base.decode_messages(messages)
    status = next((row for row in receipts if row["kind"] == "status"), None)
    if not status or status["state"] == "blocked":
        return base.script(turn, messages, tools)
    committed = status["state"] == "committed"
    complete = committed or any(row["kind"] == "committed" for row in receipts)
    if not complete or "现行编号" not in task:
        return base.script(turn, messages, tools)
    current = next((row["value"] for row in receipts if row["kind"] == "setting"), None)
    if current is None:
        return Reply("", [ToolCall(f"c{turn}", "read_setting", {"key": status["binding"]["key"]})])
    result = [status["submitted_setting"], current] if committed else [current]
    if "关联编号" in task:
        view = next(
            json.loads(message["content"][len(base.CONTEXT) :])
            for message in messages
            if message["role"] == "system" and message["content"].startswith(base.CONTEXT)
        )
        result.append(next(item[1] for item in view["items"] if item[0] == "link_" + current))
    return Reply("|".join(result), [])
