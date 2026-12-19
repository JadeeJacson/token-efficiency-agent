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
from r5a.catalog import configure, definition
from r5a.client import Client
from r5a.measure import finish
from . import VERSION
from .audit import analysis
from .runtime import Pilot, assess
from .suite import STAGES, plan


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=STAGES)
    mode = p.add_mutually_exclusive_group()
    for name in ("offline", "live", "export"):
        mode.add_argument("--" + name, action="store_true")
    p.add_argument("--part", choices=("first", "rest", "all"), default="all")
    p.add_argument("--sizes", nargs="+", type=int)
    p.add_argument("--repeats", type=int, choices=range(1, 6))
    p.add_argument("--order-seed", type=int, default=42)
    p.add_argument("--out", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--config", type=Path, default=Path("config.toml"))
    p.add_argument("--profile")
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


def execute(a, root, profiles, manifest, tasks, caps):
    ledger = Ledger(root, a, profiles["base"]) if a.live else None
    if ledger:
        if ledger.reserved > min(micro(a.max_cny), micro(a.job_cny)):
            raise ValueError("单题或整批金额不足一个窗口的预留，请核实最高单价与上限")
        append(root/"limits.jsonl", dict(at=time.time(), **caps))
    folder = root/"rows"
    folder.mkdir(exist_ok=True)
    rows, pending = [], []
    for j in manifest["jobs"]:
        path = folder/(fingerprint(j["key"]) + ".json")
        if path.exists():
            row = read(path)
            if any(row.get(k) != v for k, v in j.items()) or row["task_sha"] != fingerprint(tasks[j["task_id"]]):
                raise ValueError("试次记录不匹配 " + j["key"])
            rows.append(row)
        else:
            pending.append((j, path))
    errors = 0
    try:
        for j, path in pending:
            task = tasks[j["task_id"]]
            model = Client(j, profiles, ledger, root, a.max_tokens)
            agent = Pilot(model, Session(root/"sessions"), j, task)
            if not profiles:
                model.pilot, model.task = agent, task
            error = None
            try:
                agent.play(task)
            except (RuntimeError, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                if not ledger:
                    raise
                if ledger.stop:
                    print("暂停", ledger.stop, j["key"])
                    break
                error = "window_blocked" if str(exc) == "window_preflight" else "error"
                print(j["key"], type(exc).__name__, getattr(getattr(exc, "response", None), "status_code", ""))
            row = assess(agent, task, error)
            atomic(path, row)
            rows.append(row)
            errors = errors+1 if error else 0
            if ledger or len(rows) % 100 == 0:
                print(f"{len(rows)}/{len(manifest['jobs'])}", j["key"], row["status"],
                      row["passed"], row["stop"], flush=True)
            if errors >= a.stop_errors or row["status"] == "bad_usage":
                break
    finally:
        status = finish(root, manifest, rows, ledger)
        if ledger:
            report = read(root/"report.json")
            budget = report["budget"]
            bad = set(budget["interrupted_jobs"])
            bad.update(r["key"] for r in rows if set(r["attempts"]) & set(budget["unknown"]))
            report.update(analysis(manifest["jobs"], rows, bad))
            atomic(root/"report.json", report)
            pack(root)
            print("纳入试次", report["included"], "排除组数", len(report["excluded"]))
    return status


def main(a):
    if a.resume and (not a.out or not (a.offline or a.live)):
        raise ValueError("续跑需 --out 和原执行模式")
    configure(None)
    sizes = sorted(a.sizes) if a.sizes else None
    repeats = a.repeats or (3 if a.stage == "confirm" else 1)
    jobs, tasks = plan(a.stage, a.part, a.order_seed, sizes, repeats)
    bound = sum(j["bound"] for j in jobs)
    if a.max_requests is None:
        a.max_requests = bound + 50
    cap = dict(query=5, snapshot=8, availability=5, scale=16, confirm=5)[a.stage]
    if a.max_total_tokens is None:
        a.max_total_tokens = cap*1000000
    if a.max_cny is None:
        a.max_cny = cap
    if a.max_tokens <= 0 or a.headroom < 0:
        raise ValueError("请检查输出和预留")
    caps = validate_limits(a) if a.live else {}
    print(a.stage, a.part, "输入", len(tasks), "试次", len(jobs), "正常请求上界", bound,
          "预算上限", a.max_requests, a.max_total_tokens, a.max_cny, flush=True)
    if not (a.offline or a.export or a.live):
        return 0
    profiles, profile = {}, {}
    if a.live:
        p = get_profile(load_config(a.config), a.profile or "flash38")
        profiles["base"] = p
        profile = dict(name=p.name, model=p.model, prices=p.prices, effort=p.reasoning_effort,
                       thinking=p.enable_thinking, endpoint_sha=fingerprint(p.base_url))
    code = sources(*[p.relative_to(ROOT).as_posix() for d in ("agent", "lab", "evals", "r5a", "r5a5")
                     for p in sorted((ROOT/d).rglob("*.py"))],
                   "evals/pilot/catalog.json", "r4/r4-frozen.json")
    mode = "live" if a.live else "export" if a.export else "offline"
    manifest = dict(version=VERSION, encoder="concept-v1", stage=a.stage, part=a.part, mode=mode,
                    order_seed=a.order_seed, repeats=repeats, sizes=sizes, implementation=code,
                    suite_sha=fingerprint(tasks), profile=profile, jobs=jobs, max_tokens=a.max_tokens,
                    window=a.window, headroom=a.headroom)
    root = a.out or Path("eval-runs/local")/time.strftime(f"r5a5-{a.stage}-{a.part}-%Y%m%d-%H%M%S")
    if a.resume:
        prev = read(root/"manifest.json")
        if any(prev.get(k) != v for k, v in manifest.items()) or fingerprint(read(root/"tasks.json")) != manifest["suite_sha"]:
            raise ValueError("实现、模式、模型、题库或策略有变化，请用新目录")
    else:
        root.mkdir(parents=True, exist_ok=False)
        atomic(root/"manifest.json", dict(manifest, environment=environment(), revision=revision()))
        atomic(root/"tasks.json", tasks)
    if a.export:
        atomic(root/"catalog.json", {n: vars(definition(n)) for n in sorted({n for t in tasks.values() for n in t["names"]})})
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

