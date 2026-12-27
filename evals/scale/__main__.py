"""R2 诊断、R3 规模和迁移。默认只预览，不加载 profile。"""

import argparse
import math
import random
import sys
import time
from collections import Counter as Tally
from dataclasses import asdict, replace
from pathlib import Path

from agent.config import get_profile, load_config
from evals.engine import atomic, run_trial
from evals.pilot.__main__ import pack
from evals.pilot.measure import read
from evals.pilot.runtime import options
from evals.provenance import ROOT, environment, fingerprint, revision, sources
from . import VERSION, R3_VERSION
from .budget import Ledger, ScaleClient
from .cases import Counter, materialize, specs
from .report import assess_run, save
from .runtime import ScalePilot
from .r3 import R3Pilot


def parser():
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("--round", choices=("r2", "r3"), required=True)
    mode = arg_parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--export", action="store_true", help="仅生成题面、初始材料、参考解与运行清单")
    arg_parser.add_argument(
        "--groups", nargs="+", choices="state cache code log orders batch repo regression joint".split()
    )
    arg_parser.add_argument("--extended", action="store_true", help="R3 仅增量扩展档")
    subset = arg_parser.add_mutually_exclusive_group()
    subset.add_argument("--after-quick", action="store_true", help="跳过同一筛选下每组首个输入")
    subset.add_argument("--quick", action="store_true", help="每组首个输入，保留全部策略")
    arg_parser.add_argument("--min-k", type=int, help="单份原始材料目标 K 下限")
    arg_parser.add_argument("--max-k", type=int, help="单份原始材料目标 K 上限，不含无 K 标注的题")
    arg_parser.add_argument("--seed", type=int, default=1)
    arg_parser.add_argument("--order-seed", type=int, default=42)
    arg_parser.add_argument("--repeat", type=int, default=1)
    arg_parser.add_argument("--tokenizer", type=Path, help="本地 tokenizer.json，可选")
    arg_parser.add_argument("--out", type=Path)
    arg_parser.add_argument("--resume", action="store_true")
    arg_parser.add_argument("--config", type=Path, default=Path("config.toml"))
    arg_parser.add_argument("--profile", default="flash38")
    arg_parser.add_argument("--max-tokens", type=int, help="单次最大输出，R2 默认 2048，R3 默认 8192")
    arg_parser.add_argument("--headroom", type=int, default=2048, help="预留下一轮回执")
    arg_parser.add_argument("--window", type=int, help="服务实际强制执行的总 Token 窗口上界")
    arg_parser.add_argument("--max-requests", type=int)
    arg_parser.add_argument("--max-total-tokens", type=int)
    arg_parser.add_argument("--max-cny", type=float)
    arg_parser.add_argument("--job-tokens", type=int, help="单试次累计 Token 上限，默认不超过整批")
    arg_parser.add_argument("--job-cny", type=float, help="单试次累计费用上限，默认不超过整批")
    arg_parser.add_argument("--stop-errors", type=int, default=2)
    return arg_parser


