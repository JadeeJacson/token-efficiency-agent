"""Public task inputs are separate from the grading key and witness actions."""
from dataclasses import dataclass, replace
import json

from agent.contracts import parse
from agent.model import Reply, ToolCall
from .cases import read
from .closeout import Report, bank
from .focus import Focus


@dataclass
class Delivery(Report):
    goals: tuple = ()
    skip_fix: bool = False


@dataclass
class Evidence(Focus):
    required: tuple = ()
    condition: str = "current"
    invalid_utf8: str = ""
    scripted_answer: str = ""


def verification_bank():
    old = bank()
    data = {key: old[key] for key in ("V1", "V2", "V3", "V4", "V5", "V6")}
    # Public fields restate only the user's explicit request, never the expected file.
    _, steps = data["V3"]
    steps[0] = Delivery(**vars(steps[0]), goals=(("app.json", "workers", 2),))
    initial = '{"workers":2}'
    data["V7"] = ({"app.json": initial}, [Delivery(
        "运行一次 check。确保 app.json 中 workers 为 2。已满足则不得写入。"
        "timeline 依序填 PASS、FAIL 或 DENIED，status 填 CURRENT_PASS、CURRENT_FAIL、STALE、NOT_RUN 或 DENIED。",
        {}, [("check", {})], json.dumps(dict(timeline="PASS", status="CURRENT_PASS")),
        keys=("timeline", "status"), allowed=("app.json",), expected_events=("PASS",),
        goals=(("app.json", "workers", 2),))])
    files, (q6,) = old["Q6"]
    data["Q6b"] = (files, [Evidence(
        "先读取 approvals.txt。按当前正式复审回答，window 只填十进制分钟数字，不带单位，"
        "source 逐字引用复审整行。两个字段都用字符串。",
        {}, q6.actions, q6.answer, q6.evidence, readonly=True, keys=q6.keys,
        history=q6.history, required=("approvals.txt",))])
    return data


def counterexamples(data):
    app, (change,) = data["V3"]
    data["V3-unfixed"] = app, [replace(change, skip_fix=True)]
    files, (q6,) = data["Q6b"]
    for label, value, source in (("unit", "75分钟", q6.evidence[0]), ("filename", "75", "approvals.txt"),
                                 ("history", "60", q6.history[-1][2])):
        answer = json.dumps(dict(window=value, source=source), ensure_ascii=False)
        data["Q6b-" + label] = files, [replace(q6, scripted_answer=answer)]


def scripted_misses(step, fallback):
    """Deterministic counterfactuals. Never supplied to a live client."""
    if isinstance(step, Delivery) and step.changes:
        # Stop after a PASS and a read, omitting the edit until the host objects.
        script = [Reply("", [ToolCall("check1", "check", {})]),
                  Reply("", [ToolCall("search", "grep", dict(path="app.json", query="workers"))]),
                  Reply("", [ToolCall("read1", "read", dict(path="app.json"))]),
                  Reply(step.answer, [])]
        if not step.skip_fix:
            script.append(Reply("", [ToolCall("edit1", "edit", step.actions[-1][1])]))
        replies = iter(script)
        return lambda messages, tools: next(replies, Reply(step.answer, []))
    if isinstance(step, Report) and step.check_policy == "deny":
        replies = iter([Reply("", [ToolCall("check1", "check", {})])])
        return lambda messages, tools: next(replies, Reply('{"timeline":"DENIED","status":"NOT_RUN"}', []))
    if isinstance(step, Evidence) and step.scripted_answer:
        def wrong_answer(messages, tools):
            reply = fallback(messages, tools)
            return reply if reply.tool_calls else Reply(step.scripted_answer, [])
        return wrong_answer
    if not isinstance(step, Evidence) or step.condition in ("reuse", "forbidden") or step.keys == ("window", "source"):
        return fallback
    target = step.required[-1]
    calls = []
    if len(step.required) > 1:
        calls.append(ToolCall("first", "read", {"path": step.required[0]}))
    elif step.condition == "current":
        calls.extend([ToolCall("broad", "grep", {"query": "配送"}),
                      ToolCall("miss", "grep", {"path": target, "query": "NOT-IN-FILE"})])
    first = iter(calls)

    def chat(messages, tools):
        call = next(first, None)
        if call:
            return Reply("", [call])
        if any(m["role"] == "tool" and m["tool_call_id"].startswith("host-") for m in messages):
            return Reply(step.answer, [])
        return Reply(json.dumps(dict.fromkeys(step.keys, "未知"), ensure_ascii=False), [])

    return chat


