"""单轮模型对照。模型只收到公开问题和台账，辅助模型不持有工具或判分器。"""

import json
import time
from dataclasses import dataclass

from agent.metrics import elapsed, tokens
from agent.model import ModelClient
from evals.tasks import same_file
from .cases import digest
from .hard import HINTS, SCHEMA


@dataclass(frozen=True)
class Arm:
    model: str
    effort: str = "low"
    helper: str = ""
    layout: str = "stable"
    budget: int | None = None


MODELS = ("flash", "max")
EFFORTS = ("off", "low", "medium", "xhigh")
BUDGETS = (64, 128, 256, 512, 1024, 2048, 4096, 8192)


def designs(effort, budget=None):
    basic = {model: Arm(model, effort, budget=budget) for model in MODELS}
    result = {
        "compare": basic,
        "thinking": {
            f"{model}-{current_effort}": Arm(model, current_effort)
            for model in MODELS
            for current_effort in EFFORTS
        },
        "budget": {
            f"{model}-b{current_budget}": Arm(model, "", budget=current_budget)
            for model in MODELS
            for current_budget in BUDGETS
        }
        | {f"{model}-free": Arm(model, "") for model in MODELS},
        "team": {
            **basic,
            **{
                f"max-{helper}": Arm("max", effort, helper)
                for helper in ("classify", "compress", "both", "rule")
            },
        },
        "cache": {
            f"{model}-{layout}": Arm(model, effort, layout=layout)
            for model in MODELS
            for layout in ("dynamic", "stable")
        },
    }
    result["agent"] = result["team"]
    return result


def messages(system, user):
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def decision(task, arm, ledger=None, hint=""):
    data = ledger or task["files"]["ledger.csv"]
    ask = task["query"] + hint
    parts = (data, ask) if arm.layout == "stable" else (ask, data)
    return messages(SCHEMA + "仅输出要求的 JSON 对象，无额外字段、解释或代码围栏。", "\n".join(parts))


def request(model, effort, msgs, maximum, budget=None):
    # 端点拒收 reasoning_effort 与 thinking_budget 同时出现，所以后者存在时只发预算。
    # effort 传空串表示「只开思考、不发任何限制参数」，用于测模型的自然思考量。
    body = dict(
        model=model,
        messages=msgs,
        max_tokens=maximum,
        enable_thinking=effort != "off" or budget is not None,
        stream=False,
    )
    if budget is not None:
        body["thinking_budget"] = budget
    elif effort not in ("off", ""):
        body["reasoning_effort"] = effort
    return body


def send(profile, body):
    client = ModelClient.from_profile(
        profile,
        stream=False,
        thinking=body["enable_thinking"],
        reasoning_effort=body.get("reasoning_effort", ""),
        thinking_budget=body.get("thinking_budget"),
        max_tokens=body["max_tokens"],
        max_retries=1,
        timeout=240,
    )
    try:
        return client.chat(body["messages"], [])
    finally:
        client.http.close()


def grade(task, reply):
    if reply.finish_reason != "stop" or reply.tool_calls:
        return False, reply.finish_reason if reply.finish_reason in (
            "length",
            "content_filter",
        ) else "abnormal_stop"
    if not isinstance(reply.text, str):
        return False, "invalid_shape"
    try:
        parsed = json.loads(reply.text)
    except (ValueError, RecursionError):
        return False, "invalid_json"
    if not isinstance(parsed, dict):
        return False, "invalid_shape"
    expected = task["outputs"]["answer.json"]
    if same_file("answer.json", expected, reply.text):
        return True, ""
    wrong = [
        key
        for key, value in json.loads(expected).items()
        if not same_file("value.json", json.dumps(value), json.dumps(parsed.get(key)))
    ]
    return False, "wrong:" + ",".join(wrong) if wrong else "extra_or_duplicate"


def record(role, key, body, reply, ms):
    return dict(
        role=role,
        profile=key,
        requested=body["model"],
        returned=reply.returned_model,
        request_sha=digest(body),
        finish=reply.finish_reason,
        ms=ms,
        text=reply.text,
        tokens=tokens(reply.usage),
    )


