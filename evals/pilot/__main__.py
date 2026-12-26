"""python -m evals.pilot [--offline | --live --max-requests N]"""

import argparse
import json
import random
import zipfile
import sys
import time
from dataclasses import asdict
from pathlib import Path

from agent.config import load_config, get_profile
from evals.engine import atomic, run_trial
from evals.provenance import environment, fingerprint, revision, sources, ROOT
from . import VERSION
from .cases import CATALOG, EXTRA, build, dump
from .client import Quota, Client, needs_strong
from .measure import save, read, enrich
from .probes import run_probe
from .runtime import options, Pilot


def parser():
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true", help="运行机制探针与无密钥脚本回放")
    mode.add_argument("--live", action="store_true", help="真实模型，必须设置最大请求数")
    mode.add_argument("--collect", type=Path, help="回收 M01.04 Batch 服务返回的 JSONL")
    ap.add_argument("--points", nargs="+", default=[], help="如 M04 M05.02 M19，可多选")
    ap.add_argument("--case", type=int, help="只取指定序号（从 0 开始）")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--order-seed", type=int, default=42)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--config", type=Path, default=Path("config.toml"))
    ap.add_argument("--profile", default="flash38")
    ap.add_argument("--strong-profile", help="M01.02/M01.03 的强模型，例如 max38")
    ap.add_argument("--explicit-cache", action="store_true", help="允许向已确认兼容的服务传 cache_control")
    ap.add_argument("--max-tokens", type=int, default=2048)
    ap.add_argument("--max-requests", type=int)
    ap.add_argument("--time-ms", type=int, default=30000, help="M20.04 事后达标时间线，非网络超时")
    ap.add_argument("--cost-cny", type=float, help="M20.04 事后对比的每任务费用线（元），不控制 API 扣费")
    ap.add_argument("--stop-errors", type=int, default=3)
    return ap


def plan(args):
    points = set()
    for token in args.points:
        matched = {key for key in CATALOG if key == token.upper() or key.startswith(token.upper() + ".")}
        if not matched:
            raise ValueError("未知编号 " + token)
        points.update(matched)
    if not points:
        points = set(CATALOG)
    rng = random.Random(args.order_seed)
    jobs = []
    tasks = {}
    for point in sorted(points):
        item = CATALOG[point]
        for index in range(EXTRA.get(point, 2)):
            if args.case is not None and index != args.case:
                continue
            probe = item["mode"] == "probe"
            task_id = f"{point}-{index:02}-s{args.seed}"
            if not probe:
                task, tags = build(point, index, args.seed)
                tasks[task_id] = dict(task=task, tags=tags)
            for num in range(1, (1 if probe else args.repeat) + 1):
                arms = ["mechanism"] if probe else item["arms"].copy()
                rng.shuffle(arms)
                for arm_name in arms:
                    kind = "probe" if probe else "script" if args.offline else "live"
                    if kind == "live":
                        if arm_name == "batch":
                            kind = "batch_export"
                        if arm_name == "explicit" and not args.explicit_cache:
                            kind = "needs_cache"
                        if needs_strong(point, arm_name) and not args.strong_profile:
                            kind = "needs_strong"
                    cfg = {} if probe else asdict(options(point, arm_name))
                    # 直接任务没有工具。额外请求只来自有界的辅助工作。
                    bound = 0
                    if kind == "live":
                        bound = cfg["turns"]
                        if point.startswith("M01.") or point in ("M10.01", "M10.03"):
                            bound = 1
                        if point == "M01.03" and arm_name != "strong":
                            bound += 1
                        if point == "M12.03" and arm_name == "model":
                            bound += 1
                        if point.startswith("M09."):
                            bound += len(task["history_blocks"])
                        if point.startswith("M16.") and arm_name != "solo":
                            bound += len(task["files"])
                    jobs.append(
                        dict(
                            key=f"{task_id}/{num}/{arm_name}",
                            point=point,
                            case=index,
                            task_id=task_id,
                            repeat=num,
                            arm=arm_name,
                            kind=kind,
                            bound=bound,
                            options=cfg,
                        )
                    )
    if not jobs:
        raise ValueError("没有匹配实例")
    return sorted(jobs, key=lambda item: item["kind"] != "probe"), tasks


def pack(root):
    """白名单导出，不包含原始请求、思考内容、配置、文件正文、题库金标。"""
    tmp = root / "review.tmp"
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in ("manifest.json", "report.json", "trials.csv"):
            archive.write(root / name, name)
        for path in sorted((root / "rows").glob("*.json")):
            archive.write(path, "rows/" + path.name)
        if (root / "batch-results.json").exists():
            archive.writestr(
                "batch-summary.json",
                dump(
                    [
                        {key: row[key] for key in ("key", "passed", "usage")}
                        for row in read(root / "batch-results.json")
                    ]
                ),
            )
    tmp.replace(root / "review.zip")


