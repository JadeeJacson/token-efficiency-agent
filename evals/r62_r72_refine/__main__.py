"""Preview a batch by default. Live runs use the original ledger and explicit caps."""

import argparse
import json
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from agent.config import get_profile, load_config
from r7.query import encode
from agent.metrics import sums, tokens
from evals.engine import atomic
from evals.provenance import environment, fingerprint, revision, sources
from evals.scale.budget import Ledger, ScaleClient
from r6.__main__ import limits
from r7.__main__ import enough, implementation as legacy_sources

from . import VERSION, memory, recovery
from .plan import FROZEN, SEEDS, PARTS, CANDIDATES, plan
from .report import pair_signature, row_grade, validate, write


def implementation():
    paths = sorted("evals/r62_r72_refine/" + path.name for path in Path(__file__).parent.glob("*.py"))
    return fingerprint([legacy_sources(), sources(*paths, "lab/recovery_v3.py", "lab/memory_v3.py")])


def parameters(args, profile):
    details = None
    if profile:
        if not profile.prices or not {"input", "output", "cached"} <= profile.prices.keys():
            raise ValueError("检查 profile 的 input/cached/output 单价")
        details = dict(
            name=profile.name,
            model=profile.model,
            prices=profile.prices,
            effort=profile.reasoning_effort,
            thinking=profile.enable_thinking,
            endpoint_sha=fingerprint(profile.base_url),
        )
    return dict(
        version=VERSION,
        implementation=implementation(),
        mode="live" if profile else "offline",
        profile=details,
        window=args.window,
        max_tokens=args.max_tokens,
        headroom=args.headroom,
    )


def frozen_file(path, group, settings):
    if group not in FROZEN or not path:
        raise ValueError("请提供适用于本批次的冻结文件 --frozen")
    record = json.loads(path.read_text(encoding="utf8"))
    digest = record.pop("sha")
    if (
        fingerprint(record) != digest
        or record["target"] != group
        or record["settings"] != settings
        or record["candidate"] not in CANDIDATES[group.split("-")[0]]
    ):
        raise ValueError("冻结指纹、目标批次或运行设置不一致")
    jobs = plan(group, freeze=record)
    if record["jobs_sha"] != fingerprint(jobs):
        raise ValueError("留验清单与冻结版本不一致")
    return dict(record, sha=digest)


def input_upper(messages, schema):
    return len(encode([messages, schema]).encode()) + 512 + 16 * (len(messages) + len(schema))


class BoundedClient(ScaleClient):
    """Conservative byte-based input cap for large memory prompts (before send)."""

    def call(self, role, messages, schema):
        size = input_upper(messages, schema)
        if size > 120_000:
            raise RuntimeError("input_preflight_120k_bytes")
        return super().call(role, messages, schema)


class Script:
    model = "offline-script"
    stream = False

    def __init__(self, call):
        self.reply = call
        self.calls = []

    def chat(self, messages, tools):
        if input_upper(messages, tools) > 120_000:
            raise RuntimeError("input_preflight_120k_bytes")
        self.calls.append(dict(messages=messages, tools=tools, usage={}, cost=None))
        return self.reply(len(self.calls), messages, tools)


def trial(job, folder, client=None):
    module = recovery if job["point"] == "R6.2" else memory
    client = Script(module.script) if client is None else client
    started = perf_counter()
    data = module.run(job, folder, client)
    ms = round(1000 * (perf_counter() - started), 3)
    costs = [call["cost"] for call in client.calls]
    usage = sums([tokens(call["usage"]) for call in client.calls])
    prices = client.profile("main").prices if isinstance(client, ScaleClient) else None
    uncached = (
        (usage["input"] * prices["input"] + usage["output"] * prices["output"]) / 1_000_000
        if prices and None not in (usage["input"], usage["output"])
        else None
    )
    return dict(
        **{key: value for key, value in job.items() if key != "material"},
        material_sha=fingerprint(job["material"]),
        data=data,
        **row_grade(job, data),
        ms=ms,
        requests=len(client.calls),
        max_request_upper=max(
            (input_upper(call["messages"], call["tools"]) for call in client.calls), default=0
        ),
        usage=usage,
        uncached_cost=uncached,
        attempts=[call["attempt"] for call in client.calls if "attempt" in call],
        cost=sum(costs) if costs and None not in costs else None,
    )


