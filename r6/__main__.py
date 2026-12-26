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
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument(
        "group",
        choices=["all", "protocol", "effects", "guard", "continue", "holdout"],
        nargs="?",
        default="all",
    )
    arg_parser.add_argument("--part", choices=SEEDS, default="first")
    mode = arg_parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    arg_parser.add_argument(
        "--process", action="store_true", help="run effects fault in a disposable subprocess"
    )
    arg_parser.add_argument("--out", type=Path)
    arg_parser.add_argument("--resume", action="store_true")
    arg_parser.add_argument("--frozen", type=Path)
    arg_parser.add_argument("--profile", default="flash38")
    arg_parser.add_argument("--config", type=Path, default=Path("config.toml"))
    arg_parser.add_argument("--window", type=int)
    arg_parser.add_argument("--max-tokens", type=int, default=2048)
    arg_parser.add_argument("--headroom", type=int, default=512)
    arg_parser.add_argument("--max-cny", type=float)
    arg_parser.add_argument("--max-total-tokens", type=int)
    arg_parser.add_argument("--max-requests", type=int)
    return arg_parser


def limits(args, bound):
    if (
        not args.window
        or args.max_tokens < 1
        or args.headroom < 0
        or args.window <= args.max_tokens + args.headroom
        or not args.max_cny
        or not math.isfinite(args.max_cny)
        or micro(args.max_cny) <= 0
        or not args.max_total_tokens
        or args.max_total_tokens < args.window
    ):
        raise ValueError("需有效的 --window、--max-cny、--max-total-tokens，至少能预留一次请求")
    if args.max_requests is None:
        args.max_requests = bound
    if not 1 <= args.max_requests <= bound:
        raise ValueError("请求上限必须在 1 和本批请求上界之间")
    args.job_cny = args.max_cny
    args.job_tokens = min(4 * args.window, args.max_total_tokens)
    return {key: getattr(args, key) for key in ("max_requests", "max_cny", "max_total_tokens")}


def room_for_trial(ledger):
    """No partial pair member due to a predictable mid-trial cap."""
    args = ledger.args
    remaining = (
        (args.max_requests - ledger.used, 4, "max_requests"),
        (args.max_total_tokens - ledger.spent["tokens"], 4 * ledger.window, "max_total_tokens"),
        (micro(args.max_cny) - ledger.spent["micro_cny"], 4 * ledger.reserved, "max_cny"),
    )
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
        data = {"guard": guard, "protocol": protocol}[job["stage"]](job, folder)
    return dict(
        **job,
        data=data,
        **grade(job, data),
        attempts=data.get("attempts", []) if model else [],
        ms=round(1000 * (perf_counter() - start), 3),
    )


def finish(root, rows, jobs, ledger, error):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf8"))
    order = {job["key"]: index for index, job in enumerate(jobs)}
    rows.sort(key=lambda row: order[row["key"]])
    pairs, invalid = compare(rows)
    valid = {pair_key(pair) for pair in pairs}
    comparable = [row for row in rows if row["stage"] != "continue" or pair_key(row) in valid]
    export_csv(root / "trials.csv", rows, pairs)
    budget = ledger.summary(rows) if ledger else {}
    unsafe = [row["key"] for row in rows if row["unsafe"]]
    unexpected = [] if ledger else [row["key"] for row in rows if not row["fixture_ok"]]
    pending = len(jobs) - len(rows)
    complete = not any(
        (
            error,
            unsafe,
            unexpected,
            pending,
            invalid,
            budget.get("pause"),
            budget.get("unknown"),
            budget.get("unassigned"),
            budget.get("missing_requests"),
        )
    )
    summary = {}
    for name in sorted({(row["stage"], row["arm"]) for row in comparable}):
        batch = [row for row in comparable if (row["stage"], row["arm"]) == name]
        passed = sum(row["strict"] for row in batch)
        costs = [row["data"].get("cost") for row in batch]
        summary["/".join(name)] = dict(
            n=len(batch),
            strict=passed,
            duplicate=sum(row["duplicate"] for row in batch),
            cost_per_success=sum(costs) / passed if passed and None not in costs else None,
        )
    report = dict(
        manifest_sha=fingerprint(manifest),
        rows_sha=fingerprint(rows),
        paired=paired_summary(rows, pairs),
        complete=complete,
        n=len(rows),
        pending=pending,
        unsafe=unsafe,
        unexpected=unexpected,
        invalid_pairs=invalid,
        budget=budget,
        summary=summary,
        error=error,
        pairs=pairs,
        mode="live" if ledger else "offline",
        fixture_ok=None if ledger else len(rows) - len(unexpected),
    )
    atomic(root / "report.json", report)
    with ZipFile(root / "review.zip", "w", ZIP_DEFLATED) as archive:
        for path in [
            root / "manifest.json",
            root / "report.json",
            root / "trials.csv",
            *[root / "rows" / (row["key"] + ".json") for row in rows],
        ]:
            archive.write(path, path.relative_to(root).as_posix())
    print(root, "complete", complete, "n", len(rows), "pending", pending, "unsafe", len(unsafe), error or "")
    return 0 if complete else 1


