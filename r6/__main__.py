"""R6 dev.2. Preview by default. Only continue and frozen holdout allow API calls."""
import argparse
import json
import math
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import ZipFile, ZIP_DEFLATED

from agent.config import get_profile, load_config
from evals.engine import atomic
from evals.provenance import environment, fingerprint, revision
from evals.scale.budget import Ledger, ScaleClient, micro
from . import VERSION
from .continuation import Script, continuation
from .effects import experiment
from .grade import compare, grade, pair_key
from .reporting import paired_summary, export_csv
from .audit import implementation, validate_freeze
from .probes import guard, protocol
from .suite import SEEDS, plan


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("group", choices=["all","protocol","effects","guard","continue","holdout"], nargs="?", default="all")
    p.add_argument("--part", choices=SEEDS, default="first")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    p.add_argument("--process", action="store_true", help="run effects fault in a disposable subprocess")
    p.add_argument("--out", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--frozen", type=Path)
    p.add_argument("--profile", default="flash38")
    p.add_argument("--config", type=Path, default=Path("config.toml"))
    p.add_argument("--window", type=int)
    p.add_argument("--max-tokens", type=int, default=2048)
    p.add_argument("--headroom", type=int, default=512)
    p.add_argument("--max-cny", type=float)
    p.add_argument("--max-total-tokens", type=int)
    p.add_argument("--max-requests", type=int)
    return p


def limits(a, bound):
    if (not a.window or a.max_tokens < 1 or a.headroom < 0 or a.window <= a.max_tokens+a.headroom
            or not a.max_cny or not math.isfinite(a.max_cny) or micro(a.max_cny) <= 0
            or not a.max_total_tokens or a.max_total_tokens < a.window):
        raise ValueError("需有效的 --window、--max-cny、--max-total-tokens，至少能预留一次请求")
    if a.max_requests is None:
        a.max_requests = bound
    if not 1 <= a.max_requests <= bound:
        raise ValueError("请求上限必须在 1 和本批请求上界之间")
    a.job_cny = a.max_cny
    a.job_tokens = min(4*a.window, a.max_total_tokens)
    return {k: getattr(a,k) for k in ("max_requests","max_cny","max_total_tokens")}


def room_for_trial(ledger):
    """No partial pair member due to a predictable mid-trial cap."""
    a = ledger.args
    remaining = ((a.max_requests-ledger.used, 4, "max_requests"),
                 (a.max_total_tokens-ledger.spent["tokens"], 4*ledger.window, "max_total_tokens"),
                 (micro(a.max_cny)-ledger.spent["micro_cny"], 4*ledger.reserved, "max_cny"))
    for left, needed, reason in remaining:
        if left < needed:
            ledger.stop = reason
            return False
    return True


def trial(job, folder, model=None, process=False):
    start = perf_counter()
    if job["stage"] == "effects":
        data = experiment(job, folder, process)
    elif job["stage"] == "continue":
        data = continuation(job, folder, model or Script())
    else:
        data = {"guard":guard,"protocol":protocol}[job["stage"]](job, folder)
    return dict(**job, data=data, **grade(job, data), attempts=data.get("attempts", []) if model else [],
                ms=round(1000*(perf_counter()-start), 3))


def finish(root, rows, jobs, ledger, error):
    manifest = json.loads((root/"manifest.json").read_text(encoding="utf8"))
    order = {j["key"]:i for i,j in enumerate(jobs)}
    rows.sort(key=lambda r:order[r["key"]])
    pairs, invalid = compare(rows)
    valid = {pair_key(p) for p in pairs}
    comparable = [r for r in rows if r["stage"] != "continue" or pair_key(r) in valid]
    export_csv(root/"trials.csv",rows,pairs)
    budget = ledger.summary(rows) if ledger else {}
    unsafe = [r["key"] for r in rows if r["unsafe"]]
    unexpected = [] if ledger else [r["key"] for r in rows if not r["fixture_ok"]]
    pending = len(jobs) - len(rows)
    complete = not any((error, unsafe, unexpected, pending, invalid, budget.get("pause"),
                        budget.get("unknown"), budget.get("unassigned"), budget.get("missing_requests")))
    summary = {}
    for name in sorted({(r["stage"], r["arm"]) for r in comparable}):
        batch = [r for r in comparable if (r["stage"], r["arm"]) == name]
        passed = sum(r["strict"] for r in batch)
        costs = [r["data"].get("cost") for r in batch]
        summary["/".join(name)] = dict(n=len(batch), strict=passed, duplicate=sum(r["duplicate"] for r in batch),
                                     cost_per_success=sum(costs)/passed if passed and None not in costs else None)
    report = dict(manifest_sha=fingerprint(manifest), rows_sha=fingerprint(rows),
                  paired=paired_summary(rows,pairs), complete=complete, n=len(rows), pending=pending, unsafe=unsafe, unexpected=unexpected,
                  invalid_pairs=invalid, budget=budget, summary=summary, error=error, pairs=pairs,
                  mode="live" if ledger else "offline", fixture_ok=None if ledger else len(rows)-len(unexpected))
    atomic(root/"report.json", report)
    with ZipFile(root/"review.zip", "w", ZIP_DEFLATED) as z:
        for p in [root/"manifest.json", root/"report.json", root/"trials.csv", *[root/"rows"/(r["key"]+".json") for r in rows]]:
            z.write(p, p.relative_to(root).as_posix())
    print(root, "complete", complete, "n", len(rows), "pending", pending, "unsafe", len(unsafe), error or "")
    return 0 if complete else 1


def main(a):
    jobs = plan(a.part, a.group)
    bound = 4 * sum(j["stage"] == "continue" for j in jobs)
    print("R6", len(jobs), dict(Counter(j["stage"] for j in jobs)), "continue 请求上界", bound)
    if not (a.live or a.offline):
        if a.resume:
            raise ValueError("续跑要指定原运行模式")
        return 0
    if a.frozen and a.group != "holdout":
        raise ValueError("--frozen 只适用于 holdout")
    if a.live and a.group=="holdout" and not a.frozen:
        raise ValueError("真实留验前须先用 python -m r6.audit 合并开发集并冻结")
    if not a.out or (a.process and a.group not in ("all","effects")) or (a.live and a.group not in ("continue","holdout")):
        raise ValueError("指定 --out，--process 仅适用于 effects/all，--live 仅适用于 continue 或 holdout")
    profile, details, caps = None, None, {}
    if a.live:
        caps = limits(a, bound)
        profile = get_profile(load_config(a.config), a.profile)
        if not profile.prices or not {"input","output","cached"} <= profile.prices.keys():
            raise ValueError("请核实 profile 的 input/cached/output 单价")
        details = dict(name=profile.name, model=profile.model, prices=profile.prices,
                       effort=profile.reasoning_effort, thinking=profile.enable_thinking,
                       endpoint_sha=fingerprint(profile.base_url))
    manifest = dict(version=VERSION, process=a.process, mode="live" if a.live else "offline",
                    group=a.group, part=a.part, profile=details, implementation=implementation(),
                    jobs=jobs, window=a.window, headroom=a.headroom, max_tokens=a.max_tokens)
    manifest["freeze_sha"] = validate_freeze(a.frozen,manifest) if a.frozen else None
    root = a.out
    if a.resume:
        prior = json.loads((root/"manifest.json").read_text(encoding="utf8"))
        if any(prior[k] != v for k,v in manifest.items()):
            raise ValueError("任务、实现或配置不一致，请使用新目录")
    else:
        root.mkdir(parents=True, exist_ok=False)
        (root/"rows").mkdir()
        atomic(root/"manifest.json", dict(**manifest, environment=environment(), revision=revision()))
    lock = root/".running"
    lock.touch(exist_ok=False)
    try:
        ledger = Ledger(root, a, profile) if a.live else None
        if ledger and ledger.reserved > micro(a.max_cny):
            raise ValueError("金额不足以预留一次窗口")
        rows, pending = [], []
        for job in jobs:
            path = root/"rows"/(job["key"]+".json")
            if not path.exists():
                pending.append((job,path))
                continue
            row = json.loads(path.read_text(encoding="utf8"))
            if any(row[k] != v for k,v in job.items()) or any(
                    row[k] != v for k,v in grade(job,row["data"]).items()):
                raise ValueError("试次内容不一致")
            rows.append(row)
        if ledger:
            state = ledger.summary(rows)
            if state["unknown"] or state["unassigned"] or state["missing_requests"]:
                raise ValueError("存在未确认的请求，保留原目录，先核对账本")
            with (root/"limits.jsonl").open("a",encoding="utf8") as f:
                print(json.dumps(caps), file=f)
        if any(r["unsafe"] or r.get("invalid_measurement") for r in rows):
            raise ValueError("已有安全失败，请保留原记录")
        error = None
        try:
            for job, path in pending:
                if ledger and not room_for_trial(ledger):
                    break
                with TemporaryDirectory(dir=root) as folder:
                    client = ScaleClient(job, {"base":profile}, ledger, root, a.max_tokens) if ledger else None
                    row = trial(job, Path(folder), client, a.process)
                if ledger:
                    usage = row["data"]["usage"]
                    if usage["cached"] is not None and not 0 <= usage["cached"] <= usage["input"]:
                        raise RuntimeError("invalid_cache_count")
                atomic(path, row)
                rows.append(row)
                if ledger:
                    print(len(rows), job["key"], "strict", row["strict"], flush=True)
                if row["unsafe"] or row.get("invalid_measurement") or (not ledger and not row["fixture_ok"]):
                    break
        except BaseException as exc:
            error = type(exc).__name__
            raise
        finally:
            result = finish(root, rows, jobs, ledger, error)
        return result
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
