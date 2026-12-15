"""批量跑真实 Agent.run()，每个 trial 独立，逐条落盘。"""
import argparse
import hashlib
import json
import locale
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from agent.config import add_budget_arguments, get_profile, load_config
from agent.loop import Agent, MAX_CONTEXT_CHARS
from agent.metrics import elapsed, sums, tokens
from agent.model import ModelClient, Reply, ToolCall
from agent.session import Session
from agent.tools import MAX_OUTPUT_CHARS, ReadTool, ToolContext, WriteTool
from . import provenance as pv
from .report import compare, show, summary
from .tasks import FixturePolicy, PROMPT, SUITE, grade, load_cases


class StablePaths:
    """只替换工具反馈中的临时目录前缀，避免不同 trial 的路径影响上下文。"""

    def run(self, args, ctx):
        return super().run(args, ctx).replace(str(ctx.cwd / args["path"]), args["path"])


class FixtureRead(StablePaths, ReadTool):
    pass


class FixtureWrite(StablePaths, WriteTool):
    pass


class ScriptedModel:
    """仅验证三条冒烟流程，无法用于测量模型能力。"""
    model = "offline-script"

    def chat(self, messages, tools):
        last = messages[-1]
        if last["role"] == "user":
            if "READY" in last["content"]:
                return Reply("READY", [])
            path = "tag.txt" if "tag.txt" in last["content"] else "nums.txt"
            return Reply("", [ToolCall("r", "read", {"path": path})])
        if last["tool_call_id"] == "w":
            return Reply("完成", [])
        lines = last["content"].splitlines()[:-1]
        if "version=" in lines[0]:
            return Reply(lines[0].split("=")[1], [])
        total = sum(int(line.split("\t")[1]) for line in lines)
        return Reply("", [ToolCall("w", "write", {"path": "sum.txt", "content": str(total)})])