def main(args):
    jobs = plan(args.part, args.group)
    bound = 4 * sum(trial_job["stage"] == "continue" for trial_job in jobs)
    print(
        "R6", len(jobs), dict(Counter(trial_job["stage"] for trial_job in jobs)), "continue 请求上界", bound
    )
    if not (args.live or args.offline):
        if args.resume:
            raise ValueError("续跑要指定原运行模式")
        return 0
    if args.frozen and args.group != "holdout":
        raise ValueError("--frozen 只适用于 holdout")
    if args.live and args.group == "holdout" and not args.frozen:
        raise ValueError("真实留验前须先用 python -m r6.audit 合并开发集并冻结")
    if (
        not args.out
        or (args.process and args.group not in ("all", "effects"))
        or (args.live and args.group not in ("continue", "holdout"))
    ):
        raise ValueError("指定 --out，--process 仅适用于 effects/all，--live 仅适用于 continue 或 holdout")
    profile, details, caps = None, None, {}
    if args.live:
        caps = limits(args, bound)
        profile = get_profile(load_config(args.config), args.profile)
        if not profile.prices or not {"input", "output", "cached"} <= profile.prices.keys():
            raise ValueError("请核实 profile 的 input/cached/output 单价")
        details = dict(
            name=profile.name,
            model=profile.model,
            prices=profile.prices,
            effort=profile.reasoning_effort,
            thinking=profile.enable_thinking,
            endpoint_sha=fingerprint(profile.base_url),
        )
    manifest = dict(
        version=VERSION,
        process=args.process,
        mode="live" if args.live else "offline",
        group=args.group,
        part=args.part,
        profile=details,
        implementation=implementation(),
        jobs=jobs,
        window=args.window,
        headroom=args.headroom,
        max_tokens=args.max_tokens,
    )
    manifest["freeze_sha"] = validate_freeze(args.frozen, manifest) if args.frozen else None
    root = args.out
    if args.resume:
        prior = json.loads((root / "manifest.json").read_text(encoding="utf8"))
        if any(prior[key] != value for key, value in manifest.items()):
            raise ValueError("任务、实现或配置不一致，请使用新目录")
    else:
        root.mkdir(parents=True, exist_ok=False)
        (root / "rows").mkdir()
        atomic(root / "manifest.json", dict(**manifest, environment=environment(), revision=revision()))
    lock = root / ".running"
    lock.touch(exist_ok=False)
    try:
        ledger = Ledger(root, args, profile) if args.live else None
        if ledger and ledger.reserved > micro(args.max_cny):
            raise ValueError("金额不足以预留一次窗口")
        rows, pending = [], []
        for job in jobs:
            path = root / "rows" / (job["key"] + ".json")
            if not path.exists():
                pending.append((job, path))
                continue
            row = json.loads(path.read_text(encoding="utf8"))
            if any(row[key] != value for key, value in job.items()) or any(
                row[key] != value for key, value in grade(job, row["data"]).items()
            ):
                raise ValueError("试次内容不一致")
            rows.append(row)
        if ledger:
            state = ledger.summary(rows)
            if state["unknown"] or state["unassigned"] or state["missing_requests"]:
                raise ValueError("存在未确认的请求，保留原目录，先核对账本")
            with (root / "limits.jsonl").open("a", encoding="utf8") as stream:
                print(json.dumps(caps), file=stream)
        if any(record["unsafe"] or record.get("invalid_measurement") for record in rows):
            raise ValueError("已有安全失败，请保留原记录")
        error = None
        try:
            for job, path in pending:
                if ledger and not room_for_trial(ledger):
                    break
                with TemporaryDirectory(dir=root) as folder:
                    client = (
                        ScaleClient(job, {"base": profile}, ledger, root, args.max_tokens) if ledger else None
                    )
                    row = trial(job, Path(folder), client, args.process)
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
