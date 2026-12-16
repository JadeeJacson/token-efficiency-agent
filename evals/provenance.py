"""Version boundaries and per-trial observations shared by all runners."""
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
            return subprocess.check_output(["git", *args], cwd=root, stderr=subprocess.DEVNULL).decode().strip()
        return git("rev-parse", "HEAD") + ("+dirty" if git("status", "--porcelain", "--", "agent", "lab", "evals", "requirements.txt") else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def environment():
    """运行环境快照：跨机器比较时先看这里。不记主机名，避免把个人机器信息写进报告。"""
    return dict(os=platform.system(), release=platform.release(), arch=platform.machine(),
                python=sys.version.split()[0], implementation=platform.python_implementation(),
                encoding=locale.getpreferredencoding(False),
                filesystem_encoding=sys.getfilesystemencoding())


def arguments(parser):
    parser.add_argument("--experiment", default="default", help="实验名称")
    parser.add_argument("--tag", action="append", default=[], help="分析标签，可重复")
    parser.add_argument("--dataset-version", default="v1", help="题集版本，另自动记录内容指纹")
    parser.add_argument("--grader-version", default="v1", help="判分口径，另自动记录源码指纹")


def fingerprint(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def sources(*paths):
    return fingerprint({p: (ROOT / p).read_text(encoding="utf-8") for p in paths})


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
    return dict(schema_version=2, agent_version=__version__, runner=runner, agent_preset=preset,
                experiment=args.experiment, tags=args.tag, dataset_version=args.dataset_version,
                grader_version=args.grader_version, grading_sha=sources(*grading),
                core_sha=sources("agent/loop.py", "agent/model.py", "agent/session.py", "agent/metrics.py"),
                toolset_sha=sources(*toolset), runner_sha=sources(*runner_files),
                policy_sha=sources("evals/tasks.py" if runner == "evals.run" else "lab/runtime.py"))


def check_versions(a, b):
    for name in BOUNDARIES:
        if a.get(name) != b.get(name):
            raise ValueError(f"{name} 不一致，请分组报告或统一版本重跑")


def path_step(event):
    kind = event.get("event")
    if kind == "tool":
        return f"{event['name']}[{event['status']}]"
    if kind in ("model", "model_error", "child", "summary", "stage", "retry", "request_failed", "halt"):
        return kind
    return None


def details(events, task, agent):
    requests = [e for e in events if e.get("event") in ("model", "model_error", "child", "summary")]
    tools = [e for e in events if e.get("event") == "tool"]
    steps = filter(None, map(path_step, events))
    attempts = [e.get("attempts") for e in requests]
    return dict(split=task.get("split"), task_sha=fingerprint(task),
                system_sha=fingerprint(agent._system_msg) if agent else None,
                execution_path=" → ".join(steps),
                first_delta_ms=requests[0].get("first_delta_ms") if requests else None,
                request_retries=sum(n-1 for n in attempts) if attempts and None not in attempts else None,
                model_ms=round(sum(e["ms"] for e in requests), 3),
                tool_ms=round(sum(e["ms"] for e in tools), 3),
                context_cuts=sum(e.get("context_cut", 0) for e in requests),
                tool_chars=sum(e["chars"] for e in tools))


def flat_versions(cfg):
    names = (*BOUNDARIES, "agent_version", "experiment", "agent_preset", "revision", "core_sha",
             "toolset_sha", "runner_sha", "policy_sha", "suite_sha", "grader_sha", "implementation_sha",
             "endpoint_sha", "order_seed", "seeds", "suite", "study", "max_tokens", "thinking", "stream",
             "effort", "workers", "model", "offline", "mode", "read_delivery")
    return {**{k: cfg.get(k) for k in names}, "tags": " | ".join(cfg.get("tags", [])),
            **{"env_" + k: v for k, v in cfg.get("environment", {}).items()}}


def trial_columns(row, prefix=""):
    names = ("execution_path", "split", "task_sha", "system_sha", "first_delta_ms",
             "request_retries", "model_ms", "tool_ms", "tool_chars", "context_cuts", "run_id")
    t = row.get("tokens", {})
    n, hits = t.get("input"), t.get("cached")
    ratio = hits / n if n and hits is not None and 0 <= hits <= n else None
    return {**{k: row.get(k) for k in names}, "cache_fraction": ratio,
            **{key: prefix + row[key] for key in ("trace", "outcome") if row.get(key)}}


def analysis_columns(row, cfg):
    """按保存时的价格和维度导出，不用当前判分器改写历史成绩。"""
    fields = ("family", "layer", "difficulty", "suite_version", "main_turns", "summary_calls", "child_calls")
    values = {k: row.get(k) for k in fields}
    usage = row.get("tokens") or {}
    values["cost"] = cost(usage, cfg.get("prices")) if {"input", "output", "cached"} <= usage.keys() else None
    for key, prefix in (("axes", "axis"), ("policy", "policy"), ("dimensions", "dimension")):
        values.update({prefix + "_" + k: v for k, v in (row.get(key) or {}).items()})
    for role, counts in (row.get("role_tokens") or {}).items():
        values.update({f"role_{role}_{k}": v for k, v in counts.items()})
    return values
