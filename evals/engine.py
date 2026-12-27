"""文件任务和实验矩阵共用的单题执行、证据、判分及落盘。"""

import json
import re
import time
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.loop import Agent
from agent.metrics import elapsed, sums, tokens
from agent.session import Session
from agent.tools import MAX_OUTPUT_CHARS, ReadTool, ToolContext, WriteTool
from lab.runtime import Experiment, Halt
from . import provenance as pv
from .report import summary
from .tasks import FixturePolicy, assess, fixture_prompt, fixture_tools
from .suites.v2_1_dev import dimensions as v2_dimensions


class StablePaths:
    """只替换工具反馈中的临时目录前缀，避免不同 trial 的路径影响上下文。"""

    def run(self, args, ctx):
        return super().run(args, ctx).replace(str(ctx.cwd / args["path"]), args["path"])


class FixtureRead(StablePaths, ReadTool):
    pass


class FixtureWrite(StablePaths, WriteTool):
    pass


def atomic(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def save_report(folder, report, count):
    """每个批次或策略组均按已完成的 trial 增量保存。"""
    rows = report["trials"]
    report["complete"] = len(rows) == count
    report["summary"] = summary(rows, report["config"].get("prices"))
    atomic(folder / "report.json", report)


@contextmanager
def workspace(model, session, task, cfg, limits, factory=Experiment):
    """两个环境只负责提供 Agent、工作区与动作记录。"""
    if cfg is not None:
        agent = factory(model, session, task, cfg)
        yield agent, agent.files, agent.actions
        return
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, text in task["files"].items():
            (root / name).write_text(text, encoding="utf-8")
        mode = limits.get("read_delivery", "legacy")
        policy = FixturePolicy(task["files"], mode)
        ctx = ToolContext(root, lambda _: False, output_chars=limits.pop("output_chars", MAX_OUTPUT_CHARS))
        agent = Agent(model, session, policy, ctx, system_prompt=fixture_prompt(mode), **limits)
        agent.register(FixtureRead())
        agent.register(FixtureWrite())
        files = {}
        try:
            yield agent, files, policy.actions
        finally:
            files.update(
                {path.name: path.read_text(encoding="utf-8") for path in root.iterdir() if path.is_file()}
            )


def evidence(records, actions):
    """v3 用回执确认上批工具文本进入请求。旧轨迹保留原行号判定。"""
    steps, awaiting, origins = [], [], {}
    actions = iter(actions)
    pending = None
    batch = position = 0
    receipts = False
    for event in records:
        kind = event.get("event")
        if kind in ("start", "end", "stage", "model"):
            if kind == "start":
                # 真实工作区每个 run 独立。Lab 可在同一 trial 的多个阶段间保留引用。
                if "read_delivery" in event.get("limits", {}):
                    origins.clear()
                receipts = event.get("trace_version", 1) >= 3
            if kind == "model":
                batch += 1
                sent = event.get("request", {}).get("prior_observations", [])
                for index, expected, step in awaiting:
                    step["ok"] = index < len(sent) and sent[index] == expected
            awaiting.clear()
            position = 0
            pending = None
        elif kind == "policy":
            pending = next(actions, None)
            call_id, content, delivery = event["call_id"], "", {}
        elif pending and kind in ("result_policy", "recovery") and event["call_id"] == call_id:
            delivery = event
        elif pending and event.get("t") == "tool" and event["msg"]["tool_call_id"] == call_id:
            content = event["msg"]["content"]
        elif kind == "tool":
            # 未知工具没有 policy 事件，仍占据请求中的一个观察位置。
            index = position
            position += 1
            if not pending:
                continue
            tool, path, allowed = pending
            pending = None
            ok = allowed and event["call_id"] == call_id and event["status"] == "ok"
            if tool in ("write", "edit"):
                steps.append(dict(tool=tool, path=path, batch=batch, ok=ok))
            elif not receipts and tool == "read":
                steps.append(
                    dict(tool=tool, path=path, batch=batch, ok=ok and bool(re.search(r"(?m)^\d+\t", content)))
                )
            elif receipts and tool in ("read", "fetch"):
                ref = delivery.get("ref")
                if tool == "read":
                    if ok and ref and delivery.get("source") == path:
                        origins[ref] = path
                else:
                    if not ref or ref != path or ref not in origins or delivery.get("source") != origins[ref]:
                        continue
                    path = origins[ref]
                step = dict(tool="read", path=path, batch=batch, ok=False, via=tool)
                steps.append(step)
                expected = delivery.get("accounted_chars", delivery.get("delivered_chars"))
                if ok and call_id and content and delivery.get("read_data") and len(content) == expected:
                    awaiting.append((index, call_id, step))
    return steps


def fixture_metrics(records):
    """文件评测只统计读取及恢复，写入确认不占读取交付量。"""
    results = [
        record for record in records if record.get("event") == "result_policy" and record["name"] == "read"
    ]
    tools = [
        record for record in records if record.get("event") == "tool" and record["name"] in ("read", "fetch")
    ]
    totals = {
        "result_" + key: sum(result[key] for result in results)
        for key in ("original_chars", "retained_chars", "metadata_chars", "visible_chars", "omitted_chars")
    }
    return dict(
        **totals,
        result_metrics_version=2,
        result_events=len(results),
        preview_refs=sum(bool(result.get("ref")) for result in results),
        delivered_chars=sum(tool["chars"] for tool in tools),
        fetch_calls=sum(tool["name"] == "fetch" for tool in tools),
        fetch_success=sum(
            record.get("event") == "recovery" and record.get("tool") == "fetch" and record.get("found", False)
            for record in records
        ),
    )


def run_trial(model, task, number, folder, *, cfg=None, factory=Experiment, **limits):
    """cfg 指定实验策略。未指定时用 Agent 的真实文件工具。"""
    fixture = cfg is None
    files, actions = {}, []
    session = Session(folder / "traces")
    start = time.perf_counter()
    answer, stop, error, predictions = "", "error", None, []
    stage_answers, stage_stops = [], []
    agent = None
    try:
        if not fixture and "function" in task:
            # 单轮函数预测，永不执行外部函数。和多轮 Agent 分开统计。
            fn = dict(task["function"])
            if cfg.description == "brief":
                fn["description"] = fn["name"]
            session.log_user(task["prompt"])
            reply = model.chat(session.messages, [{"type": "function", "function": fn}])
            predictions = [asdict(call) for call in reply.tool_calls]
            session.log_meta(
                event="model",
                usage=reply.usage,
                ms=elapsed(start),
                turn=1,
                returned_model=reply.returned_model,
                predictions=predictions,
                first_delta_ms=getattr(model, "first_delta_ms", None),
                attempts=getattr(model, "attempts", 1),
            )
            stop = reply.finish_reason if reply.finish_reason in ("length", "content_filter") else "final"
        else:
            with workspace(model, session, task, cfg, limits, factory) as (agent, files, actions):
                if task.get("stages"):
                    stage_answers, stage_stops = agent.run_episode(task["stages"])
                    answer = stage_answers[-1] if stage_answers else ""
                else:
                    answer = agent.run(task["prompt"])
                    stage_answers, stage_stops = [answer], [agent.stop_reason]
                stop = agent.stop_reason
    except Halt as exc:
        stop = str(exc)
        session.log_meta(event="halt", reason=stop)
    except RuntimeError as exc:
        error = str(exc)
        session.log_meta(event="request_failed", message=error)
    records = [json.loads(line) for line in session.path.read_text(encoding="utf-8").splitlines()]
    calls = [record for record in records if record.get("event") in ("model", "child", "summary")]
    main_calls = [record for record in records if record.get("event") == "model"]
    tools = [record for record in records if record.get("event") == "tool"]
    mode = limits.get("read_delivery", "legacy")
    known = fixture_tools(mode) if fixture else (list(agent.tool_names) if agent else [])
    result = dict(
        stop=stop,
        answer=answer,
        calls=predictions,
        stage_answers=stage_answers,
        stage_stops=stage_stops,
        tool_names=[tool["name"] for tool in tools],
        known_tool_names=known,
        actions=actions,
        deleted=sorted(task["files"].keys() - files.keys()),
        changes={key: value for key, value in files.items() if task["files"].get(key) != value},
    )
    if not fixture and agent:
        result.update(read_sequence=agent.read_sequence, read_ok=agent.read_ok, read_failed=agent.read_failed)
    if task.get("read_before_write"):
        result["evidence"] = evidence(records, actions)
    checks = assess(task, result, fixture=fixture)
    if fixture:
        # 保留旧文件报告的字段名，历史复核程序仍可读取。
        result["changed"] = result.pop("changes")
        result["read_delivery"] = mode
    passed = all(ok is not False for ok in checks.values()) and error is None
    snapshot = folder / "outcomes" / session.path.name.replace(".jsonl", ".json")
    snapshot.parent.mkdir(exist_ok=True)
    atomic(snapshot, result)
    role_events = {
        "main": main_calls,
        "summary": [call for call in calls if call["event"] == "summary"],
        "child": [call for call in calls if call["event"] == "child"],
    }
    policy = fixture_metrics(records) if fixture else (agent.policy_metrics() if agent else {})
    return dict(
        **pv.details(records, task, agent),
        run_id=records[0].get("run_id"),
        id=task["id"],
        group=task["group"],
        trial=number,
        checks=checks,
        family=task.get("family"),
        layer=task.get("layer"),
        difficulty=task.get("difficulty"),
        axes=task.get("axes"),
        suite_version=task.get("suite_version"),
        dimensions=v2_dimensions(checks) if task.get("suite_version") else None,
        policy=policy,
        role_tokens={
            role: sums([tokens(event["usage"]) for event in events]) for role, events in role_events.items()
        },
        main_turns=len(main_calls),
        summary_calls=len(role_events["summary"]),
        trace=session.path.relative_to(folder).as_posix(),
        outcome=snapshot.relative_to(folder).as_posix(),
        stop=stop,
        error=error,
        passed=passed,
        status="error" if error else "pass" if passed else "fail",
        ms=elapsed(start),
        turns=len(calls),
        tools=len(tools),
        hits=dict(agent.hits) if not fixture and agent else {},
        tool_errors=sum(tool["status"] == "error" for tool in tools),
        denied=sum(tool["status"] == "denied" for tool in tools),
        repeated_turns=len({tool["turn"] for tool in tools if tool["repeated"]}),
        warnings=sum(bool(call.get("warning")) for call in calls),
        truncated=sum(tool["truncated"] for tool in tools),
        child_calls=len(role_events["child"]),
        returned_models=sorted({call["returned_model"] for call in calls if call.get("returned_model")}),
        tokens=sums([tokens(call["usage"]) for call in calls]),
    )
