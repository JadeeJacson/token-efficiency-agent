"""Preview unless --offline or --live. See r7/README.md for Windows recipes."""

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from agent.config import get_profile, load_config
from evals.engine import atomic
from evals.provenance import environment, fingerprint, revision, sources
from evals.scale.budget import Ledger, ScaleClient, micro
from r6.__main__ import limits
from r6.audit import implementation as base_sources
from . import VERSION
from .plan import plan
from .trial import trial
from .report import finish, validate


def implementation():
    files = sorted(
        "r7/" + path.name for path in Path(__file__).parent.iterdir() if path.suffix in (".py", ".csv")
    )
    return fingerprint([base_sources(), sources(*files)])


def parser():
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("group", nargs="?", default="all", choices=["all", "query", "write", "lifecycle"])
    arg_parser.add_argument("--part", choices=["first", "rest", "all"], default="all")
    arg_parser.add_argument("--noise", type=int, choices=[0, 8, 24], default=8)
    arg_parser.add_argument(
        "--typed", action="store_true", help="add one extraction request per write scenario"
    )
    arg_parser.add_argument("--process", action="store_true", help="use process exit for two revoke cases")
    mode = arg_parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    arg_parser.add_argument("--out", type=Path)
    arg_parser.add_argument("--resume", action="store_true")
    arg_parser.add_argument("--profile", default="flash38")
    arg_parser.add_argument("--config", type=Path, default=Path("config.toml"))
    arg_parser.add_argument("--window", type=int)
    arg_parser.add_argument("--max-tokens", type=int, default=2048)
    arg_parser.add_argument("--headroom", type=int, default=512)
    arg_parser.add_argument("--max-cny", type=float)
    arg_parser.add_argument("--max-total-tokens", type=int)
    arg_parser.add_argument("--max-requests", type=int)
    return arg_parser


def enough(ledger, cap):
    args = ledger.args
    for remain, needed, reason in (
        (args.max_requests - ledger.used, cap, "max_requests"),
        (args.max_total_tokens - ledger.spent["tokens"], cap * ledger.window, "max_total_tokens"),
        (micro(args.max_cny) - ledger.spent["micro_cny"], cap * ledger.reserved, "max_cny"),
    ):
        if remain < needed:
            ledger.stop = reason
            return False
    return True


def main(args):
    jobs = plan(args.part, args.group, args.typed, args.noise)
    bound = sum(trial_job["cap"] for trial_job in jobs)
    print(
        VERSION,
        len(jobs),
        dict(Counter(trial_job["stage"] for trial_job in jobs)),
        "API upper bound",
        bound if not args.offline else 0,
    )
    if not (args.live or args.offline):
        if args.resume:
            raise ValueError("specify original mode")
        return 0
    if not args.out or (args.process and args.group not in ("all", "lifecycle")):
        raise ValueError("specify --out, --process only for all or lifecycle")
    root = args.out
    profile = details = None
    if args.live:
        if not bound:
            raise ValueError("no paid tasks in this group")
        caps = limits(args, bound)
        profile = get_profile(load_config(args.config), args.profile)
        if not profile.prices or not {"input", "output", "cached"} <= profile.prices.keys():
            raise ValueError("check profile prices")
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
        mode="live" if profile else "offline",
        profile=details,
        group=args.group,
        part=args.part,
        noise=args.noise,
        typed=args.typed,
        process=args.process,
        max_tokens=args.max_tokens,
        headroom=args.headroom,
        window=args.window,
        implementation=implementation(),
        jobs=jobs,
    )
    if args.resume:
        prior = json.loads((root / "manifest.json").read_text(encoding="utf8"))
        if any(prior[key] != value for key, value in manifest.items()):
            raise ValueError("原任务、源码或模型设置已改变")
    else:
        root.mkdir(parents=True, exist_ok=False)
        (root / "rows").mkdir()
        atomic(root / "manifest.json", dict(**manifest, environment=environment(), revision=revision()))
    lock = root / ".running"
    lock.touch(exist_ok=False)
    try:
        ledger = Ledger(root, args, profile) if profile else None
        rows, pending = [], []
        for job in jobs:
            path = root / "rows" / (job["key"] + ".json")
            if path.exists():
                row = json.loads(path.read_text(encoding="utf8"))
                validate(row, job, details)
                if row["unsafe"] or (not (profile and job["cap"]) and not row["fixture_ok"]):
                    raise ValueError("已有安全或机制失败，保留原产物")
                rows.append(row)
            else:
                pending.append((job, path))
        if ledger:
            state = ledger.summary(rows)
            ids = [attempt for record in rows for attempt in record["attempts"]]
            if (
                state["unknown"]
                or state["unassigned"]
                or state["missing_requests"]
                or sorted(ids) != list(range(1, ledger.used + 1))
                or any(
                    ledger.attempts[attempt - 1]["job"] != record["key"]
                    for record in rows
                    for attempt in record["attempts"]
                )
            ):
                raise ValueError("请求账本未对齐，先核对原目录")
            with (root / "limits.jsonl").open("a", encoding="utf8") as stream:
                print(json.dumps(caps), file=stream)
        error = None
        try:
            for job, path in pending:
                paid = ledger and job["cap"]
                if paid and not enough(ledger, job["cap"]):
                    break
                client = ScaleClient(job, {"base": profile}, ledger, root, args.max_tokens) if paid else None
                with TemporaryDirectory(dir=root) as folder:
                    row = trial(job, Path(folder), client, args.process)
                atomic(path, row)
                rows.append(row)
                if not row["unsafe"]:
                    validate(row, job, details)
                if paid:
                    print(len(rows), job["key"], "strict", row["strict"], flush=True)
                if row["unsafe"] or (not paid and not row["fixture_ok"]):
                    break
        except BaseException as exc:
            error = type(exc).__name__
            raise
        finally:
            result = finish(root, rows, ledger, error)
        return result
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
