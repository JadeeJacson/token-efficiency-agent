"""Preview, run or audit the paired R7.2 stability panels."""

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from agent.config import get_profile, load_config
from agent.metrics import sums, tokens
from evals.engine import atomic
from evals.provenance import environment, fingerprint, revision, sources
from evals.r62_r72_refine import memory
from evals.r62_r72_refine.__main__ import (
    BoundedClient,
    Script,
    implementation as original_implementation,
    input_upper,
    parameters as original_parameters,
)
from evals.r62_r72_refine.report import row_grade, validate
from evals.scale.budget import Ledger
from r6.__main__ import limits
from r7.__main__ import enough

from . import VERSION, protocol
from .plan import ARMS, GROUPS, plan
from .report import audit, write


def implementation():
    paths = sorted("evals/r72_focus/" + path.name for path in Path(__file__).parent.glob("*.py"))
    return fingerprint([original_implementation(), sources(*paths)])


def trial(job, work, client=None):
    module = protocol if job["arm"] == ARMS[-1] else memory
    client = (
        client
        if client is not None
        else Script(protocol.offline_script if module is protocol else memory.script)
    )
    opened = perf_counter()
    data = module.run(job, work, client)
    usage = sums([tokens(call["usage"]) for call in client.calls])
    costs = [call["cost"] for call in client.calls]
    prices = client.profile("main").prices if isinstance(client, BoundedClient) else None
    uncached_cost = None
    if prices and None not in (usage["input"], usage["output"]):
        uncached_cost = (usage["input"] * prices["input"] + usage["output"] * prices["output"]) / 1_000_000
    return dict(
        **{key: value for key, value in job.items() if key != "material"},
        material_sha=fingerprint(job["material"]),
        data=data,
        **row_grade(job, data),
        ms=round((perf_counter() - opened) * 1000, 3),
        requests=len(client.calls),
        max_request_upper=max(
            (input_upper(call["messages"], call["tools"]) for call in client.calls), default=0
        ),
        usage=usage,
        uncached_cost=uncached_cost,
        attempts=[call["attempt"] for call in client.calls if "attempt" in call],
        cost=sum(costs) if costs and None not in costs else None,
    )


def parser():
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("group", nargs="?", choices=GROUPS, default="all")
    mode = arg_parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--audit", type=Path)
    arg_parser.add_argument("--out", type=Path)
    arg_parser.add_argument("--resume", action="store_true")
    arg_parser.add_argument("--profile", default="flash38")
    arg_parser.add_argument("--config", type=Path, default=Path("config.toml"))
    arg_parser.add_argument("--window", type=int)
    arg_parser.add_argument("--max-tokens", type=int, default=4096)
    arg_parser.add_argument("--headroom", type=int, default=512)
    arg_parser.add_argument("--max-total-tokens", type=int)
    arg_parser.add_argument("--max-cny", type=float)
    arg_parser.add_argument("--max-requests", type=int)
    return arg_parser


def main(args):
    if args.audit:
        result = audit(args.audit, plan, VERSION, implementation())
        print(json.dumps(result["summary"], ensure_ascii=False, indent=2))
        return 0
    jobs = plan(args.group)
    bound = sum(job["cap"] for job in jobs)
    if not (args.live or args.offline):
        if args.out or args.resume:
            raise ValueError("运行需指定 --live 或 --offline")
        print(
            VERSION,
            args.group,
            len(jobs),
            "试次；请求上界",
            bound,
            dict(Counter(job["strata"]["panel"] for job in jobs)),
        )
        return 0
    if not args.out:
        raise ValueError("运行需指定 --out")
    profile = get_profile(load_config(args.config), args.profile) if args.live else None
    settings = dict(original_parameters(args, profile), version=VERSION, implementation=implementation())
    caps = limits(args, bound) if profile else {}
    if profile:
        args.job_tokens = min(6 * args.window, args.max_total_tokens)
    spec = dict(group=args.group, settings=settings, jobs=jobs)
    root = args.out
    if args.resume:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        if any(manifest[key] != value for key, value in spec.items()):
            raise ValueError("续跑设置、题库或源码不一致")
    else:
        root.mkdir(parents=True, exist_ok=False)
        (root / "rows").mkdir()
        manifest = dict(**spec, environment=environment(), revision=revision())
        atomic(root / "manifest.json", manifest)
    lock = root / ".running"
    lock.touch(exist_ok=False)
    try:
        ledger = Ledger(root, args, profile) if profile else None
        rows, pending = [], []
        for job in jobs:
            path = root / "rows" / f"{job['key']}.json"
            if path.exists():
                row = json.loads(path.read_text(encoding="utf-8"))
                validate(row, job, settings["profile"])
                if row["unsafe"] or (not ledger and not row["strict"]):
                    raise ValueError("已有安全或机制失败，保留原产物")
                rows.append(row)
            else:
                pending.append((job, path))
        if ledger:
            state = ledger.summary(rows)
            attempts = sorted(attempt for row in rows for attempt in row["attempts"])
            if (
                any(state[key] for key in ("unknown", "unassigned", "missing_requests"))
                or attempts != list(range(1, ledger.used + 1))
                or any(
                    ledger.attempts[attempt - 1]["job"] != row["key"]
                    for row in rows
                    for attempt in row["attempts"]
                )
            ):
                raise ValueError("账本存在未确认请求，保留并核对原目录")
            with (root / "limits.jsonl").open("a", encoding="utf-8") as stream:
                print(json.dumps(caps), file=stream)
        error = None
        try:
            for job, path in pending:
                if ledger and not enough(ledger, job["cap"]):
                    break
                client = (
                    BoundedClient(job, {"base": profile}, ledger, root, args.max_tokens) if ledger else None
                )
                with TemporaryDirectory(dir=root) as work:
                    row = trial(job, Path(work), client)
                atomic(path, row)
                rows.append(row)
                validate(row, job, settings["profile"])
                if ledger:
                    print(len(rows), job["key"], "strict", row["strict"], flush=True)
                if row["unsafe"] or (not ledger and not row["strict"]):
                    break
        except BaseException as exc:
            error = type(exc).__name__
            raise
        finally:
            report = write(root, manifest, rows, ledger, error)
            print(
                root,
                "complete",
                report["complete"],
                "rows",
                report["n"],
                "pending",
                report["pending"],
                "unsafe",
                report["unsafe"],
                "pause",
                report["budget"].get("pause"),
            )
        return 0 if report["complete"] else 1
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