def selected(task, raw):
    """只允许抽取原文行。格式异常回退全文，漏行和多选留给下游真实使用。"""
    lines = task["files"]["ledger.csv"].splitlines()
    try:
        ids = json.loads(raw)
        if (
            not isinstance(ids, list)
            or not ids
            or len(ids) > 40
            or any(type(identifier) is not int or not 0 < identifier < len(lines) for identifier in ids)
            or len(ids) != len(set(ids))
        ):
            raise ValueError
    except (ValueError, RecursionError):
        return None, dict(fallback=True, recall=None, precision=None)
    hits = len(set(ids) & set(task["evidence"]))
    return "\n".join([lines[0], *(lines[identifier] for identifier in sorted(ids))]), dict(
        fallback=False, recall=hits / len(task["evidence"]), precision=hits / len(ids)
    )


def run_agent(task, arm, profile, maximum, folder, calls, number):
    from .options import resolve
    from .run import trial

    class Metered:
        model = profile.model

        def chat(self, messages, tools):
            body = request(self.model, arm.effort, messages, maximum, arm.budget)
            body["tools"] = tools
            then = time.perf_counter()
            reply = client.chat(messages, tools)
            calls.append(record("decide", arm.model, body, reply, elapsed(then)))
            return reply

    cfg = resolve("base", dict(permission="declared", limit=20000, turns=8, attempts=1))
    client = ModelClient.from_profile(
        profile,
        thinking=arm.effort != "off",
        stream=False,
        reasoning_effort="" if arm.effort == "off" else arm.effort,
        timeout=240,
        max_retries=1,
        max_tokens=maximum,
    )
    try:
        folder.mkdir(parents=True, exist_ok=True)
        return trial(Metered(), task, cfg, number, folder)
    finally:
        client.http.close()


def run_one(task, arm, profiles, maximum, transport=send, agent_folder=None, number=1):
    start = time.perf_counter()
    calls, diagnostics = [], {}

    def call(role, key, effort, msgs, cap, budget=None):
        body = request(profiles[key].model, effort, msgs, cap, budget)
        then = time.perf_counter()
        reply = transport(profiles[key], body)
        calls.append(record(role, key, body, reply, elapsed(then)))
        return reply

    hint, ledger = "", None
    try:
        if arm.helper in ("classify", "both"):
            msg = messages(
                "只回复一个标签。portfolio 表示组合预算，calendar 表示时段排程，clearing 表示逐项结算。",
                task["query"],
            )
            response = call("classify", "flash", "off", msg, 48)
            label = response.text.strip() if response.finish_reason == "stop" else ""
            diagnostics["class_ok"] = label == task["group"]
            hint = HINTS.get(label, "")
        if arm.helper in ("compress", "both", "rule"):
            source = task["files"]["ledger.csv"]
            if arm.helper == "rule":
                # 只用公开输入，保留该项目全部历史行。
                project = task["query"].split()[1].split("。")[0]
                raw = json.dumps(
                    [index for index, line in enumerate(source.splitlines()) if f",{project}," in line]
                )
            else:
                msg = messages(
                    SCHEMA + "只返回指定项目每个 id 最高版本的 row 整数数组，"
                    "包括 void 项作为剔除依据，不计算最终答案。",
                    source + "\n" + task["query"],
                )
                response = call("compress", "flash", "off", msg, 512)
                raw = response.text if response.finish_reason == "stop" else ""
            ledger, info = selected(task, raw)
            diagnostics.update(info)
            diagnostics["retained_chars"] = len(ledger or source) / len(source)
        if agent_folder is not None:
            visible = dict(
                task,
                prompt=task["prompt"] + hint,
                files={"ledger.csv": ledger or task["files"]["ledger.csv"]},
            )
            result = run_agent(visible, arm, profiles[arm.model], maximum, agent_folder, calls, number)
            reason = ",".join(key for key, value in result["checks"].items() if not value)
            return dict(
                calls=calls,
                diagnostics=diagnostics,
                passed=result["passed"],
                reason=reason,
                error=result["error"],
                ms=elapsed(start),
                agent=result,
            )
        reply = call("decide", arm.model, arm.effort, decision(task, arm, ledger, hint), maximum, arm.budget)
        passed, reason = grade(task, reply)
        error = None
    except (RuntimeError, ValueError, KeyError, IndexError, TypeError) as exc:
        error = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        passed, reason = False, "request_error"
    return dict(
        calls=calls, diagnostics=diagnostics, passed=passed, reason=reason, error=error, ms=elapsed(start)
    )