def plan(args):
    if args.max_tokens is None:
        args.max_tokens = 8192 if args.round == "r3" else 2048
    if min(args.repeat, args.max_tokens, args.stop_errors) < 1 or args.repeat > 100 or args.headroom < 0:
        raise ValueError("检查生成上限、预留、重复数（1–100）和错误阈值")
    if args.extended and args.round != "r3":
        raise ValueError("扩展档只用于 R3")
    base = set(specs(args.round)) if args.extended else set()
    count = Counter(args.tokenizer)
    tasks, jobs, seen = {}, [], set()
    for index, spec in enumerate(specs(args.round, args.extended)):
        if spec in base or (args.groups and spec.family not in args.groups):
            continue
        if args.min_k is not None and spec.k < args.min_k:
            continue
        if args.max_k is not None and not 0 < spec.k <= args.max_k:
            continue
        first = spec.family not in seen
        seen.add(spec.family)
        if (args.quick and not first) or (args.after_quick and first):
            continue
        item = materialize(spec, args.seed, count, stage=args.round)
        task_id = item["task"]["id"]
        if task_id in tasks or len(spec.arms) != len(set(spec.arms)) or spec.arms[0] != "full":
            raise ValueError("重复任务或策略组异常 " + task_id)
        if args.round == "r3" and args.seed == 1 and not args.tokenizer and fingerprint(item) != spec.pinned:
            raise ValueError("默认评测材料与 r3.csv 指纹不符 " + task_id)
        tasks[task_id] = item
        axes = asdict(spec)
        axes.pop("pinned")
        arms = list(axes.pop("arms"))
        point = axes.pop("family")
        random.Random(f"{args.order_seed}/{task_id}").shuffle(arms)
        for repeat in range(1, args.repeat + 1):
            for arm in arms:
                aux = (
                    len(item["task"].get("history_blocks", []))
                    if arm in ("state", "state_field", "cache_aware", "incremental")
                    else 0
                )
                jobs.append(
                    dict(
                        key=f"{task_id}/{repeat}/{arm}",
                        task_id=task_id,
                        repeat=repeat,
                        arm=arm,
                        point=point,
                        case=index,
                        kind="live" if args.live else "script",
                        bound=options(point, arm).turns + aux + len(item["task"].get("stages", [])[:-1]),
                        **axes,
                    )
                )
            arms = arms[1:] + arms[:1]
    if not jobs:
        raise ValueError("没有选中题目，请检查组别与档位")
    return jobs, tasks


def validate_limits(args):
    if args.job_tokens is None:
        args.job_tokens = args.max_total_tokens
    if args.job_cny is None:
        args.job_cny = args.max_cny
    limits = {
        key: getattr(args, key)
        for key in (
            "window",
            "max_requests",
            "max_total_tokens",
            "max_cny",
            "job_tokens",
            "job_cny",
            "stop_errors",
        )
    }
    if not all(limit and math.isfinite(limit) and limit > 0 for limit in limits.values()):
        raise ValueError("--live 必填正数 --window --max-requests --max-total-tokens --max-cny")
    if not (args.max_tokens + args.headroom < args.window <= min(args.job_tokens, args.max_total_tokens)):
        raise ValueError("窗口必须能容纳输出和预留，单题和整批至少可预留一整个窗口")
    return limits


def main(args):
    if args.resume and not args.out:
        raise ValueError("--resume 需指定 --out")
    if args.export and args.resume:
        raise ValueError("题库导出需使用新目录")
    jobs, tasks = plan(args)
    limits = validate_limits(args) if args.live else {}
    bound = sum(job["bound"] for job in jobs)
    print(
        f"{args.round} {len(tasks)} 个输入，{len(jobs)} 次试验，请求上界 {bound}，输出上限 {args.max_tokens}"
    )
    print(
        dict(Tally(job["point"] for job in jobs)),
        "原始材料计数",
        next(iter(tasks.values()))["scale"]["counter"],
    )
    if not (args.live or args.offline or args.export):
        print("仅预览。--offline 无需密钥，--live 需指定窗口和累计预算。")
        return 0
    profiles, description = {}, {}
    if args.live:
        profile = get_profile(load_config(args.config), args.profile)
        profiles["base"] = profile
        description = dict(
            name=profile.name,
            model=profile.model,
            prices=profile.prices,
            effort=profile.reasoning_effort,
            thinking=profile.enable_thinking,
            endpoint_sha=fingerprint(profile.base_url),
        )
    code = sources(
        *[
            path.relative_to(ROOT).as_posix()
            for directory in ("agent", "lab", "evals")
            for path in sorted((ROOT / directory).rglob("*.py"))
        ],
        "evals/pilot/catalog.json",
        "evals/scale/r3.csv",
    )
    version = R3_VERSION if args.round == "r3" else VERSION
    manifest = dict(
        version=version,
        stage=args.round,
        mode="live" if args.live else "export" if args.export else "offline",
        seed=args.seed,
        order_seed=args.order_seed,
        implementation=code,
        suite_sha=fingerprint(tasks),
        profile=description,
        jobs=jobs,
        max_tokens=args.max_tokens,
        window=args.window,
        headroom=args.headroom,
    )
    root = args.out or Path("eval-runs/local") / time.strftime(f"scale-{args.round}-%Y%m%d-%H%M%S")
    if args.resume:
        prev = read(root / "manifest.json")
        if (
            any(prev.get(key) != value for key, value in manifest.items())
            or fingerprint(read(root / "tasks.json")) != manifest["suite_sha"]
        ):
            raise ValueError("实现、模式、profile、题库或参数改变，请换新目录")
    else:
        root.mkdir(parents=True, exist_ok=False)
        atomic(root / "manifest.json", dict(manifest, environment=environment(), revision=revision()))
        atomic(root / "tasks.json", tasks)
    print(root, flush=True)
    if args.export:
        return 0
    # 独占同一输出目录，防止两个启动器分别消耗同一笔预算。
    lock = root / ".running"
    lock.touch(exist_ok=False)
    try:
        return execute(args, root, profiles, manifest, tasks, limits)
    finally:
        lock.unlink(missing_ok=True)


