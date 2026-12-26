"""R5B preview. Only --live loads profiles or permits model requests."""

import argparse
from dataclasses import replace
import math
from pathlib import Path
import sys
import time

import httpx

from agent.config import get_profile, load_config
from agent.session import Session
from evals.engine import atomic
from evals.pilot.client import append
from evals.pilot.measure import read
from evals.provenance import ROOT, environment, fingerprint, revision, sources
from evals.scale.__main__ import validate_limits
from evals.scale.budget import Ledger, micro
from . import VERSION
from .measure import assess, finish
from .runtime import Delivery, Model, public_task
from .suite import ARMS, plan, validate


def parser():
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("stage", choices=ARMS)
    mode = arg_parser.add_mutually_exclusive_group()
    for name in ("offline", "live", "export"):
        mode.add_argument("--" + name, action="store_true")
    arg_parser.add_argument("--part", choices=("first", "rest", "all"), default="first")
    arg_parser.add_argument("--repeats", type=int, choices=range(1, 6), default=1)
    arg_parser.add_argument("--order-seed", type=int, default=42)
    arg_parser.add_argument("--out", type=Path)
    arg_parser.add_argument("--resume", action="store_true")
    arg_parser.add_argument("--policy", type=Path)
    arg_parser.add_argument("--config", type=Path, default=Path("config.toml"))
    arg_parser.add_argument("--profile", default="flash38")
    arg_parser.add_argument("--aux-profile")
    arg_parser.add_argument("--window", type=int)
    arg_parser.add_argument("--max-tokens", type=int, default=8192)
    arg_parser.add_argument("--headroom", type=int, default=2048)
    arg_parser.add_argument("--stop-errors", type=int, default=2)
    arg_parser.add_argument("--max-requests", type=int)
    arg_parser.add_argument("--max-total-tokens", type=int)
    arg_parser.add_argument("--max-cny", type=float)
    arg_parser.add_argument("--job-tokens", type=int, default=5000000)
    arg_parser.add_argument("--job-cny", type=float, default=5)
    return arg_parser


def metering(profiles):
    # Both endpoints share one ledger. Reserve against the most expensive combination.
    for path in profiles.values():
        if not path.prices or any(
            not math.isfinite(path.prices[key])
            or path.prices[key] < 0
            or (not path.prices[key] and key != "cached")
            for key in ("input", "cached", "output")
        ):
            raise ValueError("请检查各模型单价")
    return replace(
        profiles["base"],
        prices={
            key: max(file_path.prices[key] for file_path in profiles.values())
            for key in ("input", "cached", "output")
        },
    )