def trial(model, task, number, out, max_turns=8, repeat_warning=True, *,
          context_chars=MAX_CONTEXT_CHARS, keep_recent=6, output_chars=MAX_OUTPUT_CHARS):
    policy = FixturePolicy(task["files"])
    session = Session(out / "traces")
    start = perf_counter()
    answer, error = "", None
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for name, text in task["files"].items():
            (root / name).write_text(text, encoding="utf-8")
        agent = Agent(model, session, policy, ToolContext(root, lambda _: False, output_chars=output_chars),
                      context_chars=context_chars, keep_recent=keep_recent,
                      max_turns=max_turns, repeat_warning=repeat_warning, system_prompt=PROMPT)
        agent.register(FixtureRead())
        agent.register(FixtureWrite())
        try:
            answer = agent.run(task["prompt"])
        except RuntimeError as exc:
            error = str(exc)
        duration = elapsed(start)
        after = {p.name: p.read_text(encoding="utf-8") for p in root.iterdir() if p.is_file()}
    events = [json.loads(line) for line in session.path.read_text(encoding="utf-8").splitlines()]
    calls = [e for e in events if e.get("event") == "model"]
    actions = [e for e in events if e.get("event") == "tool"]
    names = [a["name"] for a in actions]
    checks = grade(task, answer, after, policy.actions, stop=agent.stop_reason, tool_names=names)
    # 只保留文件变化，原始输入由版本固定的题库恢复。临时目录可立即释放。
    outcome = dict(answer=answer, actions=policy.actions, stop=agent.stop_reason, tool_names=names,
                   changed={k: v for k, v in after.items() if task["files"].get(k) != v},
                   deleted=sorted(task["files"].keys() - after.keys()))
    snapshot = out / "outcomes" / (events[0]["run_id"] + ".json")
    snapshot.parent.mkdir(exist_ok=True)
    snapshot.write_text(json.dumps(outcome, ensure_ascii=False), encoding="utf-8")
    passed = all(ok is not False for ok in checks.values()) and not error
    return dict(**pv.details(events, task, agent), id=task["id"], group=task["group"], trial=number, run_id=events[0]["run_id"],
                trace=session.path.relative_to(out).as_posix(), passed=passed,
                outcome=snapshot.relative_to(out).as_posix(),
                status="error" if error else "pass" if passed else "fail", error=error,
                stop=agent.stop_reason, checks=checks, ms=duration,
                turns=len(calls), tools=len(actions),
                warnings=sum(e["warning"] for e in calls),
                denied=sum(a["status"] == "denied" for a in actions),
                truncated=sum(a["truncated"] for a in actions),
                tool_errors=sum(a["status"] == "error" for a in actions),
                repeated_turns=len({a["turn"] for a in actions if a["repeated"]}),
                returned_models=sorted({e["returned_model"] for e in calls if e["returned_model"]}),
                tokens=sums([tokens(e["usage"]) for e in calls]))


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


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    pv.arguments(parser)
    parser.add_argument("--reasoning-effort", help="覆盖服务配置中的思考档位")
    parser.add_argument("--vary", action="append", help="比较时要求只有指定字段变化，可重复，例如 options.edit")
    parser.add_argument("--compare", type=Path, nargs=2, metavar=("A", "B"))
    parser.add_argument("--suite", choices=["smoke", "dev", "test", "all"], default="smoke")
    parser.add_argument("--tasks", type=Path, default=SUITE)
    parser.add_argument("--id", action="append", help="指定题号，可重复，覆盖 --suite")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--max-tokens", type=int, help="每轮请求的生成上限，默认不发送")
    add_budget_arguments(parser)
    parser.add_argument("--max-turns", type=int, default=8)
    parser.add_argument("--repeat-warning", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--thinking", action=argparse.BooleanOptionalAction)
    parser.add_argument("--stream", action=argparse.BooleanOptionalAction)
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--profile", help="指定后才会调用真实 API，可能计费")
    mode.add_argument("--offline", action="store_true", help="本地脚本自检，仅限默认冒烟集")
    parser.add_argument("--out", type=Path, help="新建目录，拒绝覆盖旧报告")
    parser.add_argument("--list", action="store_true", help="只看任务和调用上限")
    return parser.parse_args()


def main():
    args = parse_args()
    if args.compare:
        try:
            compare(*args.compare, vary=args.vary)
        except (ValueError, OSError) as exc:
            raise SystemExit(str(exc))
        return
    if args.vary:
        raise SystemExit("--vary 仅用于 --compare")
    if min(args.repeat, args.max_turns, args.max_tokens if args.max_tokens is not None else 1) < 1:
        raise SystemExit("repeat、max-tokens 和 max-turns 必须为正整数")
    if min(args.context_chars, args.output_chars) < 1 or args.keep_recent < 0:
        raise SystemExit("字符预算必须为正，keep-recent 不能为负")
    limits = dict(context_chars=args.context_chars, keep_recent=args.keep_recent, output_chars=args.output_chars)
    tasks = load_cases(args.tasks)
    if args.id:
        tasks = [t for t in tasks if t["id"] in args.id]
        if set(args.id) != {t["id"] for t in tasks}:
            raise SystemExit("题号不存在，请用 --suite all --list 检查")
    elif args.suite != "all":
        tasks = [t for t in tasks if t.get("smoke")] if args.suite == "smoke" else [
            t for t in tasks if t["split"] == args.suite]
    if not tasks:
        raise SystemExit("未选中任务")
    count = len(tasks) * args.repeat
    print(f"{len(tasks)} 题 × {args.repeat} 次，最多 {count*args.max_turns} 轮模型调用（不含网络重试）")
    if args.list:
        for task in tasks:
            print(task["id"], task["split"], task["prompt"])
        return
    if not args.profile:
        if args.suite != "smoke" or args.id or args.tasks != SUITE:
            raise SystemExit("离线脚本仅支持内置 smoke。调用真实 API 请指定 --profile")
        model = ScriptedModel()
        print("OFFLINE · 固定脚本自检，不代表模型成绩")
    profile = None
    if args.profile:
        profile = get_profile(load_config(args.config), args.profile)
        model = ModelClient.from_profile(profile, thinking=args.thinking, stream=args.stream,
                                         max_tokens=args.max_tokens, reasoning_effort=(profile.reasoning_effort
                                         if args.reasoning_effort is None else args.reasoning_effort))
    out = args.out or Path("eval-runs/local") / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6])
    if out.exists():
        raise SystemExit(f"目录已存在，换个名称保留原始结果 {out}")
    out.mkdir(parents=True)
    print(f"{model.model} → {out}")
    config = dict(**pv.versions(args, "evals.run", "fixture"), **limits, suite="ids" if args.id else args.suite,
                  created=datetime.now(timezone.utc).isoformat(), revision=revision(), environment=environment(),
                  profile=args.profile, model=model.model, prices=profile.prices if profile else None, offline=not args.profile,
                  endpoint_sha=digest(getattr(model, "base_url", "")),
                  thinking=getattr(model, "enable_thinking", None),
                  effort=getattr(model, "reasoning_effort", None),
                  stream=getattr(model, "stream", None), include_usage=getattr(model, "include_usage", None),
                  max_tokens=args.max_tokens, repeat_warning=args.repeat_warning, max_turns=args.max_turns, repeat=args.repeat,
                  ids=[t["id"] for t in tasks], prompt_sha=digest(PROMPT),
                  suite_sha=digest(json.dumps(tasks, sort_keys=True)),
                  grader_sha=digest(Path(__file__).with_name("tasks.py").read_text(encoding="utf-8")),
                  tools=["read", "write"], policy="fixtures-v1")
    for name, value in (("tasks", tasks), ("manifest", config)):
        (out / (name + ".json")).write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    rows = []
    def save():
        report = dict(config=config, trials=rows, summary=summary(rows, profile.prices if profile else None), complete=len(rows) == count)
        tmp = out / "report.tmp"
        tmp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(out / "report.json")
    save()
    try:
        for number in range(1, args.repeat + 1):
            for task in tasks:
                result = trial(model, task, number, out, args.max_turns, args.repeat_warning, **limits)
                rows.append(result)
                save()
                detail = result["error"] or ", ".join(k for k, ok in result["checks"].items() if ok is False)
                total = result["tokens"]["total"]
                print(f"[{len(rows)}/{count}] {task['id']}  {result['status']}  "
                      f"{result['turns']} 轮  {total if total is not None else '?'} tokens  {detail}", flush=True)
                if result["error"] and (result["error"].startswith(("HTTP 401", "HTTP 403", "HTTP 404"))
                                        or len(rows) >= 3 and all(r["error"] for r in rows[-3:])):
                    raise SystemExit("请求连续出错或授权/端点错误，提前停止。已保留部分结果。")
    finally:
        if args.profile:
            model.http.close()
        show(summary(rows, profile.prices if profile else None))
    if any(r["error"] for r in rows):
        raise SystemExit(2)
    if not all(r["passed"] for r in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