def parser():
    arg_parser = argparse.ArgumentParser(description=__doc__)
    arg_parser.add_argument("group", choices=SEEDS)
    arg_parser.add_argument("--part", choices=PARTS, default="all")
    mode = arg_parser.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    arg_parser.add_argument("--frozen", type=Path)
    arg_parser.add_argument("--resume", action="store_true")
    arg_parser.add_argument("--out", type=Path)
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
    preview = not (args.live or args.offline)
    if preview:
        if args.resume or args.out or args.frozen:
            raise ValueError("预览只需 group/part，运行时指定模式")
        jobs = plan(args.group, args.part)
        print(
            VERSION,
            args.group,
            args.part,
            len(jobs),
            "试次",
            len({trial_job["pair"] for trial_job in jobs}),
            "配对材料",
            "API 上界",
            sum(trial_job["cap"] for trial_job in jobs),
            dict(Counter(trial_job["arm"] for trial_job in jobs)),
        )
        return 0
    if not args.out:
        raise ValueError("运行需指定 --out")
    if args.frozen and args.group not in FROZEN:
        raise ValueError("开发批次无需冻结文件")
    profile = get_profile(load_config(args.config), args.profile) if args.live else None
    settings = parameters(args, profile)
    freeze = (
        frozen_file(args.frozen, args.group, settings)
        if args.frozen or (args.live and args.group in FROZEN)
        else None
    )
    jobs = plan(args.group, args.part, freeze)
    caps = limits(args, sum(trial_job["cap"] for trial_job in jobs)) if profile else {}
    if profile:
        args.job_tokens = min(6 * args.window, args.max_total_tokens)
    spec = dict(settings=settings, group=args.group, part=args.part, freeze=freeze, jobs=jobs)
    root = args.out
    if args.resume:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        if any(manifest[key] != value for key, value in spec.items()):
            raise ValueError("续跑设置、题库、源码或冻结文件不一致")
    else:
        root.mkdir(parents=True, exist_ok=False)
        (root / "rows").mkdir()
        manifest = dict(**spec, environment=environment(), revision=revision())
        atomic(root / "manifest.json", manifest)
    lock = root / ".running"
    lock.touch(exist_ok=False)
    try:
        ledger = Ledger(root, args, profile) if profile else None
        rows, pending, signatures = [], [], {}
        for job in jobs:
            path = root / "rows" / (job["key"] + ".json")
            if path.exists():
                row = json.loads(path.read_text(encoding="utf-8"))
                validate(row, job, settings["profile"])
                if row["unsafe"] or (not ledger and not row["strict"]):
                    raise ValueError("已有安全或机制失败，保留原产物")
                signature = pair_signature(row)
                if signatures.setdefault(row["pair"], signature) != signature:
                    raise ValueError("已有配对不一致，保留原产物")
                rows.append(row)
            else:
                pending.append((job, path))
        if ledger:
            state = ledger.summary(rows)
            ids = sorted(attempt for row in rows for attempt in row["attempts"])
            if (
                any(state[key] for key in ("unknown", "unassigned", "missing_requests"))
                or ids != list(range(1, ledger.used + 1))
                or any(
                    ledger.attempts[attempt - 1]["job"] != record["key"]
                    for record in rows
                    for attempt in record["attempts"]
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
                signature = pair_signature(row)
                if signatures.setdefault(row["pair"], signature) != signature:
                    error = "pair_mismatch"
                    break
        except BaseException as exc:
            error = type(exc).__name__
            raise
        finally:
            record = write(root, manifest, rows, ledger, error)
            print(
                root,
                "complete",
                record["complete"],
                "rows",
                record["n"],
                "pending",
                record["pending"],
                "unsafe",
                record["unsafe"],
                "unexpected",
                record["unexpected"],
                "pause",
                record["budget"].get("pause"),
            )
        return 0 if record["complete"] else 1
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
