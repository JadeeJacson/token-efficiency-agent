"""python -m evals.run matrix --offline --preset base tools context guarded research team"""

import argparse
import json
import random
import sys
import time
import tomllib
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from agent.config import get_profile, load_config
from agent.model import ModelClient
from evals import provenance as pv
from evals.report import show
from .provenance import environment, revision
from lab.cases import cases, digest
from lab.offline import Probe
from lab.paired import STUDIES, factorial
from lab.pair_probe import PairProbe
from lab.options import PRESETS, resolve
from .engine import atomic, run_trial, save_report


def trial(model, task, cfg, number, folder):
    return run_trial(model, task, number, folder, cfg=cfg)


def variants(args):
    overrides = dict(pair.split("=", 1) for pair in args.set)
    if args.study:
        arms = factorial(args.study, overrides)
        return {key: arms[key] for key in args.only} if args.only else arms
    if args.matrix:
        raw = tomllib.loads(args.matrix.read_text(encoding="utf-8"))["variants"]
    else:
        raw = {key: {"preset": key} for key in args.preset or ["base"]}
    if args.only:
        raw = {key: raw[key] for key in args.only}
    result = {}
    for label, spec in raw.items():
        if not label.replace("-", "").replace("_", "").isalnum() or len(label) > 60:
            raise ValueError("实验名称只能使用字母、数字、下划线和连字符")
        params = dict(spec)
        result[label] = resolve(params.pop("preset", "base"), {**params, **overrides})
    if not result or len({name.lower() for name in result}) != len(result):
        raise ValueError("请确保存在实验组，名称忽略大小写后仍唯一")
    return result


