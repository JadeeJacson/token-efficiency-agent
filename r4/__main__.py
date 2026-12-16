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
CAPS = {"boundary": (2800, 7, 7), "orders": (2250, 7, 7), "state": (1650, 20, 20),
        "cache": (1350, 28, 28), "repo": (1100, 18, 18), "joint": (1350, 16, 16),
        "holdout": (1500, 6, 6)}
PARTS = {"first": (950, 4, 4), "rest": (1850, 5, 5)}


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("stage", choices=(*STAGES, "scan"))
    mode = p.add_mutually_exclusive_group()
    for name in ("offline", "live", "export"):
        mode.add_argument("--" + name, action="store_true")
    p.add_argument("--part", choices=["first", "rest", "all"], default="all")
    p.add_argument("--order-seed", type=int, default=42)
    p.add_argument("--out", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--policy", type=Path, help="冻结的 holdout 路由 JSON")
    p.add_argument("--config", type=Path, default=Path("config.toml"))
    p.add_argument("--profile", default="flash38")
    p.add_argument("--window", type=int, help="真实服务端窗口，live 必填")
    p.add_argument("--max-tokens", type=int, default=8192)
    p.add_argument("--headroom", type=int, default=2048)
    p.add_argument("--stop-errors", type=int, default=2)
    p.add_argument("--max-requests", type=int)
    p.add_argument("--max-total-tokens", type=int)
    p.add_argument("--max-cny", type=float)
    p.add_argument("--job-tokens", type=int, default=4_000_000)
    p.add_argument("--job-cny", type=float, default=4.0)
    return p


def limits(a):
    req, millions, cny = PARTS.get(a.part, CAPS[a.stage])
    if a.max_requests is None:
        a.max_requests = req
    if a.max_total_tokens is None:
        a.max_total_tokens = millions * 1_000_000
    if a.max_cny is None:
        a.max_cny = cny
    if a.max_tokens <= 0 or a.headroom < 0 or a.stop_errors <= 0:
        raise ValueError("输出、连续错误上限须为正，预留不能为负")
    return validate_limits(a) if a.live else {}


def route(a):
    if a.policy and a.stage != "holdout":
        raise ValueError("--policy 仅用于 holdout")
    if a.stage != "holdout":
        return None
    if a.live and not a.policy:
        raise ValueError("留验实测前请用 --policy 指定已冻结的规则")
    rules = read(a.policy) if a.policy else EXAMPLE
    if set(rules) != {"code", "log"}:
        raise ValueError("需分别冻结 code / log")
    for r in rules.values():
        if (set(r) != {"limit", "mode"} or r["mode"] not in ("indexed", "preview")
                or type(r["limit"]) is not int or r["limit"] < 0):
            raise ValueError("检查路由模式与阈值")
    return rules


def finish(root, manifest, rows, ledger):
    report = save(root, manifest, rows, ledger)
    # R3's summary key does not contain our intervention. Keep the cells separate.
    skipped = report["budget"].get("interrupted_jobs", [])
    report["summary"] = []
    for cond in sorted({j["condition"] for j in manifest["jobs"]}):
        subset = [r for r in rows if r["condition"] == cond]
        groups = summarize(subset, [], skipped)["summary"]
        report["summary"].extend(dict(g, condition=cond) for g in groups)
    report["status_counts"] = dict(Counts(r["status"] for r in rows))
    report["limits_hit"] = dict(turns=sum(r["stop"] == "max_turns" for r in rows),
                                window=sum(r["status"] == "window_blocked" for r in rows),
                                length=sum(r["length_stops"] for r in rows))
    atomic(root / "report.json", report)
    pack(root)
    print(root, report["status_counts"], "pending", len(report["pending"]),
          "pairs", len(report["pairs"]), "limits", report["limits_hit"], flush=True)
    return report


def execute(a, root, profiles, manifest, tasks, caps):
    ledger = Ledger(root, a, profiles["base"]) if a.live else None
    if ledger:
        if ledger.reserved > min(micro(a.max_cny), micro(a.job_cny)):
            raise ValueError("预算不足以预留一个窗口，请检查报价与单题上限")
        append(root / "limits.jsonl", dict(at=time.time(), **caps))
    folder = root / "rows"
    folder.mkdir(exist_ok=True)
    rows, pending = [], []
    for j in manifest["jobs"]:
        path = folder / (fingerprint(j["key"]) + ".json")
        if path.exists():
            row = read(path)
            if any(row.get(k) != v for k, v in j.items()) or row["task_sha"] != fingerprint(tasks[j["task_id"]]["task"]):
                raise ValueError("试次记录不匹配 " + j["key"])
            rows.append(row)
        else:
            pending.append((j, path))
    errors = 0
    try:
        for j, path in pending:
            record = tasks[j["task_id"]]
            model = Client(j, profiles, ledger, root, a.max_tokens)
            model.counter, model.route = Counter(), manifest["policy"]
            cfg = replace(options(j["point"], j["arm"]), turns=j["turn_cap"])
            trial = run_trial(model, record["task"], j["repeat"], root, cfg=cfg, factory=Pilot)
            if ledger and ledger.stop:
                print("暂停", ledger.stop, j["key"])
                break
            row = assess_run(root, j, record, trial, model)
            row["length_stops"] = sum(c.get("finished") == "length" for c in model.calls)
            row["peak_reservation"] = getattr(model, "peak_reservation", None)
            atomic(path, row)
            rows.append(row)
            print(f"{len(rows)}/{len(manifest['jobs'])}", row["key"], row["status"], flush=True)
            errors = errors + 1 if row["status"] == "error" else 0
            if errors >= a.stop_errors or row["status"] == "script_error":
                break
    finally:
        report = finish(root, manifest, rows, ledger)
    return 2 if report["pending"] or report["invalid"] or (ledger and not report["all_measured"]) else 0


def main(a):
    if a.stage == "scan":
        if a.live or a.export or a.resume or a.policy or a.part != "all":
            raise ValueError("scan 仅作离线推演")
        print(json.dumps(list(scan()), indent=2))
        return 0
    if a.resume and (not a.out or not (a.offline or a.live)):
        raise ValueError("续跑需 --out 和原运行模式")
    policy = route(a)
    jobs, tasks = plan(a.stage, policy, a.part, a.order_seed, a.live)
    caps = limits(a)
    print(a.stage, a.part, "输入", len(tasks), "试次", len(jobs),
          "请求理论上界", sum(j["bound"] for j in jobs),
          "预算上限", a.max_requests, a.max_total_tokens, a.max_cny, flush=True)
    if not (a.offline or a.export or a.live):
        return 0
    profile, profiles = {}, {}
    if a.live:
        p = get_profile(load_config(a.config), a.profile)
        profiles["base"] = p
        profile = dict(name=p.name, model=p.model, prices=p.prices, effort=p.reasoning_effort,
                       thinking=p.enable_thinking, endpoint_sha=fingerprint(p.base_url))
    code = sources(*[p.relative_to(ROOT).as_posix() for d in ("agent", "lab", "evals", "r4")
                     for p in sorted((ROOT / d).rglob("*.py"))],
                   "evals/pilot/catalog.json", "evals/scale/r3.csv", "r4/catalog.csv")
    mode = "live" if a.live else "export" if a.export else "offline"
    manifest = dict(version=VERSION, stage=a.stage, part=a.part, mode=mode, order_seed=a.order_seed,
                    policy=policy, implementation=code, suite_sha=fingerprint(tasks), profile=profile,
                    jobs=jobs, max_tokens=a.max_tokens, window=a.window, headroom=a.headroom)
    root = a.out or Path("eval-runs/local") / time.strftime(f"r4-{a.stage}-{a.part}-%Y%m%d-%H%M%S")
    if a.resume:
        prev = read(root / "manifest.json")
        if any(prev.get(k) != v for k, v in manifest.items()) or fingerprint(read(root / "tasks.json")) != manifest["suite_sha"]:
            raise ValueError("实现、模式、模型、题库或路由改变，请使用新目录")
    else:
        root.mkdir(parents=True, exist_ok=False)
        atomic(root / "manifest.json", dict(manifest, environment=environment(), revision=revision()))
        atomic(root / "tasks.json", tasks)
    if a.export:
        print(root)
        return 0
    lock = root / ".running"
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
