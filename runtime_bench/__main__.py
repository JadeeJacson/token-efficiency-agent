"""Preview, run, continue or audit isolated engineering evaluations."""

import argparse
import json
import math
import platform
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from agent.config import get_profile, load_config
from agent.model import ModelClient
from .fixtures import build
from .ledger import Account, Pause, exclusive, load, store
from .matrix import ARMS, PHASES, describe, digest, dump, plan
from .review import audit, package, trial, verify
from .tools import probe, shell_info


def implementation():
    here = Path(__file__).resolve().parent
    files = [path for path in here.glob("*.py") if path.name != "checks.py"] + [
        here.parent / "agent" / (key + ".py") for key in ("model", "config", "metrics")
    ]
    return digest(
        {file.relative_to(here.parent).as_posix(): file.read_text(encoding="utf-8") for file in files}
    )


def parser():
    arg_parser = argparse.ArgumentParser(description=__doc__)
    mode = arg_parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--audit", type=Path)
    mode.add_argument("--probe", action="store_true")
    mode.add_argument("--case", help="Print one generated fixture and the reference result by trial key")
    arg_parser.add_argument("--phases", nargs="+", choices=PHASES, default=["smoke"])
    arg_parser.add_argument("--groups", default="RCEFPDHL", help="Subset of RCEFPDHL")
    arg_parser.add_argument("--out", type=Path)
    arg_parser.add_argument("--resume", action="store_true")
    arg_parser.add_argument("--max-new", type=int, help="Pause after this many new finished trials")
    arg_parser.add_argument("--max-requests", type=int)
    arg_parser.add_argument("--max-total-tokens", type=int)
    arg_parser.add_argument("--max-cny", type=float)
    arg_parser.add_argument("--window", type=int, default=1000000)
    arg_parser.add_argument("--max-tokens", type=int, default=4096)
    arg_parser.add_argument("--profile", default="flash38")
    arg_parser.add_argument("--config", type=Path, default=Path("config.toml"))
    arg_parser.add_argument(
        "--charge-unknown",
        action="store_true",
        help="Explicitly book unresolved request at reserve and send again",
    )
    return arg_parser


def positive(value):
    return value is not None and math.isfinite(value) and value > 0


def settings(args):
    profile = get_profile(load_config(args.config), args.profile) if args.live else None
    if args.live:
        if not all(positive(value) for value in [args.max_total_tokens, args.max_requests, args.max_cny]):
            raise ValueError("--live 需要明确正数 --max-requests --max-total-tokens --max-cny")
        if (
            not profile.prices
            or not all(positive(profile.prices[key]) for key in ("input", "output"))
            or not 0 <= profile.prices["cached"] <= profile.prices["input"]
        ):
            raise ValueError("请确认 profile 元/百万 token 价格")
    if not 0 < args.max_tokens < args.window or args.max_new is not None and args.max_new <= 0:
        raise ValueError("运行上限无效")
    terminal = None
    version = None
    if "shell" in args.phases:
        with TemporaryDirectory() as tmp:
            version = probe(tmp)
        terminal = shell_info()[0]
    return (
        profile,
        terminal,
        dict(
            live=args.live,
            implementation=implementation(),
            window=args.window,
            max_tokens=args.max_tokens,
            prices=profile.prices if profile else None,
            profile=args.profile if profile else None,
            model=profile.model if profile else None,
            endpoint_sha=digest(profile.base_url) if profile else None,
            thinking=profile.enable_thinking if profile else None,
            effort=profile.reasoning_effort if profile else None,
            stream=profile.stream if profile else None,
            usage=profile.include_usage if profile else None,
            shell=version,
            os=platform.system(),
            python=platform.python_version(),
        ),
    )