def collect(args):
    root = args.out
    if not root or not (root / "batch-input.jsonl").is_file():
        raise ValueError("--out 应指向含原始 batch-input.jsonl 的 live 目录")
    tasks = read(root / "tasks.json")
    manifest = read(root / "manifest.json")
    if fingerprint(tasks) != manifest["suite_sha"]:
        raise ValueError("题库指纹不匹配")
    jobs = {
        fingerprint([trial_job["key"], manifest["suite_sha"], manifest["profiles"], manifest["max_tokens"]])[
            :24
        ]: trial_job
        for trial_job in manifest["jobs"]
        if trial_job["kind"] == "batch_export"
    }
    sent = {
        value["custom_id"]: value
        for value in map(json.loads, (root / "batch-input.jsonl").read_text(encoding="utf8").splitlines())
    }
    if set(jobs) != set(sent):
        raise ValueError("批次输入不完整")
    results = []
    for line in args.collect.read_text(encoding="utf-8-sig").splitlines():
        obj = json.loads(line)
        uid = obj["custom_id"]
        if uid not in jobs:
            raise ValueError("未知或重复结果")
        job = jobs.pop(uid)
        response = obj.get("response") or {}
        body = response.get("body") or {}
        model = sent[uid]["body"]["model"]
        if body and not (body.get("model") == model or str(body.get("model")).startswith(model + "-")):
            raise ValueError("Batch 返回模型不匹配")
        choice = (body.get("choices") or [{}])[0]
        answer = (choice.get("message") or {}).get("content") or ""
        ok = (
            not obj.get("error")
            and response.get("status_code", 200) == 200
            and choice.get("finish_reason") == "stop"
            and answer.strip() == tasks[job["task_id"]]["task"]["answer"]
        )
        results.append(
            dict(key=job["key"], passed=ok, usage=body.get("usage"), answer=answer, error=obj.get("error"))
        )
    if jobs:
        raise ValueError(f"缺少 {len(jobs)} 条结果")
    if (root / "batch-results.json").exists():
        raise ValueError("已有回收结果，拒绝覆盖")
    atomic(root / "batch-results.json", results)
    pack(root)
    print("Batch 独立判分", sum(result["passed"] for result in results), "/", len(results))


def batch(root, jobs, tasks, profile, maximum):
    from agent.session import Session
    from types import SimpleNamespace

    lines = []
    manifest = read(root / "manifest.json")
    for job in jobs:
        if job["kind"] != "batch_export":
            continue
        task = tasks[job["task_id"]]["task"]
        agent = Pilot(
            SimpleNamespace(point="M01.04", arm="batch"),
            Session(root / "batch-traces"),
            task,
            options("M01.04", "batch"),
        )
        body = dict(
            model=profile.model,
            messages=[agent._system_msg, dict(role="user", content=task["prompt"])],
            max_tokens=maximum,
            stream=False,
        )
        if profile.reasoning_effort:
            body["reasoning_effort"] = profile.reasoning_effort
        if profile.enable_thinking is not None:
            body["enable_thinking"] = profile.enable_thinking
        lines.append(
            dump(
                dict(
                    custom_id=fingerprint([job["key"], manifest["suite_sha"], manifest["profiles"], maximum])[
                        :24
                    ],
                    method="POST",
                    url="/v1/chat/completions",
                    body=body,
                )
            )
        )
    if lines:
        (root / "batch-input.jsonl").write_text("\n".join(lines) + "\n", encoding="utf8")