def execute(args, root, profiles, manifest, tasks, caps):
    ledger = Ledger(root, args, metering(profiles)) if args.live else None
    if ledger:
        if ledger.reserved > min(micro(args.max_cny), micro(args.job_cny)):
            raise ValueError("金额不足以预留一个窗口")
        append(root / "limits.jsonl", dict(at=time.time(), **caps))
    folder = root / "rows"
    folder.mkdir(exist_ok=True)
    rows, pending = [], []
    for job in manifest["jobs"]:
        path = folder / (fingerprint(job["key"]) + ".json")
        if path.exists():
            row = read(path)
            if any(row.get(key) != value for key, value in job.items()) or row["task_sha"] != fingerprint(
                tasks[job["task_id"]]
            ):
                raise ValueError("试次记录不匹配 " + job["key"])
            rows.append(row)
        else:
            pending.append((job, path))
    errors = 0
    try:
        for job, path in pending:
            task = tasks[job["task_id"]]
            public = public_task(task, job["policy"]["source"])
            model = Model(job, profiles, ledger, root, args.max_tokens)
            agent = Delivery(model, Session(root / "sessions"), job, public)
            if not profiles:
                model.pilot, model.task = agent, task
            error = None
            try:
                agent.play(public)
            except (RuntimeError, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                if not ledger:
                    raise
                if ledger.stop:
                    print("暂停", ledger.stop, job["key"])
                    break
                error = "window_blocked" if str(exc) == "window_preflight" else "error"
                print(job["key"], type(exc).__name__)
            row = assess(agent, task, error)
            atomic(path, row)
            rows.append(row)
            errors = errors + 1 if error else 0
            if ledger:
                print(len(rows), job["key"], row["status"], row["passed"], flush=True)
            if errors >= args.stop_errors or row["status"] == "bad_usage":
                break
    finally:
        status = finish(root, manifest, rows, ledger)
    return status


def main(args):
    if args.resume and (not args.out or not (args.offline or args.live)):
        raise ValueError("续跑需 --out 和原执行模式")
    if args.policy and args.stage != "holdout":
        raise ValueError("--policy 仅用于 holdout")
    if args.live and args.stage == "holdout" and (not args.policy or args.part != "all"):
        raise ValueError("留验先冻结 --policy，使用 --part all")
    frozen = validate(read(args.policy)) if args.policy else None
    jobs, tasks = plan(args.stage, args.part, args.repeats, args.order_seed, frozen)
    bound = sum(job["bound"] for job in jobs)
    if args.max_tokens <= 0 or args.headroom < 0 or args.stop_errors < 1:
        raise ValueError("请检查输出、窗口预留与连续异常上限")
    caps = validate_limits(args) if args.live else {}
    print(args.stage, args.part, "输入", len(tasks), "试次", len(jobs), "请求上界", bound)
    if not (args.offline or args.export or args.live):
        return 0
    profiles = {}
    if args.live:
        config = load_config(args.config)
        profiles["base"] = get_profile(config, args.profile)
        if any(job["policy"]["source"] in ("aux", "hybrid") for job in jobs):
            if not args.aux_profile:
                raise ValueError("辅助提取需要 --aux-profile")
            profiles["aux"] = get_profile(config, args.aux_profile)
        metering(profiles)
    details = {
        key: dict(
            name=path.name,
            model=path.model,
            prices=path.prices,
            effort=path.reasoning_effort,
            thinking=path.enable_thinking,
            endpoint_sha=fingerprint(path.base_url),
        )
        for key, path in profiles.items()
    }
    code = sources(
        *[
            path.relative_to(ROOT).as_posix()
            for directory in ("agent", "lab", "evals", "r5a", "r5b")
            for path in sorted((ROOT / directory).rglob("*.py"))
        ],
        "evals/pilot/catalog.json",
        "r4/r4-frozen.json",
    )
    mode = "live" if args.live else "export" if args.export else "offline"
    manifest = dict(
        version=VERSION,
        stage=args.stage,
        part=args.part,
        mode=mode,
        order_seed=args.order_seed,
        repeats=args.repeats,
        implementation=code,
        suite_sha=fingerprint(tasks),
        profiles=details,
        jobs=jobs,
        max_tokens=args.max_tokens,
        window=args.window,
        headroom=args.headroom,
    )
    root = args.out or Path("eval-runs/local") / time.strftime(f"r5b-{args.stage}-{args.part}-%Y%m%d-%H%M%S")
    if args.resume:
        prev = read(root / "manifest.json")
        if (
            any(prev.get(key) != value for key, value in manifest.items())
            or fingerprint(read(root / "tasks.json")) != manifest["suite_sha"]
        ):
            raise ValueError("实现、模式、模型、题库或策略有变化，请用新目录")
    else:
        root.mkdir(parents=True, exist_ok=False)
        atomic(root / "manifest.json", dict(manifest, environment=environment(), revision=revision()))
        atomic(root / "tasks.json", tasks)
    if args.export:
        print(root)
        return 0
    lock = root / ".running"
    lock.touch(exist_ok=False)
    try:
        return execute(args, root, profiles, manifest, tasks, caps)
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        sys.exit(main(parser().parse_args()))
    except (OSError, ValueError, KeyError, ImportError) as exc:
        sys.exit(str(exc))
