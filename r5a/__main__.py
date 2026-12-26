"""R5A • preview by default. --offline never loads a model profile."""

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
from . import VERSION
from .catalog import configure, METHODS, SIZES, recall, search
from .client import Client, Responses
from .measure import assess, finish
from .runtime import Pilot
from .suite import EXAMPLE, STAGES, history_text, plan, validate


def parser():
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("stage", choices=(*STAGES, "rank"))
    mode = arg_parser.add_mutually_exclusive_group()
    for name in ("offline", "live", "export"):
        mode.add_argument("--" + name, action="store_true")
    arg_parser.add_argument("--part", choices=("first", "rest", "all"), default="first")
    arg_parser.add_argument("--embedding-dir", type=Path)
    arg_parser.add_argument("--methods", nargs="+", choices=METHODS)
    arg_parser.add_argument("--sizes", nargs="+", type=int, choices=SIZES)
    arg_parser.add_argument("--repeats", type=int, choices=range(1, 6), default=1)
    arg_parser.add_argument("--order-seed", type=int, default=42)
    arg_parser.add_argument("--out", type=Path)
    arg_parser.add_argument("--resume", action="store_true")
    arg_parser.add_argument("--policy", type=Path)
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


def rank_only(tasks, out, encoder):
    from statistics import mean

    rows = []
    for tid, task in tasks.items():
        for index, step in enumerate(task["steps"]):
            if not step["name"]:
                continue
            for method in METHODS[2:]:
                hits = search(task["names"], step["query"], method)
                rows.append(
                    dict(
                        task=tid,
                        step=index,
                        method=method,
                        n=len(task["names"]),
                        top=hits[:5],
                        **recall(hits, step["name"]),
                    )
                )
    for method in METHODS[2:]:
        subset = [row for row in rows if row["method"] == method]
        print(
            method,
            len(subset),
            {
                key: round(mean(row[key] for row in subset), 4)
                for key in ("recall1", "recall3", "recall5", "rr")
            },
        )
    if out:
        out.mkdir(parents=True, exist_ok=False)
        atomic(
            out / "rank.json", dict(version=VERSION, encoder=encoder, suite_sha=fingerprint(tasks), rows=rows)
        )
    return 0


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
            cls = Responses if args.stage == "native" else Client
            model = cls(job, profiles, ledger, root, args.max_tokens)
            agent = Pilot(model, Session(root / "sessions"), job, task, manifest["policy"])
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
    return status


def main(args):
    if args.resume and (not args.out or not (args.offline or args.live)):
        raise ValueError("续跑需 --out 和原执行模式")
    if args.sizes and (len(args.sizes) != len(set(args.sizes)) or args.stage not in ("discover", "rank")):
        raise ValueError("--sizes 仅用于目录实验，不可重复")
    if args.policy and args.stage != "holdout":
        raise ValueError("--policy 仅用于 holdout")
    if args.live and args.stage == "holdout" and not args.policy:
        raise ValueError("留验前先冻结 --policy")
    if args.live and args.stage == "native" and not args.profile:
        raise ValueError("native 必须显式指定支持 Responses 和 hosted tool search 的 --profile")
    if args.methods and (
        args.stage != "discover"
        or len(args.methods) != len(set(args.methods))
        or not {"bm25", "eager"}.intersection(args.methods)
    ):
        raise ValueError("--methods 只用于 discover，须含 eager 或 bm25，且无重复")
    encoder = configure(args.embedding_dir)
    sizes = tuple(sorted(args.sizes or SIZES))
    policy = validate(read(args.policy) if args.policy else EXAMPLE) if args.stage == "holdout" else None
    if args.stage == "rank":
        if args.live or args.resume or args.export or args.repeats != 1:
            raise ValueError("rank 仅支持离线排名")
        return rank_only(plan("discover", args.part, sizes=sizes)[1], args.out, encoder)
    jobs, tasks = plan(args.stage, args.part, args.order_seed, sizes, args.repeats)
    if args.methods:
        jobs = [trial_job for trial_job in jobs if trial_job["arm"] in args.methods]
    if args.stage == "discover":
        reference = "eager" if not args.methods or "eager" in args.methods else "bm25"
        for job in jobs:
            job["reference"] = reference
    bound = sum(trial_job["bound"] for trial_job in jobs)
    if args.max_requests is None:
        args.max_requests = bound + 50
    # Explicit safety budgets for this directory. Do not multiply spend caps with repeats.
    cap = dict(micro=6, route=10, discover=22, cache=24, native=24, holdout=12)[args.stage]
    cap *= dict(first=1, rest=2, all=3)[args.part]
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
        if args.stage == "native" and current_profile.enable_thinking is not None:
            raise ValueError("原生 Responses 请使用独立配置并移除 enable_thinking")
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
            for directory in ("agent", "lab", "evals", "r5a")
            for path in sorted((ROOT / directory).rglob("*.py"))
        ],
        "evals/pilot/catalog.json",
        "r4/r4-frozen.json",
    )
    mode = "live" if args.live else "export" if args.export else "offline"
    manifest = dict(
        version=VERSION,
        encoder=encoder,
        stage=args.stage,
        part=args.part,
        mode=mode,
        order_seed=args.order_seed,
        repeats=args.repeats,
        policy=policy,
        implementation=code,
        suite_sha=fingerprint(tasks),
        profile=profile,
        jobs=jobs,
        max_tokens=args.max_tokens,
        window=args.window,
        headroom=args.headroom,
    )
    root = args.out or Path("eval-runs/local") / time.strftime(f"r5a-{args.stage}-{args.part}-%Y%m%d-%H%M%S")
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
        from .catalog import definition

        atomic(
            root / "catalog.json",
            {
                count: vars(definition(count))
                for count in sorted({name for task in tasks.values() for name in task["names"]})
            },
        )
        atomic(
            root / "histories.json",
            {
                str(key): history_text(key)
                for key in sorted({task["history"] for task in tasks.values() if "history" in task})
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