def main(args):
    if args.collect:
        return collect(args)
    if min(args.max_tokens, args.repeat, args.stop_errors, args.time_ms) < 1 or args.repeat > 100:
        raise ValueError("检查生成上限、重复数（1–100）和熔断阈值")
    if args.cost_cny is not None and not 0 < args.cost_cny < float("inf"):
        raise ValueError("费用线需为正的有限值")
    jobs, tasks = plan(args)
    bound = sum(job["bound"] for job in jobs)
    print(
        f"{len({job['point'] for job in jobs})} 个评测点，{len(tasks)} 个模型任务实例，{len(jobs)} 个计划单元"
    )
    from collections import Counter

    print(
        dict(Counter(job["kind"] for job in jobs)),
        f"实时请求保守上界 {bound}，每次最大生成 {args.max_tokens} Token",
    )
    if not args.live and not args.offline:
        print("仅预览，未访问模型。需要真实跑时显式传 --live --max-requests N。")
        return
    if args.live and bound and (not args.max_requests or args.max_requests < 1):
        raise ValueError("--live 需要正整数 --max-requests")
    root = args.out or Path("eval-runs/local") / time.strftime("pilot-%Y%m%d-%H%M%S")
    profiles = {}
    if args.live and bound:
        cfg = load_config(args.config)
        profiles["base"] = get_profile(cfg, args.profile)
        if any(job["kind"] == "live" and needs_strong(job["point"], job["arm"]) for job in jobs):
            strong = get_profile(cfg, args.strong_profile)
            if strong.model == profiles["base"].model:
                raise ValueError("强模型与基础模型实际名称相同")
            profiles["strong"] = strong
    metadata = {
        field: dict(
            name=profile.name,
            model=profile.model,
            endpoint_sha=fingerprint(profile.base_url),
            prices=profile.prices,
            effort=profile.reasoning_effort,
            thinking=profile.enable_thinking,
        )
        for field, profile in profiles.items()
    }
    files = [
        file_path.relative_to(ROOT).as_posix()
        for file_path in sorted((ROOT / "evals/pilot").glob("*"))
        if file_path.suffix in (".py", ".json")
    ]
    code = sources(
        *files,
        "evals/engine.py",
        "evals/tasks.py",
        "agent/model.py",
        "agent/loop.py",
        "agent/metrics.py",
        "agent/delivery.py",
        "agent/session.py",
        "lab/runtime.py",
        "lab/options.py",
        "agent/capabilities.py",
        "agent/config.py",
        "agent/policy.py",
        "agent/tools.py",
        "lab/policies.py",
        "evals/suites/v2_1_dev.py",
    )
    manifest = dict(
        version=VERSION,
        mode="live" if args.live else "offline",
        seed=args.seed,
        order_seed=args.order_seed,
        profiles=metadata,
        time_ms=args.time_ms,
        cost_cny=args.cost_cny,
        repeat=args.repeat,
        max_tokens=args.max_tokens,
        implementation=code,
        jobs=jobs,
        suite_sha=fingerprint(tasks),
    )
    if args.resume:
        original = read(root / "manifest.json")
        if (
            any(original.get(field) != value for field, value in manifest.items())
            or fingerprint(read(root / "tasks.json")) != manifest["suite_sha"]
        ):
            raise ValueError("实现、参数、试次或题集指纹变化，不能续跑")
    else:
        root.mkdir(parents=True, exist_ok=False)
        atomic(root / "manifest.json", dict(manifest, revision=revision(), environment=environment()))
        atomic(root / "tasks.json", tasks)
        if profiles:
            batch(root, jobs, tasks, profiles["base"], args.max_tokens)
    print(root, flush=True)
    results = root / "rows"
    results.mkdir(exist_ok=True)
    quota = Quota(root, args.max_requests or 0)
    rows = []
    seen = set()
    for job in jobs:
        path = results / (fingerprint(job["key"]) + ".json")
        if path.exists():
            row = read(path)
            if row["key"] != job["key"]:
                raise ValueError("结果标识异常")
            seen.add(job["key"])
            rows.append(row)
    errors = 0
    try:
        for job in jobs:
            key = job["key"]
            if key in seen:
                continue
            kind = job["kind"]
            if kind == "live" and any(record["status"] == "mismatch" for record in rows):
                print("离线机制存在不符，已暂停真实请求。")
                break
            if kind == "live" and quota.used + job["bound"] > quota.limit:
                print("剩余额度不足以覆盖下一任务上界，已暂停。用更大的累计上限和 --resume 继续。")
                break
            row = {field: value for field, value in job.items() if field not in ("options", "bound")}
            if kind == "probe":
                row.update(run_probe(job["point"], job["case"]))
                row["status"] = "verified" if row["passed"] else "mismatch"
            elif kind in ("script", "live"):
                task = tasks[job["task_id"]]
                model = Client(job, profiles, quota, root, args.max_tokens)
                model.time_ms = args.time_ms
                trial = run_trial(
                    model,
                    task["task"],
                    job["repeat"],
                    root,
                    cfg=options(job["point"], job["arm"]),
                    factory=Pilot,
                )
                row.update(enrich(root, job, trial, model, task["tags"]))
                if kind == "script":
                    row.update(
                        passed=None, status="script_error" if row["error"] else "replayed", primary=None
                    )
            else:
                row.update(status=kind, passed=None)
            atomic(results / (fingerprint(key) + ".json"), row)
            rows.append(row)
            print(f"{len(rows)}/{len(jobs)} {key} {row['status']} requests={quota.used}", flush=True)
            if kind == "live":
                errors = errors + 1 if row["status"] == "error" else 0
                if errors >= args.stop_errors:
                    print("连续请求错误，停止调度。请先核对 profile 与服务日志。")
                    break
            if len(rows) % 25 == 0:
                save(root, manifest, rows)
    finally:
        report = save(root, manifest, rows)
        print("已落盘", report["completed"], "/", report["planned"], root / "report.json")
        if args.live:
            pack(root)
            print("复盘包", root / "review.zip", "未调用或需独立回收", len(report["skipped"]))
            if report["request_errors"]:
                print("请求或协议错误", report["request_errors"], "次，请看 rows 与 requests.jsonl。")
    if any(record["status"] in ("mismatch", "script_error") for record in rows):
        return 1
    if report["pending"] or report["request_errors"]:
        return 2


if __name__ == "__main__":
    try:
        sys.exit(main(parser().parse_args()))
    except (OSError, ValueError, KeyError) as error:
        sys.exit(str(error))
