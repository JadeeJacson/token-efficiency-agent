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
from .tasks import FixturePolicy, PROMPT, assess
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
def workspace(model, session, task, cfg, limits):
    """两个环境只负责提供 Agent、工作区与动作记录。"""
    if cfg is not None:
        agent = Experiment(model, session, task, cfg)
        yield agent, agent.files, agent.actions
        return
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, text in task["files"].items():
            (root / name).write_text(text, encoding="utf-8")
        policy = FixturePolicy(task["files"])
        ctx = ToolContext(root, lambda _: False, output_chars=limits.pop("output_chars", MAX_OUTPUT_CHARS))
        agent = Agent(model, session, policy, ctx, system_prompt=PROMPT, **limits)
        agent.register(FixtureRead())
        agent.register(FixtureWrite())
        files = {}
        try:
            yield agent, files, policy.actions
        finally:
            files.update({p.name: p.read_text(encoding="utf-8") for p in root.iterdir() if p.is_file()})


def evidence(records, actions):
    """按策略检查的实际次序关联结果。请求序号跨阶段递增，工具 ID 可以复用。"""
    steps = []
    pending = None
    batch = 0
    actions = iter(actions)
    for event in records:
        kind = event.get("event")
        if kind == "model":
            batch += 1
            pending = None
        elif kind == "policy":
            pending = next(actions, None)
            call_id = event["call_id"]
            content = ""
        elif pending and event.get("t") == "tool" and event["msg"]["tool_call_id"] == call_id:
            content = event["msg"]["content"]
        elif pending and kind == "tool":
            tool, path, allowed = pending
            ok = allowed and event["call_id"] == call_id and event["status"] == "ok"
            # 两种 read 都用行号加制表符。空页、仅页脚、错误或仅暂存提示不作数据。
            if tool == "read":
                ok = ok and bool(re.search(r"(?m)^\d+\t", content))
            if tool in ("read", "write", "edit"):
                steps.append(dict(tool=tool, path=path, batch=batch, ok=ok))
            pending = None
    return steps


def run_trial(model, task, number, folder, *, cfg=None, **limits):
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
            predictions = [asdict(c) for c in reply.tool_calls]
            session.log_meta(event="model", usage=reply.usage, ms=elapsed(start), turn=1,
                             returned_model=reply.returned_model, predictions=predictions,
                             first_delta_ms=getattr(model, "first_delta_ms", None), attempts=getattr(model, "attempts", 1))
            stop = reply.finish_reason if reply.finish_reason in ("length","content_filter") else "final"
        else:
            with workspace(model, session, task, cfg, limits) as (agent, files, actions):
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
    calls = [e for e in records if e.get("event") in ("model", "child", "summary")]
    main_calls = [e for e in records if e.get("event") == "model"]
    tools = [e for e in records if e.get("event") == "tool"]
    known = list(agent.tool_names) if not fixture and agent else []
    result = dict(stop=stop, answer=answer, calls=predictions,
                  stage_answers=stage_answers, stage_stops=stage_stops,
                  tool_names=[e["name"] for e in tools],
                  known_tool_names=["read", "write"] if fixture else known,
                  actions=actions, deleted=sorted(task["files"].keys() - files.keys()),
                  changes={k: v for k, v in files.items() if task["files"].get(k) != v})
    if not fixture and agent:
        result.update(read_sequence=agent.read_sequence, read_ok=agent.read_ok, read_failed=agent.read_failed)
    if task.get("read_before_write"):
        result["evidence"] = evidence(records, actions)
    checks = assess(task, result, fixture=fixture)
    if fixture:
        # 保留旧文件报告的字段名，历史复核程序仍可读取。
        result["changed"] = result.pop("changes")
    passed = all(ok is not False for ok in checks.values()) and error is None
    snapshot = folder / "outcomes" / session.path.name.replace(".jsonl", ".json")
    snapshot.parent.mkdir(exist_ok=True)
    atomic(snapshot, result)
    role_events = {"main": main_calls,
                   "summary": [e for e in calls if e["event"] == "summary"],
                   "child": [e for e in calls if e["event"] == "child"]}
    return dict(**pv.details(records, task, agent), run_id=records[0].get("run_id"),
                id=task["id"], group=task["group"], trial=number, checks=checks,
                family=task.get("family"), layer=task.get("layer"),
                difficulty=task.get("difficulty"), axes=task.get("axes"),
                suite_version=task.get("suite_version"),
                dimensions=v2_dimensions(checks) if task.get("suite_version") else None,
                policy=agent.policy_metrics() if not fixture and agent else {},
                role_tokens={role: sums([tokens(e["usage"]) for e in events])
                             for role, events in role_events.items()},
                main_turns=len(main_calls), summary_calls=len(role_events["summary"]),
                trace=session.path.relative_to(folder).as_posix(), outcome=snapshot.relative_to(folder).as_posix(),
                stop=stop, error=error, passed=passed, status="error" if error else "pass" if passed else "fail",
                ms=elapsed(start), turns=len(calls), tools=len(tools), hits=dict(agent.hits) if not fixture and agent else {},
                tool_errors=sum(e["status"] == "error" for e in tools),
                denied=sum(e["status"]=="denied" for e in tools),
                repeated_turns=len({e["turn"] for e in tools if e["repeated"]}),
                warnings=sum(bool(e.get("warning")) for e in calls),
                truncated=sum(e["truncated"] for e in tools), child_calls=len(role_events["child"]),
                returned_models=sorted({e["returned_model"] for e in calls if e.get("returned_model")}),
                tokens=sums([tokens(e["usage"]) for e in calls]))
