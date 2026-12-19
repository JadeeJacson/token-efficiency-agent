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
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=ARMS)
    mode = p.add_mutually_exclusive_group()
    for name in ("offline", "live", "export"):
        mode.add_argument("--" + name, action="store_true")
    p.add_argument("--part", choices=("first", "rest", "all"), default="first")
    p.add_argument("--repeats", type=int, choices=range(1, 6), default=1)
    p.add_argument("--order-seed", type=int, default=42)
    p.add_argument("--out", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--policy", type=Path)
    p.add_argument("--config", type=Path, default=Path("config.toml"))
    p.add_argument("--profile", default="flash38")
    p.add_argument("--aux-profile")
    p.add_argument("--window", type=int)
    p.add_argument("--max-tokens", type=int, default=8192)
    p.add_argument("--headroom", type=int, default=2048)
    p.add_argument("--stop-errors", type=int, default=2)
    p.add_argument("--max-requests", type=int)
    p.add_argument("--max-total-tokens", type=int)
    p.add_argument("--max-cny", type=float)
    p.add_argument("--job-tokens", type=int, default=5000000)
    p.add_argument("--job-cny", type=float, default=5)
    return p


def metering(profiles):
    # Both endpoints share one ledger. Reserve against the most expensive combination.
    for p in profiles.values():
        if not p.prices or any(not math.isfinite(p.prices[k]) or p.prices[k] < 0 or
                               (not p.prices[k] and k != "cached") for k in ("input", "cached", "output")):
            raise ValueError("请检查各模型单价")
    return replace(profiles["base"], prices={k: max(p.prices[k] for p in profiles.values())
                                             for k in ("input", "cached", "output")})


def execute(a, root, profiles, manifest, tasks, caps):
    ledger = Ledger(root, a, metering(profiles)) if a.live else None
    if ledger:
        if ledger.reserved > min(micro(a.max_cny), micro(a.job_cny)):
            raise ValueError("金额不足以预留一个窗口")
        append(root/"limits.jsonl", dict(at=time.time(), **caps))
    folder = root/"rows"
    folder.mkdir(exist_ok=True)
    rows, pending = [], []
    for job in manifest["jobs"]:
        path = folder/(fingerprint(job["key"]) + ".json")
        if path.exists():
            row = read(path)
            if (any(row.get(k) != v for k, v in job.items())
                    or row["task_sha"] != fingerprint(tasks[job["task_id"]])):
                raise ValueError("试次记录不匹配 " + job["key"])
            rows.append(row)
        else:
            pending.append((job, path))
    errors = 0
    try:
        for job, path in pending:
            task = tasks[job["task_id"]]
            public = public_task(task, job["policy"]["source"])
            model = Model(job, profiles, ledger, root, a.max_tokens)
            agent = Delivery(model, Session(root/"sessions"), job, public)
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
            errors = errors+1 if error else 0
            if ledger:
                print(len(rows), job["key"], row["status"], row["passed"], flush=True)
            if errors >= a.stop_errors or row["status"] == "bad_usage":
                break
    finally:
        status = finish(root, manifest, rows, ledger)
    return status


def main(a):
    if a.resume and (not a.out or not (a.offline or a.live)):
        raise ValueError("续跑需 --out 和原执行模式")
    if a.policy and a.stage != "holdout":
        raise ValueError("--policy 仅用于 holdout")
    if a.live and a.stage == "holdout" and (not a.policy or a.part != "all"):
        raise ValueError("留验先冻结 --policy，使用 --part all")
    frozen = validate(read(a.policy)) if a.policy else None
    jobs, tasks = plan(a.stage, a.part, a.repeats, a.order_seed, frozen)
    bound = sum(j["bound"] for j in jobs)
    if a.max_tokens <= 0 or a.headroom < 0 or a.stop_errors < 1:
        raise ValueError("请检查输出、窗口预留与连续异常上限")
    caps = validate_limits(a) if a.live else {}
    print(a.stage, a.part, "输入", len(tasks), "试次", len(jobs), "请求上界", bound)
    if not (a.offline or a.export or a.live):
        return 0
    profiles = {}
    if a.live:
        config = load_config(a.config)
        profiles["base"] = get_profile(config, a.profile)
        if any(j["policy"]["source"] in ("aux", "hybrid") for j in jobs):
            if not a.aux_profile:
                raise ValueError("辅助提取需要 --aux-profile")
            profiles["aux"] = get_profile(config, a.aux_profile)
        metering(profiles)
    details = {k: dict(name=p.name, model=p.model, prices=p.prices, effort=p.reasoning_effort,
                       thinking=p.enable_thinking, endpoint_sha=fingerprint(p.base_url))
               for k, p in profiles.items()}
    code = sources(*[p.relative_to(ROOT).as_posix() for d in ("agent", "lab", "evals", "r5a", "r5b")
                     for p in sorted((ROOT/d).rglob("*.py"))], "evals/pilot/catalog.json", "r4/r4-frozen.json")
    mode = "live" if a.live else "export" if a.export else "offline"
    manifest = dict(version=VERSION, stage=a.stage, part=a.part, mode=mode,
                    order_seed=a.order_seed, repeats=a.repeats, implementation=code,
                    suite_sha=fingerprint(tasks), profiles=details, jobs=jobs, max_tokens=a.max_tokens,
                    window=a.window, headroom=a.headroom)
    root = a.out or Path("eval-runs/local")/time.strftime(f"r5b-{a.stage}-{a.part}-%Y%m%d-%H%M%S")
    if a.resume:
        prev = read(root/"manifest.json")
        if any(prev.get(k) != v for k, v in manifest.items()) or fingerprint(read(root/"tasks.json")) != manifest["suite_sha"]:
            raise ValueError("实现、模式、模型、题库或策略有变化，请用新目录")
    else:
        root.mkdir(parents=True, exist_ok=False)
        atomic(root/"manifest.json", dict(manifest, environment=environment(), revision=revision()))
        atomic(root/"tasks.json", tasks)
    if a.export:
        print(root)
        return 0
    lock = root/".running"
    lock.touch(exist_ok=False)
    try:
        return execute(a, root, profiles, manifest, tasks, caps)
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        sys.exit(main(parser().parse_args()))
    except (OSError, ValueError, KeyError, ImportError) as exc:
        sys.exit(str(exc))