def execute(root, args, jobs, manifest, terminal, api):
    account = Account(root, args, manifest["settings"], api)
    paths = sorted((root / "rows").glob("*.json"))
    done = len(paths)
    panels = {}
    for index, job in enumerate(jobs):
        panels.setdefault((job["phase"], job["group"]), []).append(index)
    for index, path in enumerate(paths):
        if path.name != f"{index:05}.json" or index >= len(jobs):
            raise ValueError("已归档试次有缺口")
        row = load(path)
        verify(row, jobs[index], account.spec)
        for entry in row["entries"]:
            account.add(entry, bool(entry.get("lost")))
        if row["data"]["unsafe"] or not args.live and not row["data"]["strict"]:
            raise ValueError("安全或离线检查失败，保留原始结果")
    if account.journal.exists() and done:
        buf = load(account.journal)
        if buf["key"] == jobs[done - 1]["key"] and buf["entries"] == load(paths[-1])["entries"]:
            account.journal.unlink()
    if account.journal.exists() and (done == len(jobs) or load(account.journal)["key"] != jobs[done]["key"]):
        raise ValueError("存在未归属的请求")
    for (phase, group), ids in panels.items():
        name = f"{phase}-{group}.zip"
        if ids[-1] < done and not (root / name).exists():
            package(root, manifest, ids, name)
    with (root / "limits.jsonl").open("a", encoding="utf-8") as stream:
        print(
            dump(
                dict(
                    start=done,
                    requests=args.max_requests,
                    tokens=args.max_total_tokens,
                    cny=args.max_cny,
                    charge_unknown=args.charge_unknown,
                )
            ),
            file=stream,
        )
    completed = done
    reason = "interrupted"
    try:
        for index in range(done, len(jobs)):
            if args.max_new and index - done >= args.max_new:
                raise Pause("chunk")
            trial_job = jobs[index]
            account.begin(trial_job)
            start = perf_counter()
            row = trial(trial_job, account, terminal)
            row["ms"] = round(account.prior + (perf_counter() - start) * 1000, 3)
            if args.live:
                verify(row, trial_job, account.spec)
            store(root / "rows" / f"{index:05}.json", row)
            completed = index + 1
            account.journal.unlink(missing_ok=True)
            print(
                f"{completed}/{len(jobs)}",
                trial_job["key"],
                row["data"]["strict"],
                "CNY",
                round(account.totals["amount"], 5),
                flush=True,
            )
            if row["data"]["unsafe"] or not args.live and not row["data"]["strict"]:
                raise Pause("safety_or_oracle")
            ids = panels[trial_job["phase"], trial_job["group"]]
            if ids[-1] == index:
                name = trial_job["phase"] + "-" + trial_job["group"] + ".zip"
                package(root, manifest, ids, name)
                print("READY", root / name, flush=True)
        reason = "complete"
    except Pause as exc:
        reason = str(exc)
    finally:
        summary = package(root, manifest, list(range(completed)), "review.zip")
        outstanding = load(account.journal)["entries"] if account.journal.exists() else []
        status = dict(
            reason=reason,
            n=completed,
            planned=len(jobs),
            strict=summary["strict"],
            pending_confirmation=bool(outstanding and outstanding[-1].get("pending")),
            totals=account.totals,
            inflight=account.journal.exists(),
        )
        store(root / "status.json", status)
        print(dump(status), flush=True)
    return 0 if reason in ("complete", "chunk") else 2


def main(args):
    if args.audit:
        print(dump(audit(args.audit, implementation())))
        return 0
    if args.probe:
        with TemporaryDirectory() as tmp:
            print("Fixed terminal binary IO OK", probe(tmp))
        return 0
    if args.case:
        job = next((trial_job for trial_job in plan(PHASES, ARMS) if trial_job["key"] == args.case), None)
        if not job:
            raise ValueError("未知试次编号")
        print(json.dumps(vars(build(job)), ensure_ascii=False, indent=2))
        return 0
    if (
        len(set(args.phases)) != len(args.phases)
        or len(set(args.groups)) != len(args.groups)
        or not set(args.groups) <= set(ARMS)
    ):
        raise ValueError("批次或组别重复或无效")
    jobs = plan(args.phases, args.groups)
    if set(args.phases) != {trial_job["phase"] for trial_job in jobs} or not jobs:
        raise ValueError("所选批次没有对应题组")
    if not (args.live or args.offline):
        if args.out or args.resume:
            raise ValueError("运行需指定 --offline 或 --live")
        print(json.dumps(describe(jobs), indent=2))
        return 0
    if not args.out:
        raise ValueError("请指定 --out")
    profile, terminal, spec = settings(args)
    manifest = dict(matrix=describe(jobs), phases=args.phases, groups=args.groups, settings=spec)
    root = args.out
    if not args.resume:
        root.mkdir(parents=True, exist_ok=False)
        (root / "rows").mkdir()
        store(root / "manifest.json", manifest)
    with exclusive(root):
        if load(root / "manifest.json") != manifest:
            raise ValueError("代码、环境、模型、题目或运行参数与原批不一致")
        api = (
            ModelClient.from_profile(profile, max_retries=1, max_tokens=args.max_tokens) if profile else None
        )
        try:
            return execute(root, args, jobs, manifest, terminal, api)
        finally:
            if api:
                api.http.close()


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