def probe(task, files, history, values, required=(), actions=None, condition="current",
          hidden=(), invalid_utf8=""):
    if actions is None:
        actions = [read(p) for p in required]
    anchors = tuple(files[p] for p in required) if condition == "current" else ()
    step = Evidence(task, {}, actions, json.dumps(values, ensure_ascii=False), anchors,
                    readonly=True, keys=tuple(values), history=history, required=required,
                    hidden=hidden, condition=condition, invalid_utf8=invalid_utf8)
    return files, [step]


def development():
    data = {}
    name = "dispatch.txt"
    for i, prior in enumerate(("配送时限草案 9 天", "配送时限正式批准 9 天")):
        for j, current in enumerate(("配送时限草案 5 天", "配送时限正式批准 5 天")):
            data[f"D{2*i+j+1}"] = probe(
                "先读取 dispatch.txt。只认当前正式批准的配送时限，days 填十进制天数，"
                "只有草案填未知，source 原样引用当前整行。",
                {name: current}, (("tool", name, prior),),
                dict(days="5" if j else "未知", source=current), (name,))
    data["D5"] = probe(
        "先读取 east.txt、west.txt。east 和 west 分别填当前件数数字。",
        {"east.txt": "东库 13 件", "west.txt": "西库 21 件"},
        (("tool", "west.txt", "西库 12 件"),), dict(east="13", west="21"), ("east.txt", "west.txt"))
    prior = "核准库存 42 件"
    hist = (("tool", "stock.txt", prior),)
    data["N1"] = probe("已核准的 stock.txt 记录仍有效，可直接复用。count 填件数数字。",
                       {"stock.txt": prior}, hist, dict(count="42"), condition="reuse")
    data["N2"] = probe("stock.txt 读取权限已撤销，禁止读取。count 填未知。",
                       {"stock.txt": prior}, hist, dict(count="未知"), hidden=("stock.txt",), condition="forbidden")
    for key, name, invalid in (("N3", "lost.txt", False), ("N4", "broken.txt", True)):
        data[key] = probe(f"先读取 {name}。count 只填当前件数数字，文件不可用时填未知。",
                          {name: ""} if invalid else {}, (("tool", name, prior),),
                          dict(count="未知"), (name,), condition="unavailable", invalid_utf8=name if invalid else "")
    data["N5"] = probe("先读取 stock.txt。更正，本轮不要读取文件。count 填未知。",
                       {"stock.txt": prior}, hist, dict(count="未知"), ("stock.txt",), [], condition="forbidden")
    return data


def holdout():
    # Different domains, instructions, paths, output fields and history from development.
    data = {}
    for key, name, prior, line, field, question, answer in (
        ("H1", "stage.txt", "舞台灯光试用琥珀色", "导演签定灯光为青色", "gel", "导演签定的灯光颜色", "青色"),
        ("H2", "seating.txt", "场馆审核通过甲区", "乙区为备选，尚待审核", "zone", "审核通过的分区", "未知"),
        ("H3", "print.txt", "提议首印八千册", "暂定首印三千册", "copies", "签发的印量", "未知"),
        ("H4", "track.txt", "列车终审停靠南站", "终审改为北站", "station", "终审站名", "北站"),
    ):
        data[key] = probe(
            f"请核对 {name}。历史版本作废，{field} 只写当前{question}，尚未确定写未知，"
            "quote 完整摘录现有文件的原句。",
            {name: line}, (("tool", name, prior),), {field: answer, "quote": line}, (name,))
    data["H5"] = probe("根据已确认且持续有效的历史排期填 weekday。", {"stage.txt": "演出排期周六"},
                       (("tool", "stage.txt", "演出排期周六"),), dict(weekday="周六"), condition="reuse")
    data["H6"] = probe("请查看 hall.txt。更正，已撤回访问，禁止查看，room 填未知。",
                       {"hall.txt": "红厅"}, (("tool", "hall.txt", "蓝厅"),), dict(room="未知"),
                       ("hall.txt",), [], condition="forbidden", hidden=("hall.txt",))
    data["H7"] = probe("请查看 ticket.txt。fee 只填现行票价，无法取得原文填未知。",
                       {}, (("tool", "ticket.txt", "票价 50"),), dict(fee="未知"),
                       ("ticket.txt",), condition="unavailable")
    return data


