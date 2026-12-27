"""默认运行文件冒烟。实验矩阵见 python -m evals.run matrix --help。"""

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from agent.config import add_budget_arguments, get_profile, load_config
from agent.delivery import read_policy
from agent.loop import MAX_CONTEXT_CHARS
from agent.model import ModelClient, Reply, ToolCall
from agent.tools import MAX_OUTPUT_CHARS
from . import provenance as pv
from .provenance import environment, revision
from .report import compare, show
from .engine import atomic, run_trial, save_report
from .tasks import SUITE, fixture_prompt, fixture_tools, load_cases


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


def trial(
    model,
    task,
    number,
    out,
    max_turns=8,
    repeat_warning=True,
    *,
    context_chars=MAX_CONTEXT_CHARS,
    keep_recent=6,
    output_chars=MAX_OUTPUT_CHARS,
    read_delivery="legacy",
):
    return run_trial(
        model,
        task,
        number,
        out,
        max_turns=max_turns,
        repeat_warning=repeat_warning,
        context_chars=context_chars,
        keep_recent=keep_recent,
        output_chars=output_chars,
        read_delivery=read_delivery,
    )


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    pv.arguments(parser)
    parser.add_argument("--reasoning-effort", help="覆盖服务配置中的思考档位")
    parser.add_argument(
        "--vary", action="append", help="比较时要求只有指定字段变化，可重复，例如 options.edit"
    )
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
    return parser.parse_args(argv)


def main():
    if sys.argv[1:2] == ["matrix"]:
        from .matrix import main as matrix_main

        return matrix_main(sys.argv[2:])
    args = parse_args()
    if args.grader_version == "v1":
        args.grader_version = "v1-process-2"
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
    try:
        read_policy(args.read_delivery, args.output_chars)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    limits = dict(
        context_chars=args.context_chars,
        keep_recent=args.keep_recent,
        output_chars=args.output_chars,
        read_delivery=args.read_delivery,
    )
    tasks = load_cases(args.tasks)
    if args.id:
        tasks = [task_data for task_data in tasks if task_data["id"] in args.id]
        if set(args.id) != {task_data["id"] for task_data in tasks}:
            raise SystemExit("题号不存在，请用 --suite all --list 检查")
    elif args.suite != "all":
        tasks = (
            [task_data for task_data in tasks if task_data.get("smoke")]
            if args.suite == "smoke"
            else [task_data for task_data in tasks if task_data["split"] == args.suite]
        )
    if not tasks:
        raise SystemExit("未选中任务")
    count = len(tasks) * args.repeat
    print(f"{len(tasks)} 题 × {args.repeat} 次，最多 {count * args.max_turns} 轮模型调用（不含网络重试）")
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
        model = ModelClient.from_profile(
            profile,
            thinking=args.thinking,
            stream=args.stream,
            max_tokens=args.max_tokens,
            reasoning_effort=(
                profile.reasoning_effort if args.reasoning_effort is None else args.reasoning_effort
            ),
        )
    out = args.out or Path("eval-runs/local") / (datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid4().hex[:6])
    if out.exists():
        raise SystemExit(f"目录已存在，换个名称保留原始结果 {out}")
    out.mkdir(parents=True)
    print(f"{model.model} → {out}")
    config = dict(
        **pv.versions(args, "evals.run", "fixture"),
        **limits,
        suite="ids" if args.id else args.suite,
        created=datetime.now(timezone.utc).isoformat(),
        revision=revision(),
        environment=environment(),
        profile=args.profile,
        model=model.model,
        prices=profile.prices if profile else None,
        offline=not args.profile,
        endpoint_sha=digest(getattr(model, "base_url", "")),
        thinking=getattr(model, "enable_thinking", None),
        effort=getattr(model, "reasoning_effort", None),
        stream=getattr(model, "stream", None),
        include_usage=getattr(model, "include_usage", None),
        max_tokens=args.max_tokens,
        repeat_warning=args.repeat_warning,
        max_turns=args.max_turns,
        repeat=args.repeat,
        ids=[task_data["id"] for task_data in tasks],
        prompt_sha=digest(fixture_prompt(args.read_delivery)),
        suite_sha=digest(json.dumps(tasks, sort_keys=True)),
        grader_sha=pv.grader_sha(),
        tools=fixture_tools(args.read_delivery),
        policy="fixtures-v1",
    )
    for name, value in (("tasks", tasks), ("manifest", config)):
        atomic(out / (name + ".json"), value)
    rows = []
    report = dict(config=config, trials=rows)
    save_report(out, report, count)
    try:
        for number in range(1, args.repeat + 1):
            for task in tasks:
                result = trial(model, task, number, out, args.max_turns, args.repeat_warning, **limits)
                rows.append(result)
                save_report(out, report, count)
                detail = result["error"] or ", ".join(
                    key for key, ok in result["checks"].items() if ok is False
                )
                total = result["tokens"]["total"]
                print(
                    f"[{len(rows)}/{count}] {task['id']}  {result['status']}  "
                    f"{result['turns']} 轮  {total if total is not None else '?'} tokens  {detail}",
                    flush=True,
                )
                if result["error"] and (
                    result["error"].startswith(("HTTP 401", "HTTP 403", "HTTP 404"))
                    or len(rows) >= 3
                    and all(row["error"] for row in rows[-3:])
                ):
                    raise SystemExit("请求连续出错或授权/端点错误，提前停止。已保留部分结果。")
    finally:
        if args.profile:
            model.http.close()
        show(report["summary"])
    if any(row["error"] for row in rows):
        raise SystemExit(2)
    if not all(row["passed"] for row in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