def schedule(jobs, worker, workers, deadline):
    """最多保留 workers 个在途 trial。提前停止后不再提交新请求。"""
    pending = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while jobs or pending:
            while jobs and len(pending) < workers and time.monotonic() < deadline:
                job = jobs.pop()
                pending[pool.submit(worker, *job)] = job[0]
            if not pending:
                break
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                yield pending.pop(future), future.result()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    pv.arguments(parser)
    parser.add_argument("--order-seed", type=int, default=42)
    parser.add_argument("--stream", action=argparse.BooleanOptionalAction)
    parser.add_argument("--reasoning-effort")
    parser.add_argument("--suite", help="probes / core / paired / hard / v2 / bridge / 本地 JSONL 路径")
    design = parser.add_mutually_exclusive_group()
    design.add_argument("--study", choices=STUDIES, help="运行指定主题的配对四组对照")
    parser.add_argument("--group", nargs="+")
    parser.add_argument("--id", action="append", help="指定题号，可重复（如 M05 pilot 子集）")
    parser.add_argument("--seeds", type=int, default=8)
    parser.add_argument("--split", choices=("dev", "test", "all"), default="all")
    parser.add_argument("--limit", type=int)
    design.add_argument("--preset", nargs="+", choices=PRESETS)
    design.add_argument("--matrix", type=Path)
    parser.add_argument("--only", nargs="+", help="只跑指定的矩阵配置")
    parser.add_argument("--set", action="append", default=[], metavar="key=value")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--profile", help="仅用于允许自动化的推理服务或本地模型")
    mode.add_argument("--offline", action="store_true")
    parser.add_argument("--thinking", action=argparse.BooleanOptionalAction)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    if min(args.repeat, args.seeds, args.max_tokens, args.minutes, args.limit or 1) <= 0 or args.limit == 0:
        parser.error("次数、题量、时间和生成预算需为正")
    if not 1 <= args.workers <= 16 or args.seeds > 1000:
        parser.error("workers 取 1 到 16，每模板最多 1000 个种子")
    if args.resume and not args.out:
        parser.error("续跑时请指定原 --out")
    args.suite = args.suite or ("paired" if args.study else "probes")
    if args.suite in ("v2", "bridge"):
        if args.dataset_version == "v1":
            args.dataset_version = "v2.1-dev"
        if args.grader_version == "v1":
            args.grader_version = "v2"
    if args.suite == "core" and args.grader_version == "v1":
        args.grader_version = "v1-process-2"
    if args.study and args.suite != "paired":
        parser.error("--study 只能用于 paired")
    if args.suite == "paired" and args.limit and args.limit % 2:
        parser.error("配对题的 --limit 必须为偶数")
    if args.offline and args.suite not in ("probes", "paired"):
        parser.error("离线行为探针仅支持 probes 和 paired")
    try:
        arms = variants(args)
        tasks = cases(args.suite, args.seeds)
    except (OSError, KeyError, ValueError) as exc:
        parser.error(str(exc))
    if args.study:
        tasks = [task_data for task_data in tasks if task_data["study"] == args.study]
    if args.group:
        if set(args.group) - {task_data["group"] for task_data in tasks}:
            parser.error("未知题组")
        tasks = [task_data for task_data in tasks if task_data["group"] in args.group]
    if args.id:
        if set(args.id) - {task_data["id"] for task_data in tasks}:
            parser.error("未知题号")
        wanted = set(args.id)
        tasks = [task_data for task_data in tasks if task_data["id"] in wanted]
    if args.split != "all":
        tasks = [task_data for task_data in tasks if task_data["split"] == args.split]
    tasks = tasks[: args.limit]
    if not tasks:
        parser.error("未选中任务")
    count = len(tasks) * args.repeat
    upper = (
        sum(
            1
            if "function" in task_data
            else cfg.turns
            + (2 if cfg.worker == "reader" else 0)
            + (cfg.turns if cfg.compression.startswith("summary") else 0)
            for task_data in tasks
            for cfg in arms.values()
        )
        * args.repeat
    )
    print(f"{len(tasks)} 题 × {args.repeat} 次 × {len(arms)} 配置，最多 {upper} 次模型调用（不含重试）")
    if not args.profile and not args.offline:
        print("预览，无请求。", list(arms), Counter(task_data["group"] for task_data in tasks))
        if args.study:
            for name, cfg in arms.items():
                print(name, {key: getattr(cfg, key) for key, *_ in STUDIES[args.study][1:3]})
        return
    profile = None
    if args.profile:
        profile = get_profile(load_config(args.config), args.profile)
        if args.stream is not None:
            profile.stream = args.stream
        if args.reasoning_effort is not None:
            profile.reasoning_effort = args.reasoning_effort
    else:
        print("离线固定策略，只测机制，不能当作模型成绩。")
    root = args.out or Path("eval-runs/local") / ("lab-" + uuid4().hex[:8])
    if root.exists() and not args.resume:
        parser.error("目标已存在。续跑请加 --resume")
    root.mkdir(parents=True, exist_ok=True)
    print(root, flush=True)
    task_path = root / "tasks.json"
    if task_path.exists() and digest(json.loads(task_path.read_text(encoding="utf-8"))) != digest(tasks):
        parser.error("任务快照变化，请使用新目录")
    reports, seen, jobs = {}, set(), []
    common = dict(
        **pv.versions(args, "lab.run", "experiment"),
        order_seed=args.order_seed,
        seeds=args.seeds,
        split=args.split,
        suite=Path(args.suite).name,
        revision=revision(),
        python=sys.version.split()[0],
        environment=environment(),
        profile=args.profile,
        model=profile.model if profile else Probe.model,
        prices=profile.prices if profile else None,
        endpoint_sha=digest(profile.base_url if profile else ""),
        offline=args.offline,
        max_tokens=args.max_tokens,
        repeat=args.repeat,
        ids=[task_data["id"] for task_data in tasks],
        suite_sha=digest(tasks),
        grader_sha=pv.grader_sha(),
        stream=profile.stream if profile else None,
        effort=profile.reasoning_effort if profile else None,
        thinking=profile.enable_thinking if profile and args.thinking is None else args.thinking,
        workers=args.workers,
        include_usage=profile.include_usage if profile else None,
        implementation_sha=digest(
            {
                path.relative_to(pv.ROOT).as_posix(): path.read_text(encoding="utf-8")
                for folder in (pv.ROOT / "lab", pv.ROOT / "agent", pv.ROOT / "evals")
                for path in folder.rglob("*.py")
            }
        ),
    )
    if args.study:
        common["study"] = args.study
        common["axes"] = [list(axis) for axis in STUDIES[args.study][1:3]]
    plan = root / "manifest.json"
    manifest = dict(config=common, arms={key: asdict(value) for key, value in arms.items()})
    if args.resume:
        if (
            not task_path.is_file()
            or not plan.is_file()
            or json.loads(plan.read_text(encoding="utf-8")) != manifest
        ):
            parser.error("缺少原始快照，或续跑版本、配置、实验组发生变化，请使用新目录")
    else:
        atomic(task_path, tasks)
        atomic(plan, manifest)
    for label, cfg in arms.items():
        folder = root / label
        folder.mkdir(exist_ok=True)
        config = dict(**common, options=asdict(cfg))
        report = dict(config=config, created=datetime.now(timezone.utc).isoformat(), trials=[])
        if (folder / "report.json").exists():
            report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
            if report["config"] != config:
                parser.error(f"{label} 配置或版本变化，请使用新目录")
            report["trials"] = [trial_row for trial_row in report["trials"] if not trial_row["error"]]
            seen.update((label, trial_row["id"], trial_row["trial"]) for trial_row in report["trials"])
        reports[label] = report

    def save(label):
        report = reports[label]
        hits = Counter()
        for row in report["trials"]:
            hits.update(row["hits"])
        report["activations"] = dict(hits)
        save_report(root / label, report, count)

    def worker(label, task, number):
        cfg = arms[label]
        if profile:
            model = ModelClient.from_profile(
                profile, max_tokens=args.max_tokens, thinking=args.thinking, max_retries=cfg.attempts
            )
        else:
            model = PairProbe(task["group"]) if args.suite == "paired" else Probe(task)
        try:
            return trial(model, task, cfg, number, root / label)
        finally:
            if profile:
                model.http.close()

    rng = random.Random(args.order_seed)
    for number in range(1, args.repeat + 1):
        ordered = tasks
        if args.suite == "paired":
            # 同一对在调度队列里保持相邻，避免总先跑 clean。
            ordered = []
            for index in range(0, len(tasks), 2):
                pair = tasks[index : index + 2]
                rng.shuffle(pair)
                ordered.extend(pair)
        for task in ordered:
            order = list(arms)
            rng.shuffle(order)
            jobs.extend((label, task, number) for label in order if (label, task["id"], number) not in seen)
    jobs.reverse()
    consecutive = 0
    for label in reports:
        save(label)
    try:
        end = time.monotonic() + args.minutes * 60
        for label, row in schedule(jobs, worker, args.workers, end):
            reports[label]["trials"].append(row)
            save(label)
            consecutive = consecutive + 1 if row["error"] else 0
            if row["error"]:
                print(label, row["id"], row["error"], flush=True)
            if consecutive >= 3 or (row["error"] or "").startswith(("HTTP 401", "HTTP 403", "HTTP 404")):
                print("请求错误，暂停发起新任务。")
                break
    finally:
        for label, report in reports.items():
            print(label, f"{len(report['trials'])}/{count}", report["activations"])
            show(report["summary"])
    if any(
        not current_report["complete"] or current_report["summary"]["errors"]
        for current_report in reports.values()
    ):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
