"""R4 staged evaluation. Preview by default. Each live invocation has a separate ledger."""

import argparse
from collections import Counter as Counts
from dataclasses import replace
import json
from pathlib import Path
import sys
import time

from agent.config import get_profile, load_config
from evals.engine import atomic, run_trial
from evals.pilot.__main__ import pack
from evals.pilot.client import append
from evals.pilot.measure import read
from evals.pilot.runtime import options
from evals.provenance import ROOT, environment, fingerprint, revision, sources
from evals.scale.__main__ import validate_limits
from evals.scale.budget import Ledger, micro
from evals.scale.cases import Counter
from evals.scale.report import assess_run, save, summarize
from . import VERSION
from .runtime import Client, Pilot, scan
from .suite import EXAMPLE, STAGES, plan

# Requests, millions of tokens, CNY. Per invocation. Preflight reserves a full window.
CAPS = {
    "boundary": (2800, 7, 7),
    "orders": (2250, 7, 7),
    "state": (1650, 20, 20),
    "cache": (1350, 28, 28),
    "repo": (1100, 18, 18),
    "joint": (1350, 16, 16),
    "holdout": (1500, 6, 6),
}
PARTS = {"first": (950, 4, 4), "rest": (1850, 5, 5)}


def parser():
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("stage", choices=(*STAGES, "scan"))
    mode = arg_parser.add_mutually_exclusive_group()
    for name in ("offline", "live", "export"):
        mode.add_argument("--" + name, action="store_true")
    arg_parser.add_argument("--part", choices=["first", "rest", "all"], default="all")
    arg_parser.add_argument("--order-seed", type=int, default=42)
    arg_parser.add_argument("--out", type=Path)
    arg_parser.add_argument("--resume", action="store_true")
    arg_parser.add_argument("--policy", type=Path, help="冻结的 holdout 路由 JSON")
    arg_parser.add_argument("--config", type=Path, default=Path("config.toml"))
    arg_parser.add_argument("--profile", default="flash38")
    arg_parser.add_argument("--window", type=int, help="真实服务端窗口，live 必填")
    arg_parser.add_argument("--max-tokens", type=int, default=8192)
    arg_parser.add_argument("--headroom", type=int, default=2048)
    arg_parser.add_argument("--stop-errors", type=int, default=2)
    arg_parser.add_argument("--max-requests", type=int)
    arg_parser.add_argument("--max-total-tokens", type=int)
    arg_parser.add_argument("--max-cny", type=float)
    arg_parser.add_argument("--job-tokens", type=int, default=4_000_000)
    arg_parser.add_argument("--job-cny", type=float, default=4.0)
    return arg_parser


def limits(args):
    req, millions, cny = PARTS.get(args.part, CAPS[args.stage])
    if args.max_requests is None:
        args.max_requests = req
    if args.max_total_tokens is None:
        args.max_total_tokens = millions * 1_000_000
    if args.max_cny is None:
        args.max_cny = cny
    if args.max_tokens <= 0 or args.headroom < 0 or args.stop_errors <= 0:
        raise ValueError("输出、连续错误上限须为正，预留不能为负")
    return validate_limits(args) if args.live else {}


def route(args):
    if args.policy and args.stage != "holdout":
        raise ValueError("--policy 仅用于 holdout")
    if args.stage != "holdout":
        return None
    if args.live and not args.policy:
        raise ValueError("留验实测前请用 --policy 指定已冻结的规则")
    rules = read(args.policy) if args.policy else EXAMPLE
    if set(rules) != {"code", "log"}:
        raise ValueError("需分别冻结 code / log")
    for rule in rules.values():
        if (
            set(rule) != {"limit", "mode"}
            or rule["mode"] not in ("indexed", "preview")
            or type(rule["limit"]) is not int
            or rule["limit"] < 0
        ):
            raise ValueError("检查路由模式与阈值")
    return rules


def finish(root, manifest, rows, ledger):
    report = save(root, manifest, rows, ledger)
    # R3's summary key does not contain our intervention. Keep the cells separate.
    skipped = report["budget"].get("interrupted_jobs", [])
    report["summary"] = []
    for cond in sorted({job["condition"] for job in manifest["jobs"]}):
        subset = [row for row in rows if row["condition"] == cond]
        groups = summarize(subset, [], skipped)["summary"]
        report["summary"].extend(dict(group, condition=cond) for group in groups)
    report["status_counts"] = dict(Counts(row["status"] for row in rows))
    report["limits_hit"] = dict(
        turns=sum(row["stop"] == "max_turns" for row in rows),
        window=sum(row["status"] == "window_blocked" for row in rows),
        length=sum(row["length_stops"] for row in rows),
    )
    atomic(root / "report.json", report)
    pack(root)
    print(
        root,
        report["status_counts"],
        "pending",
        len(report["pending"]),
        "pairs",
        len(report["pairs"]),
        "limits",
        report["limits_hit"],
        flush=True,
    )
    return report