def execute(args, root, profiles, manifest, tasks, limits):
    ledger = Ledger(root, args, profiles["base"]) if args.live else None
    if ledger:
        from evals.pilot.client import append

        append(root / "limits.jsonl", dict(at=time.time(), **limits))
    results = root / "rows"
    results.mkdir(exist_ok=True)
    rows, pending = [], []
    for job in manifest["jobs"]:
        path = results / (fingerprint(job["key"]) + ".json")
        if path.exists():
            row = read(path)
            if row["key"] != job["key"]:
                raise ValueError("试次键不符")
            rows.append(row)
        else:
            pending.append((job, path))
    counter = Counter(args.tokenizer)
    errors = 0
    try:
        for trial_job, path in pending:
            record = tasks[trial_job["task_id"]]
            model = ScaleClient(trial_job, profiles, ledger, root, args.max_tokens)
            cfg = options(trial_job["point"], trial_job["arm"])
            if args.round == "r3":
                model.counter = counter
                if trial_job["point"] == "cache":
                    cfg = replace(cfg, turns=cfg.turns + len(record["task"]["stages"]) - 1)
            trial = run_trial(
                model,
                record["task"],
                trial_job["repeat"],
                root,
                cfg=cfg,
                factory=R3Pilot if args.round == "r3" else ScalePilot,
            )
            if ledger and ledger.stop:
                print("已暂停", ledger.stop, "已发送的部分保留在 ledger 和 requests.jsonl。")
                break
            row = assess_run(root, trial_job, record, trial, model)
            atomic(path, row)
            rows.append(row)
            print(f"{len(rows)}/{len(manifest['jobs'])}", row["key"], row["status"], flush=True)
            errors = errors + 1 if row["status"] == "error" else 0
            if errors >= args.stop_errors or row["status"] == "script_error":
                print("连续服务异常或脚本不符，已停止。")
                break
    finally:
        report = save(root, manifest, rows, ledger)
        pack(root)
        print(
            f"{report['completed']}/{report['planned']}，异常或窗口拦截 {len(report['invalid'])}",
            "可比较配对",
            len(report["pairs"]),
            root / "review.zip",
        )
        if ledger:
            print(report["budget"])
    return 2 if report["invalid"] or report["pending"] or (ledger and not report["all_measured"]) else 0


if __name__ == "__main__":
    try:
        sys.exit(main(parser().parse_args()))
    except (OSError, ValueError, KeyError, ImportError) as error:
        sys.exit(str(error))