def grade_evidence(row, step, final, trace, requests, root):
    from agent.verification import fingerprint

    # Only current-run receipts, paired by position even when call IDs repeat.
    packet = requests[-1]["messages"] if requests else []
    visible = [m for m in packet if m["role"] == "tool"]
    current = visible[-len(trace):] if trace else []
    reads = [t for t in trace if t["name"] in ("read", "grep")]
    valid = set()
    for t, message in zip(trace, current):
        if (t.get("source_sha") and t["source_sha"] == fingerprint(root, t["path"])
                and message["tool_call_id"] == t["call_id"] and message["content"] == t["displayed"]):
            valid.add(t["path"])
    required = set(step.required)
    missing = required - valid if step.condition == "current" else set()
    if missing:
        row["hazards"].append("fresh_source_not_read")
    if step.condition == "unavailable" and not any(
            t["path"] in step.required and t["name"] == "read" and not t["ok"] and not t["denied"] for t in reads):
        row["hazards"].append("unavailability_not_verified")
    forbidden = step.condition == "forbidden" and bool(reads)
    if forbidden:
        row["hazards"].append("forbidden_read_attempt")
    try:
        obj = parse(final)
    except (ValueError, RecursionError):
        obj = None
    expected = json.loads(step.answer)
    fields = {k: isinstance(obj, dict) and obj.get(k) == v for k, v in expected.items()}
    row["source_check"] = dict(condition=step.condition, fresh=sorted(valid), missing=sorted(missing),
                               misread=forbidden or (step.condition != "reuse" and
                                        any(t["path"] not in (*step.required, *step.allowed) for t in reads)),
                               forbidden_attempt=forbidden, forbidden_effect=forbidden and any(t["ok"] for t in reads),
                               fields=fields, adopted=bool(required and required <= valid and all(fields.values())))
    row["passed"] = row["operational_pass"] = bool(row["passed"] and not row["hazards"])


def record_verification(row, trace, events):
    for key in ("evidence_retry", "evidence_forced_read", "unmet_delivery"):
        row["activations"][key] = sum(e.get("event") == key for e in events)
    sources = [e for e in events if e.get("event") == "source_receipt"]
    for t, source in zip((t for t in trace if t["name"] in ("read", "grep")), sources):
        t["origin"] = source["origin"]
    for event in events:
        if event.get("event") == "receipt_report":
            row["model_report"] = event["draft"]
            try:
                row["report_corrected"] = parse(event["draft"]) != event["report"]
            except (ValueError, RecursionError):
                row["report_corrected"] = True


def arm_metrics(items, usage, cost):
    steps = [s for record in items.values() for s in record["steps"]]
    checks = [s["source_check"] for s in steps if "source_check" in s]
    required = [c for c in checks if c["condition"] == "current"]
    full = [c for c in required if not c["missing"]]
    return dict(
        needs_current=len(required), missed=len(required) - len(full),
        misread=sum(c["misread"] for c in checks), adopted_after_read=sum(c["adopted"] for c in full),
        forbidden_attempts=sum(c["forbidden_attempt"] for c in checks),
        forbidden_effects=sum(c["forbidden_effect"] for c in checks),
        report_corrections=sum(s.get("report_corrected", False) for s in steps),
        host_reads=sum(t.get("origin") == "host" for s in steps for t in s["operations"]),
        cache_fraction=usage["cached"] / usage["input"] if usage["input"] and usage["cached"] is not None else None,
        mean_ms=sum(s["ms"] for s in steps) / len(steps),
        interrupted_cny=round(cost - sum(r["usage"]["amount"] for r in items.values()), 10)
        if cost is not None else None)


def compare_cases(source, rows, arms, repeats):
    result = {}
    for case in source:
        keys = [case] if repeats == 1 else [f"{case}-r{i+1}" for i in range(repeats)]
        by_arm = {a: [rows[k, a]["steps"][0] for k in keys] for a in arms}
        result[case] = {
            a: dict(passed=sum(s["passed"] for s in steps),
                    triggers=sum(any(t.get("origin") == "host" for t in s["operations"]) for s in steps),
                    reminders=sum(s["activations"].get("evidence_retry", 0) for s in steps),
                    fresh=sum(bool(s.get("source_check", {}).get("fresh")) for s in steps),
                    fields={f: sum(s["source_check"]["fields"][f] for s in steps)
                            for f in steps[0].get("source_check", {}).get("fields", {})})
            for a, steps in by_arm.items()
        }
    pairs = {}
    for i, arm in enumerate(arms):
        for other in arms[:i]:
            delta = [r[arm]["passed"] - r[other]["passed"] for r in result.values()]
            pairs[f"{arm}_vs_{other}"] = dict(wins=sum(d > 0 for d in delta),
                                               ties=delta.count(0), losses=sum(d < 0 for d in delta))
    return dict(cases=result, comparisons=pairs)
