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
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=(*STAGES, "rank"))
    mode = p.add_mutually_exclusive_group()
    for name in ("offline", "live", "export"):
        mode.add_argument("--" + name, action="store_true")
    p.add_argument("--part", choices=("first", "rest", "all"), default="first")
    p.add_argument("--embedding-dir", type=Path)
    p.add_argument("--methods", nargs="+", choices=METHODS)
    p.add_argument("--sizes", nargs="+", type=int, choices=SIZES)
    p.add_argument("--repeats", type=int, choices=range(1, 6), default=1)
    p.add_argument("--order-seed", type=int, default=42)
    p.add_argument("--out", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--policy", type=Path)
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


def rank_only(tasks, out, encoder):
    from statistics import mean
    rows = []
    for tid, task in tasks.items():
        for i, step in enumerate(task["steps"]):
            if not step["name"]:
                continue
            for method in METHODS[2:]:
                hits = search(task["names"], step["query"], method)
                rows.append(dict(task=tid, step=i, method=method, n=len(task["names"]),
                                 top=hits[:5], **recall(hits, step["name"])))
    for method in METHODS[2:]:
        subset = [r for r in rows if r["method"] == method]
        print(method, len(subset), {k: round(mean(r[k] for r in subset), 4)
                                    for k in ("recall1", "recall3", "recall5", "rr")})
    if out:
        out.mkdir(parents=True, exist_ok=False)
        atomic(out/"rank.json", dict(version=VERSION, encoder=encoder, suite_sha=fingerprint(tasks), rows=rows))
    return 0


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
            cls = Responses if a.stage == "native" else Client
            model = cls(j, profiles, ledger, root, a.max_tokens)
            agent = Pilot(model, Session(root/"sessions"), j, task, manifest["policy"])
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
    return status


def main(a):
    if a.resume and (not a.out or not (a.offline or a.live)):
        raise ValueError("续跑需 --out 和原执行模式")
    if a.sizes and (len(a.sizes) != len(set(a.sizes)) or a.stage not in ("discover", "rank")):
        raise ValueError("--sizes 仅用于目录实验，不可重复")
    if a.policy and a.stage != "holdout":
        raise ValueError("--policy 仅用于 holdout")
    if a.live and a.stage == "holdout" and not a.policy:
        raise ValueError("留验前先冻结 --policy")
    if a.live and a.stage == "native" and not a.profile:
        raise ValueError("native 必须显式指定支持 Responses 和 hosted tool search 的 --profile")
    if a.methods and (a.stage != "discover" or len(a.methods) != len(set(a.methods)) or
                      not {"bm25", "eager"}.intersection(a.methods)):
        raise ValueError("--methods 只用于 discover，须含 eager 或 bm25，且无重复")
    encoder = configure(a.embedding_dir)
    sizes = tuple(sorted(a.sizes or SIZES))
    policy = validate(read(a.policy) if a.policy else EXAMPLE) if a.stage == "holdout" else None
    if a.stage == "rank":
        if a.live or a.resume or a.export or a.repeats != 1:
            raise ValueError("rank 仅支持离线排名")
        return rank_only(plan("discover", a.part, sizes=sizes)[1], a.out, encoder)
    jobs, tasks = plan(a.stage, a.part, a.order_seed, sizes, a.repeats)
    if a.methods:
        jobs = [j for j in jobs if j["arm"] in a.methods]
    if a.stage == "discover":
        reference = "eager" if not a.methods or "eager" in a.methods else "bm25"
        for job in jobs:
            job["reference"] = reference
    bound = sum(j["bound"] for j in jobs)
    if a.max_requests is None:
        a.max_requests = bound + 50
    # Explicit safety budgets for this directory. Do not multiply spend caps with repeats.
    cap = dict(micro=6, route=10, discover=22, cache=24, native=24, holdout=12)[a.stage]
    cap *= dict(first=1, rest=2, all=3)[a.part]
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
        if a.stage == "native" and p.enable_thinking is not None:
            raise ValueError("原生 Responses 请使用独立配置并移除 enable_thinking")
        profiles["base"] = p
        profile = dict(name=p.name, model=p.model, prices=p.prices, effort=p.reasoning_effort,
                       thinking=p.enable_thinking, endpoint_sha=fingerprint(p.base_url))
    code = sources(*[p.relative_to(ROOT).as_posix() for d in ("agent", "lab", "evals", "r5a")
                     for p in sorted((ROOT/d).rglob("*.py"))],
                   "evals/pilot/catalog.json", "r4/r4-frozen.json")
    mode = "live" if a.live else "export" if a.export else "offline"
    manifest = dict(version=VERSION, encoder=encoder, stage=a.stage, part=a.part, mode=mode,
                    order_seed=a.order_seed, repeats=a.repeats, policy=policy, implementation=code,
                    suite_sha=fingerprint(tasks), profile=profile, jobs=jobs, max_tokens=a.max_tokens,
                    window=a.window, headroom=a.headroom)
    root = a.out or Path("eval-runs/local")/time.strftime(f"r5a-{a.stage}-{a.part}-%Y%m%d-%H%M%S")
    if a.resume:
        prev = read(root/"manifest.json")
        if any(prev.get(k) != v for k, v in manifest.items()) or fingerprint(read(root/"tasks.json")) != manifest["suite_sha"]:
            raise ValueError("实现、模式、模型、题库或策略有变化，请用新目录")
    else:
        root.mkdir(parents=True, exist_ok=False)
        atomic(root/"manifest.json", dict(manifest, environment=environment(), revision=revision()))
        atomic(root/"tasks.json", tasks)
    if a.export:
        from .catalog import definition
        atomic(root/"catalog.json", {n: vars(definition(n)) for n in sorted({n for t in tasks.values() for n in t["names"]})})
        atomic(root/"histories.json", {str(k): history_text(k) for k in sorted({t["history"] for t in tasks.values() if "history" in t})})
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

