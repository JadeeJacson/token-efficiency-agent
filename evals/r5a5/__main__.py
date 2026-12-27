"""R5A.5 • preview by default. --offline never loads a model profile."""

import argparse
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
from evals.pilot.__main__ import pack
from evals.r5a.catalog import configure, definition
from evals.r5a.client import Client
from evals.r5a.measure import finish
from . import VERSION
from .audit import analysis
from .runtime import Pilot, assess
from .suite import STAGES, plan


def parser():
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("stage", choices=STAGES)
    mode = arg_parser.add_mutually_exclusive_group()
    for name in ("offline", "live", "export"):
        mode.add_argument("--" + name, action="store_true")
    arg_parser.add_argument("--part", choices=("first", "rest", "all"), default="all")
    arg_parser.add_argument("--sizes", nargs="+", type=int)
    arg_parser.add_argument("--repeats", type=int, choices=range(1, 6))
    arg_parser.add_argument("--order-seed", type=int, default=42)
    arg_parser.add_argument("--out", type=Path)
    arg_parser.add_argument("--resume", action="store_true")
    arg_parser.add_argument("--config", type=Path, default=Path("config.toml"))
    arg_parser.add_argument("--profile")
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


def execute(args, root, profiles, manifest, tasks, caps):
    ledger = Ledger(root, args, profiles["base"]) if args.live else None
    if ledger:
        if ledger.reserved > min(micro(args.max_cny), micro(args.job_cny)):
            raise ValueError("单题或整批金额不足一个窗口的预留，请核实最高单价与上限")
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
            model = Client(job, profiles, ledger, root, args.max_tokens)
            agent = Pilot(model, Session(root / "sessions"), job, task)
            if not profiles:
                model.pilot, model.task = agent, task
            error = None
            try:
                agent.play(task)
            except (RuntimeError, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                if not ledger:
                    raise
                if ledger.stop:
                    print("暂停", ledger.stop, job["key"])
                    break
                error = "window_blocked" if str(exc) == "window_preflight" else "error"
                print(
                    job["key"], type(exc).__name__, getattr(getattr(exc, "response", None), "status_code", "")
                )
            row = assess(agent, task, error)
            atomic(path, row)
            rows.append(row)
            errors = errors + 1 if error else 0
            if ledger or len(rows) % 100 == 0:
                print(
                    f"{len(rows)}/{len(manifest['jobs'])}",
                    job["key"],
                    row["status"],
                    row["passed"],
                    row["stop"],
                    flush=True,
                )
            if errors >= args.stop_errors or row["status"] == "bad_usage":
                break
    finally:
        status = finish(root, manifest, rows, ledger)
        if ledger:
            report = read(root / "report.json")
            budget = report["budget"]
            bad = set(budget["interrupted_jobs"])
            bad.update(record["key"] for record in rows if set(record["attempts"]) & set(budget["unknown"]))
            report.update(analysis(manifest["jobs"], rows, bad))
            atomic(root / "report.json", report)
            pack(root)
            print("纳入试次", report["included"], "排除组数", len(report["excluded"]))
    return status


def main(args):
    if args.resume and (not args.out or not (args.offline or args.live)):
        raise ValueError("续跑需 --out 和原执行模式")
    configure(None)
    sizes = sorted(args.sizes) if args.sizes else None
    repeats = args.repeats or (3 if args.stage == "confirm" else 1)
    jobs, tasks = plan(args.stage, args.part, args.order_seed, sizes, repeats)
    bound = sum(job["bound"] for job in jobs)
    if args.max_requests is None:
        args.max_requests = bound + 50
    cap = dict(query=5, snapshot=8, availability=5, scale=16, confirm=5)[args.stage]
    if args.max_total_tokens is None:
        args.max_total_tokens = cap * 1000000
    if args.max_cny is None:
        args.max_cny = cap
    if args.max_tokens <= 0 or args.headroom < 0:
        raise ValueError("请检查输出和预留")
    caps = validate_limits(args) if args.live else {}
    print(
        args.stage,
        args.part,
        "输入",
        len(tasks),
        "试次",
        len(jobs),
        "正常请求上界",
        bound,
        "预算上限",
        args.max_requests,
        args.max_total_tokens,
        args.max_cny,
        flush=True,
    )
    if not (args.offline or args.export or args.live):
        return 0
    profiles, profile = {}, {}
    if args.live:
        current_profile = get_profile(load_config(args.config), args.profile or "flash38")
        profiles["base"] = current_profile
        profile = dict(
            name=current_profile.name,
            model=current_profile.model,
            prices=current_profile.prices,
            effort=current_profile.reasoning_effort,
            thinking=current_profile.enable_thinking,
            endpoint_sha=fingerprint(current_profile.base_url),
        )
    code = sources(
        *[
            path.relative_to(ROOT).as_posix()
            for directory in ("agent", "lab", "evals")
            for path in sorted((ROOT / directory).rglob("*.py"))
        ],
        "evals/pilot/catalog.json",
        "evals/r4/r4-frozen.json",
    )
    mode = "live" if args.live else "export" if args.export else "offline"
    manifest = dict(
        version=VERSION,
        encoder="concept-v1",
        stage=args.stage,
        part=args.part,
        mode=mode,
        order_seed=args.order_seed,
        repeats=repeats,
        sizes=sizes,
        implementation=code,
        suite_sha=fingerprint(tasks),
        profile=profile,
        jobs=jobs,
        max_tokens=args.max_tokens,
        window=args.window,
        headroom=args.headroom,
    )
    root = args.out or Path("eval-runs/local") / time.strftime(f"r5a5-{args.stage}-{args.part}-%Y%m%d-%H%M%S")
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
        atomic(
            root / "catalog.json",
            {
                count: vars(definition(count))
                for count in sorted({name for task in tasks.values() for name in task["names"]})
            },
        )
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
