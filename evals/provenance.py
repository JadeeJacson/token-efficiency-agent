"""记录数据、判分、工具和运行环境的版本边界，供不同批次交叉核对。"""

import hashlib
import json
import locale
import platform
import subprocess
import sys
from pathlib import Path

from agent import __version__
from agent.metrics import cost

ROOT = Path(__file__).resolve().parents[1]
BOUNDARIES = ("schema_version", "runner", "dataset_version", "grader_version", "grading_sha")


def revision():
    try:
        root = Path(__file__).resolve().parents[1]

        def git(*args):
            return (
                subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.DEVNULL).decode().strip()
            )

        return git("rev-parse", "HEAD") + (
            "+dirty"
            if git("status", "--porcelain", "--", "agent", "lab", "evals", "requirements.txt")
            else ""
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def environment():
    """运行环境快照：跨机器比较时先看这里。不记主机名，避免把个人机器信息写进报告。"""
    return dict(
        os=platform.system(),
        release=platform.release(),
        arch=platform.machine(),
        python=sys.version.split()[0],
        implementation=platform.python_implementation(),
        encoding=locale.getpreferredencoding(False),
        filesystem_encoding=sys.getfilesystemencoding(),
    )


def arguments(parser):
    parser.add_argument("--experiment", default="default", help="实验名称")
    parser.add_argument("--tag", action="append", default=[], help="分析标签，可重复")
    parser.add_argument("--dataset-version", default="v1", help="题集版本，另自动记录内容指纹")
    parser.add_argument("--grader-version", default="v1", help="判分口径，另自动记录源码指纹")


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def sources(*paths):
    return fingerprint({path: (ROOT / path).read_text(encoding="utf-8") for path in paths})


GRADING = ("agent/metrics.py", "evals/tasks.py", "evals/engine.py", "evals/suites/v2_1_dev.py")


def grader_sha():
    return sources(*GRADING)


def versions(args, runner, preset):
    grading = list(GRADING)
    runner_files = ["evals/engine.py", "evals/run.py", "evals/report.py", "evals/provenance.py"]
    if runner.startswith("lab."):
        runner_files += ["evals/matrix.py", runner.replace(".", "/") + ".py"]
    toolset = ["agent/tools.py", "agent/delivery.py", "agent/policy.py"]
    if runner.startswith("lab."):
        grading.append("lab/cases.py")
        toolset += ["lab/runtime.py", "lab/policies.py", "agent/capabilities.py"]
    if runner == "lab.models":
        grading += ["lab/decision.py", "lab/model_score.py"]
    return dict(
        schema_version=2,
        agent_version=__version__,
        runner=runner,
        agent_preset=preset,
        experiment=args.experiment,
        tags=args.tag,
        dataset_version=args.dataset_version,
        grader_version=args.grader_version,
        grading_sha=sources(*grading),
        core_sha=sources("agent/loop.py", "agent/model.py", "agent/session.py", "agent/metrics.py"),
        toolset_sha=sources(*toolset),
        runner_sha=sources(*runner_files),
        policy_sha=sources("evals/tasks.py" if runner == "evals.run" else "lab/runtime.py"),
    )


def check_versions(left, right):
    for name in BOUNDARIES:
        if left.get(name) != right.get(name):
            raise ValueError(f"{name} 不一致，请分组报告或统一版本重跑")


def path_step(event):
    kind = event.get("event")
    if kind == "tool":
        return f"{event['name']}[{event['status']}]"
    if kind in ("model", "model_error", "child", "summary", "stage", "retry", "request_failed", "halt"):
        return kind
    return None


def details(events, task, agent):
    requests = [
        event for event in events if event.get("event") in ("model", "model_error", "child", "summary")
    ]
    tools = [event for event in events if event.get("event") == "tool"]
    steps = filter(None, map(path_step, events))
    attempts = [request.get("attempts") for request in requests]
    return dict(
        split=task.get("split"),
        task_sha=fingerprint(task),
        system_sha=fingerprint(agent._system_msg) if agent else None,
        execution_path=" → ".join(steps),
        first_delta_ms=requests[0].get("first_delta_ms") if requests else None,
        request_retries=sum(attempt - 1 for attempt in attempts)
        if attempts and None not in attempts
        else None,
        model_ms=round(sum(request["ms"] for request in requests), 3),
        tool_ms=round(sum(tool["ms"] for tool in tools), 3),
        context_cuts=sum(request.get("context_cut", 0) for request in requests),
        tool_chars=sum(tool["chars"] for tool in tools),
    )


def flat_versions(cfg):
    names = (
        *BOUNDARIES,
        "agent_version",
        "experiment",
        "agent_preset",
        "revision",
        "core_sha",
        "toolset_sha",
        "runner_sha",
        "policy_sha",
        "suite_sha",
        "grader_sha",
        "implementation_sha",
        "endpoint_sha",
        "order_seed",
        "seeds",
        "suite",
        "study",
        "max_tokens",
        "thinking",
        "stream",
        "effort",
        "workers",
        "model",
        "offline",
        "mode",
        "read_delivery",
    )
    return {
        **{name: cfg.get(name) for name in names},
        "tags": " | ".join(cfg.get("tags", [])),
        **{"env_" + key: value for key, value in cfg.get("environment", {}).items()},
    }


def trial_columns(row, prefix=""):
    names = (
        "execution_path",
        "split",
        "task_sha",
        "system_sha",
        "first_delta_ms",
        "request_retries",
        "model_ms",
        "tool_ms",
        "tool_chars",
        "context_cuts",
        "run_id",
    )
    tokens = row.get("tokens", {})
    input_tokens, hits = tokens.get("input"), tokens.get("cached")
    ratio = hits / input_tokens if input_tokens and hits is not None and 0 <= hits <= input_tokens else None
    return {
        **{name: row.get(name) for name in names},
        "cache_fraction": ratio,
        **{key: prefix + row[key] for key in ("trace", "outcome") if row.get(key)},
    }


def analysis_columns(row, cfg):
    """按保存时的价格和维度导出，不用当前判分器改写历史成绩。"""
    fields = ("family", "layer", "difficulty", "suite_version", "main_turns", "summary_calls", "child_calls")
    values = {field: row.get(field) for field in fields}
    usage = row.get("tokens") or {}
    values["cost"] = cost(usage, cfg.get("prices")) if {"input", "output", "cached"} <= usage.keys() else None
    for key, prefix in (("axes", "axis"), ("policy", "policy"), ("dimensions", "dimension")):
        values.update({prefix + "_" + field: value for field, value in (row.get(key) or {}).items()})
    for role, counts in (row.get("role_tokens") or {}).items():
        values.update({f"role_{role}_{field}": value for field, value in counts.items()})
    return values
