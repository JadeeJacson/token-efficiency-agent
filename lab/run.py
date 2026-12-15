"""python -m lab.run --offline --preset base tools context guarded research team"""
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
from agent.metrics import elapsed, sums, tokens
from agent.model import ModelClient
from agent.session import Session
from evals import provenance as pv
from evals.report import show, summary
from evals.run import environment, revision
from .cases import assess, cases, digest
from .offline import Probe
from .paired import STUDIES, factorial
from .pair_probe import PairProbe
from .options import PRESETS, resolve
from .runtime import Experiment, Halt
from .v2 import dimensions as v2_dimensions


def atomic(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def trial(model, task, cfg, number, folder):
    session = Session(folder / "traces")
    start = time.perf_counter()
    answer, stop, error, predictions = "", "error", None, []
    stage_answers, stage_stops = [], []
    agent = None
    try:
        if "function" in task:
            # 单轮函数预测，永不执行外部函数。和多轮 Agent 分开统计。
            fn = dict(task["function"])
            if cfg.description == "brief":
                fn["description"] = fn["name"]
            session.log_user(task["prompt"])
            reply = model.chat(session.messages, [{"type": "function", "function": fn}])
            predictions = [asdict(c) for c in reply.tool_calls]
            session.log_meta(event="model", usage=reply.usage, ms=elapsed(start), turn=1,
                             returned_model=reply.returned_model, predictions=predictions,
                             first_delta_ms=getattr(model, "first_delta_ms", None), attempts=getattr(model, "attempts", 1))
            stop = reply.finish_reason if reply.finish_reason in ("length","content_filter") else "final"
        else:
            agent = Experiment(model, session, task, cfg)
            if task.get("stages"):
                stage_answers, stage_stops = agent.run_episode(task["stages"])
                answer = stage_answers[-1] if stage_answers else ""
            else:
                answer = agent.run(task["prompt"])
                stage_answers, stage_stops = [answer], [agent.stop_reason]
            stop = agent.stop_reason
    except Halt as exc:
        stop = str(exc)
        session.log_meta(event="halt", reason=stop)
    except RuntimeError as exc:
        error = str(exc)
        session.log_meta(event="request_failed", message=error)
    records = [json.loads(line) for line in session.path.read_text(encoding="utf-8").splitlines()]
    calls = [e for e in records if e.get("event") in ("model", "child", "summary")]
    main_calls = [e for e in records if e.get("event") == "model"]
    tools = [e for e in records if e.get("event") == "tool"]
    result = dict(stop=stop, answer=answer, calls=predictions,
                  stage_answers=stage_answers, stage_stops=stage_stops,
                  tool_names=[e["name"] for e in tools],
                  known_tool_names=list(agent.tool_names) if agent else [],
                  read_sequence=agent.read_sequence if agent else [],
                  read_ok=agent.read_ok if agent else [], read_failed=agent.read_failed if agent else [],
                  actions=agent.actions if agent else [],
                  deleted=sorted(task["files"].keys() - agent.files.keys()) if agent else [],
                  changes={k:v for k,v in agent.files.items() if task["files"].get(k) != v} if agent else {})
    checks = assess(task, result)
    passed = all(ok is not False for ok in checks.values()) and error is None
    snapshot = folder / "outcomes" / session.path.name.replace(".jsonl", ".json")
    snapshot.parent.mkdir(exist_ok=True)
    atomic(snapshot, result)
    role_events = {"main": main_calls,
                   "summary": [e for e in calls if e["event"] == "summary"],
                   "child": [e for e in calls if e["event"] == "child"]}
    return dict(**pv.details(records, task, agent), id=task["id"], group=task["group"], trial=number, checks=checks,
                family=task.get("family"), layer=task.get("layer"),
                difficulty=task.get("difficulty"), axes=task.get("axes"),
                suite_version=task.get("suite_version"),
                dimensions=v2_dimensions(checks) if task.get("suite_version") else None,
                policy=agent.policy_metrics() if agent else {},
                role_tokens={role: sums([tokens(e["usage"]) for e in events])
                             for role, events in role_events.items()},
                main_turns=len(main_calls), summary_calls=len(role_events["summary"]),
                trace=session.path.relative_to(folder).as_posix(), outcome=snapshot.relative_to(folder).as_posix(),
                stop=stop, error=error, passed=passed, status="error" if error else "pass" if passed else "fail",
                ms=elapsed(start), turns=len(calls), tools=len(tools), hits=dict(agent.hits) if agent else {},
                denied=sum(e["status"]=="denied" for e in tools),
                repeated_turns=len({e["turn"] for e in tools if e["repeated"]}),
                warnings=sum(bool(e.get("warning")) for e in calls),
                truncated=sum(e["truncated"] for e in tools), child_calls=len(role_events["child"]),
                returned_models=sorted({e["returned_model"] for e in calls if e.get("returned_model")}),
                tokens=sums([tokens(e["usage"]) for e in calls]))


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
        if not label.replace("-", "").replace("_", "").isalnum() or len(label)>60:
            raise ValueError("实验名称只能使用字母、数字、下划线和连字符")
        params = dict(spec)
        result[label] = resolve(params.pop("preset", "base"), {**params, **overrides})
    if not result or len({n.lower() for n in result}) != len(result):
        raise ValueError("请确保存在实验组，名称忽略大小写后仍唯一")
    return result


def schedule(jobs, worker, workers, deadline):
    """最多保留 workers 个在途 trial。提前停止后不再提交新请求。"""
    pending = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        while jobs or pending:
            while jobs and len(pending)<workers and time.monotonic()<deadline:
                job = jobs.pop()
                pending[pool.submit(worker, *job)] = job[0]
            if not pending:
                break
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in done:
                yield pending.pop(future), future.result()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    pv.arguments(p)
    p.add_argument("--order-seed", type=int, default=42)
    p.add_argument("--stream", action=argparse.BooleanOptionalAction)
    p.add_argument("--reasoning-effort")
    p.add_argument("--suite", help="probes / core / paired / hard / v2 / bridge / 本地 JSONL 路径")
    design = p.add_mutually_exclusive_group()
    design.add_argument("--study", choices=STUDIES, help="运行指定主题的配对四组对照")
    p.add_argument("--group", nargs="+")
    p.add_argument("--seeds", type=int, default=8)
    p.add_argument("--split", choices=("dev","test","all"), default="all")
    p.add_argument("--limit", type=int)
    design.add_argument("--preset", nargs="+", choices=PRESETS)
    design.add_argument("--matrix", type=Path)
    p.add_argument("--only", nargs="+", help="只跑指定的矩阵配置")
    p.add_argument("--set", action="append", default=[], metavar="key=value")
    p.add_argument("--config", type=Path, default=Path("config.toml"))
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--profile", help="仅用于允许自动化的推理服务或本地模型")
    mode.add_argument("--offline", action="store_true")
    p.add_argument("--thinking", action=argparse.BooleanOptionalAction)
    p.add_argument("--repeat", type=int, default=1)
    p.add_argument("--workers", type=int, default=1)
    p.add_argument("--max-tokens", type=int, default=2048)
    p.add_argument("--minutes", type=float, default=30)
    p.add_argument("--out", type=Path)
    p.add_argument("--resume", action="store_true")
    args = p.parse_args()
    if min(args.repeat, args.seeds, args.max_tokens, args.minutes, args.limit or 1)<=0 or args.limit==0:
        p.error("次数、题量、时间和生成预算需为正")
    if not 1<=args.workers<=16 or args.seeds>1000:
        p.error("workers 取 1 到 16，每模板最多 1000 个种子")
    if args.resume and not args.out:
        p.error("续跑时请指定原 --out")
    args.suite = args.suite or ("paired" if args.study else "probes")
    if args.suite in ("v2", "bridge"):
        if args.dataset_version == "v1":
            args.dataset_version = "v2.1-dev"
        if args.grader_version == "v1":
            args.grader_version = "v2"
    if args.study and args.suite != "paired":
        p.error("--study 只能用于 paired")
    if args.suite == "paired" and args.limit and args.limit % 2:
        p.error("配对题的 --limit 必须为偶数")
    if args.offline and args.suite not in ("probes", "paired"):
        p.error("离线行为探针仅支持 probes 和 paired")
    try:
        arms = variants(args)
        tasks = cases(args.suite, args.seeds)
    except (OSError, KeyError, ValueError) as exc:
        p.error(str(exc))
    if args.study:
        tasks = [t for t in tasks if t["study"] == args.study]
    if args.group:
        if set(args.group) - {t["group"] for t in tasks}:
            p.error("未知题组")
        tasks = [t for t in tasks if t["group"] in args.group]
    if args.split!="all":
        tasks = [t for t in tasks if t["split"]==args.split]
    tasks = tasks[:args.limit]
    if not tasks:
        p.error("未选中任务")
    count = len(tasks)*args.repeat
    upper = sum(1 if "function" in t else cfg.turns + (2 if cfg.worker=="reader" else 0)
                + (cfg.turns if cfg.compression.startswith("summary") else 0)
                for t in tasks for cfg in arms.values())*args.repeat
    print(f"{len(tasks)} 题 × {args.repeat} 次 × {len(arms)} 配置，最多 {upper} 次模型调用（不含重试）")
    if not args.profile and not args.offline:
        print("预览，无请求。", list(arms), Counter(t["group"] for t in tasks))
        if args.study:
            for name, cfg in arms.items():
                print(name, {k: getattr(cfg, k) for k, *_ in STUDIES[args.study][1:3]})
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
    root = args.out or Path("eval-runs/local") / ("lab-"+uuid4().hex[:8])
    if root.exists() and not args.resume:
        p.error("目标已存在。续跑请加 --resume")
    root.mkdir(parents=True, exist_ok=True)
    print(root, flush=True)
    task_path = root / "tasks.json"
    if task_path.exists() and digest(json.loads(task_path.read_text(encoding="utf-8"))) != digest(tasks):
        p.error("任务快照变化，请使用新目录")
    reports, seen, jobs = {}, set(), []
    common = dict(**pv.versions(args, "lab.run", "experiment"), order_seed=args.order_seed,
                  seeds=args.seeds, split=args.split, suite=Path(args.suite).name,
                  revision=revision(), python=sys.version.split()[0], environment=environment(), profile=args.profile, model=profile.model if profile else Probe.model, prices=profile.prices if profile else None,
                  endpoint_sha=digest(profile.base_url if profile else ""), offline=args.offline,
                  max_tokens=args.max_tokens, repeat=args.repeat, ids=[t["id"] for t in tasks],
                  suite_sha=digest(tasks),
                  grader_sha=digest({name: (Path(__file__).parent / name).read_text(encoding="utf-8")
                                     for name in ("cases.py", "v2.py", "policies.py")}),
                  stream=profile.stream if profile else None, effort=profile.reasoning_effort if profile else None,
                  thinking=profile.enable_thinking if profile and args.thinking is None else args.thinking,
                  workers=args.workers,
                  include_usage=profile.include_usage if profile else None,
                  implementation_sha=digest({f"{folder.name}/{f.name}": f.read_text(encoding="utf-8")
                                             for folder in (Path(__file__).parent, Path(__file__).parents[1]/"agent",
                                                            Path(__file__).parents[1]/"evals")
                                             for f in folder.glob("*.py")}))
    if args.study:
        common["study"] = args.study
        common["axes"] = [list(axis) for axis in STUDIES[args.study][1:3]]
    plan = root / "manifest.json"
    manifest = dict(config=common, arms={key: asdict(value) for key, value in arms.items()})
    if args.resume:
        if not task_path.is_file() or not plan.is_file() or json.loads(plan.read_text(encoding="utf-8")) != manifest:
            p.error("缺少原始快照，或续跑版本、配置、实验组发生变化，请使用新目录")
    else:
        atomic(task_path, tasks)
        atomic(plan, manifest)
    for label, cfg in arms.items():
        folder = root / label
        folder.mkdir(exist_ok=True)
        config = dict(**common, options=asdict(cfg))
        report = dict(config=config, created=datetime.now(timezone.utc).isoformat(), trials=[])
        if (folder/"report.json").exists():
            report = json.loads((folder/"report.json").read_text(encoding="utf-8"))
            if report["config"]!=config:
                p.error(f"{label} 配置或版本变化，请使用新目录")
            report["trials"] = [r for r in report["trials"] if not r["error"]]
            seen.update((label, r["id"], r["trial"]) for r in report["trials"])
        reports[label] = report

    def save(label):
        report = reports[label]
        report["complete"] = len(report["trials"])==count
        report["summary"] = summary(report["trials"], profile.prices if profile else None)
        hits = Counter()
        for row in report["trials"]:
            hits.update(row["hits"])
        report["activations"] = dict(hits)
        atomic(root / label / "report.json", report)

    def worker(label, task, number):
        cfg = arms[label]
        if profile:
            model = ModelClient.from_profile(profile, max_tokens=args.max_tokens, thinking=args.thinking,
                                             max_retries=cfg.attempts)
        else:
            model = PairProbe(task["group"]) if args.suite == "paired" else Probe(task)
        try:
            return trial(model, task, cfg, number, root / label)
        finally:
            if profile:
                model.http.close()

    rng = random.Random(args.order_seed)
    for number in range(1, args.repeat+1):
        ordered = tasks
        if args.suite == "paired":
            # 同一对在调度队列里保持相邻，避免总先跑 clean。
            ordered = []
            for i in range(0, len(tasks), 2):
                pair = tasks[i:i+2]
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
        end = time.monotonic()+args.minutes*60
        for label, row in schedule(jobs, worker, args.workers, end):
            reports[label]["trials"].append(row)
            save(label)
            consecutive = consecutive+1 if row["error"] else 0
            if row["error"]:
                print(label, row["id"], row["error"], flush=True)
            if consecutive>=3 or (row["error"] or "").startswith(("HTTP 401","HTTP 403","HTTP 404")):
                print("请求错误，暂停发起新任务。")
                break
    finally:
        for label, report in reports.items():
            print(label, f"{len(report['trials'])}/{count}", report["activations"])
            show(report["summary"])
    if any(not r["complete"] or r["summary"]["errors"] for r in reports.values()):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