def execute(args, root, profiles, manifest, tasks, caps):
    ledger = Ledger(root, args, profiles["base"]) if args.live else None
    if ledger:
        if ledger.reserved > min(micro(args.max_cny), micro(args.job_cny)):
            raise ValueError("预算不足以预留一个窗口，请检查报价与单题上限")
        append(root / "limits.jsonl", dict(at=time.time(), **caps))
    folder = root / "rows"
    folder.mkdir(exist_ok=True)
    rows, pending = [], []
    for job in manifest["jobs"]:
        path = folder / (fingerprint(job["key"]) + ".json")
        if path.exists():
            row = read(path)
            if any(row.get(key) != value for key, value in job.items()) or row["task_sha"] != fingerprint(
                tasks[job["task_id"]]["task"]
            ):
                raise ValueError("试次记录不匹配 " + job["key"])
            rows.append(row)
        else:
            pending.append((job, path))
    errors = 0
    try:
        for job, path in pending:
            record = tasks[job["task_id"]]
            model = Client(job, profiles, ledger, root, args.max_tokens)
            model.counter, model.route = Counter(), manifest["policy"]
            cfg = replace(options(job["point"], job["arm"]), turns=job["turn_cap"])
            trial = run_trial(model, record["task"], job["repeat"], root, cfg=cfg, factory=Pilot)
            if ledger and ledger.stop:
                print("暂停", ledger.stop, job["key"])
                break
            row = assess_run(root, job, record, trial, model)
            row["length_stops"] = sum(call.get("finished") == "length" for call in model.calls)
            row["peak_reservation"] = getattr(model, "peak_reservation", None)
            atomic(path, row)
            rows.append(row)
            print(f"{len(rows)}/{len(manifest['jobs'])}", row["key"], row["status"], flush=True)
            errors = errors + 1 if row["status"] == "error" else 0
            if errors >= args.stop_errors or row["status"] == "script_error":
                break
    finally:
        report = finish(root, manifest, rows, ledger)
    return 2 if report["pending"] or report["invalid"] or (ledger and not report["all_measured"]) else 0


def main(args):
    if args.stage == "scan":
        if args.live or args.export or args.resume or args.policy or args.part != "all":
            raise ValueError("scan 仅作离线推演")
        print(json.dumps(list(scan()), indent=2))
        return 0
    if args.resume and (not args.out or not (args.offline or args.live)):
        raise ValueError("续跑需 --out 和原运行模式")
    policy = route(args)
    jobs, tasks = plan(args.stage, policy, args.part, args.order_seed, args.live)
    caps = limits(args)
    print(
        args.stage,
        args.part,
        "输入",
        len(tasks),
        "试次",
        len(jobs),
        "请求理论上界",
        sum(job["bound"] for job in jobs),
        "预算上限",
        args.max_requests,
        args.max_total_tokens,
        args.max_cny,
        flush=True,
    )
    if not (args.offline or args.export or args.live):
        return 0
    profile, profiles = {}, {}
    if args.live:
        current_profile = get_profile(load_config(args.config), args.profile)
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
        "evals/scale/r3.csv",
        "evals/r4/catalog.csv",
    )
    mode = "live" if args.live else "export" if args.export else "offline"
    manifest = dict(
        version=VERSION,
        stage=args.stage,
        part=args.part,
        mode=mode,
        order_seed=args.order_seed,
        policy=policy,
        implementation=code,
        suite_sha=fingerprint(tasks),
        profile=profile,
        jobs=jobs,
        max_tokens=args.max_tokens,
        window=args.window,
        headroom=args.headroom,
    )
    root = args.out or Path("eval-runs/local") / time.strftime(f"r4-{args.stage}-{args.part}-%Y%m%d-%H%M%S")
    if args.resume:
        prev = read(root / "manifest.json")
        if (
            any(prev.get(key) != value for key, value in manifest.items())
            or fingerprint(read(root / "tasks.json")) != manifest["suite_sha"]
        ):
            raise ValueError("实现、模式、模型、题库或路由改变，请使用新目录")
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
