"""python -m lab.models --study team。默认仅预览，--live 才会发起实时请求。"""

import argparse
import json
import random
import sys
import time
from dataclasses import asdict
from pathlib import Path

from agent.config import Profile, get_profile, load_config
from evals import provenance as pv
from evals.provenance import environment, revision
from .cases import digest
from .decision import EFFORTS, designs, run_one
from .hard import GROUPS, make
from .model_score import report
from .run import atomic, schedule


def load(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def build(args):
    arms = designs(args.effort, args.budget)[args.study]
    if args.only:
        if set(args.only) - arms.keys():
            raise ValueError("可选配置 " + ", ".join(arms))
        arms = {field: value for field, value in arms.items() if field in args.only}
    required = {arm_config.model for arm_config in arms.values()}
    if any(arm_config.helper in ("classify", "compress", "both") for arm_config in arms.values()):
        required.add("flash")
    if args.batch and (args.study == "agent" or any(arm_config.helper for arm_config in arms.values())):
        raise ValueError("Batch 仅支持无前后依赖的直接决策组")
    profiles = {}
    for key in sorted(required):
        if args.live:
            profile = get_profile(load_config(args.config), getattr(args, key))
            profiles[key] = profile
        else:
            profiles[key] = Profile(key, "", "qwen3.8-" + key, "")
    if len({current_profile.model for current_profile in profiles.values()}) != len(profiles):
        raise ValueError("两个配置解析为同一模型")
    tasks = {}
    for seed in range(args.seeds):
        for group in dict.fromkeys(args.group):
            task = make(group, seed)
            if args.split in ("all", task["split"]):
                tasks[task["id"]] = task
    if not tasks:
        raise ValueError("所选划分为空，请增加种子数")
    jobs, seen = {}, set()
    rng = random.Random(args.order_seed)
    for number in range(1, args.repeat + 1):
        for key, task_data in tasks.items():
            order = list(arms)
            rng.shuffle(order)
            for name in order:
                uid = f"{name}-{key}-{number}"
                block = (name, digest(task_data["files"]))
                jobs[uid] = dict(
                    uid=uid,
                    arm=name,
                    id=key,
                    group=task_data["group"],
                    trial=number,
                    first_in_block=block not in seen,
                )
                seen.add(block)
    base = Path(__file__).resolve().parents[1]
    code = digest(
        {
            path.relative_to(base).as_posix(): path.read_text(encoding="utf-8")
            for pkg in ("agent", "lab", "evals")
            for path in (base / pkg).rglob("*.py")
        }
    )
    manifest = dict(
        **pv.versions(args, "lab.models", "experiment" if args.study == "agent" else "direct"),
        order_seed=args.order_seed,
        seeds=args.seeds,
        split=args.split,
        repeat=args.repeat,
        mode="batch" if args.batch else "live",
        study=args.study,
        revision=revision(),
        python=sys.version.split()[0],
        environment=environment(),
        implementation=code,
        suite=digest(tasks),
        jobs=jobs,
        workers=args.workers,
        blocks={field: digest(current_task["files"]) for field, current_task in tasks.items()},
        maximum=args.max_tokens,
        arms={field: asdict(arm_config) for field, arm_config in arms.items()},
        profiles={
            field: dict(model=current_profile.model, endpoint=digest(current_profile.base_url))
            for field, current_profile in profiles.items()
        },
    )
    return profiles, tasks, arms, manifest


def execute(args, profiles, tasks, arms, manifest):
    root = args.out
    if args.resume:
        if load(root / "manifest.json") != manifest or digest(load(root / "tasks.json")) != manifest["suite"]:
            raise ValueError("续跑配置、版本或题集改变")
    else:
        root.mkdir(parents=True, exist_ok=False)
        atomic(root / "tasks.json", tasks)
        atomic(root / "manifest.json", manifest)
        (root / "results").mkdir()
    if args.batch:
        from .model_batch import export

        return export(root, manifest, tasks)
    rows, jobs = [], []
    for uid, job in manifest["jobs"].items():
        path = root / "results" / (uid + ".json")
        if path.exists():
            old = load(path)
            if not old["error"]:
                rows.append(old)
                continue
        jobs.append((uid, job))

    def worker(uid, job):
        folder = root / "agent" / uid if args.study == "agent" else None
        result = run_one(
            tasks[job["id"]],
            arms[job["arm"]],
            profiles,
            args.max_tokens,
            agent_folder=folder,
            number=job["trial"],
        )
        row = {**job, **result}
        path = root / "results" / (uid + ".json")
        if path.exists():
            old = load(path)
            row["prior_errors"] = old.pop("prior_errors", []) + [old]
        atomic(path, row)
        return row

    jobs.reverse()
    for uid, row in schedule(jobs, worker, args.workers, time.monotonic() + args.minutes * 60):
        if row["error"]:
            print(uid, row["error"], "暂停派发，请检查后续跑")
            break
        rows.append(row)
        print(len(rows), "/", len(manifest["jobs"]), uid, row["reason"] or "pass", flush=True)
    if len(rows) != len(manifest["jobs"]):
        raise SystemExit(2)
    report(root, manifest, rows, load(args.prices) if args.prices else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    pv.arguments(parser)
    parser.add_argument("--order-seed", type=int, default=20261213)
    parser.add_argument("--study", choices=designs("low"), default="compare")
    parser.add_argument("--effort", choices=EFFORTS)
    parser.add_argument("--budget", type=int, help="思考预算上限；与 --effort 互斥，端点不接受两者同现")
    parser.add_argument("--group", choices=GROUPS, nargs="+", default=GROUPS)
    parser.add_argument("--only", nargs="+")
    parser.add_argument("--split", choices=("dev", "test", "all"), default="dev")
    parser.add_argument("--seeds", type=int, default=2)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--max-tokens", type=int, default=8192)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--minutes", type=int, default=30)
    parser.add_argument("--config", type=Path, default=Path("config.example.toml"))
    parser.add_argument("--flash", default="flash38")
    parser.add_argument("--max", default="max38")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--prices", type=Path)
    parser.add_argument("--resume", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--batch", action="store_true", help="只生成百炼输入文件，不联网")
    args = parser.parse_args()
    if args.batch and args.study == "cache":
        parser.error("Batch 无法控制服务端执行顺序，请使用串行实时缓存实验")
    if args.study == "cache" and args.workers != 1:
        parser.error("缓存实验固定串行，保证首个请求先完成")
    if args.study == "thinking" and args.effort:
        parser.error("thinking 实验已定义四档强度，使用 --only 选择配置")
    if args.budget is not None and args.budget <= 0:
        parser.error("--budget 需为正整数")
    if args.study == "budget":
        if args.effort or args.budget is not None:
            parser.error("budget 实验已定义预算梯度，使用 --only 选择配置")
    elif args.budget is not None and args.effort:
        parser.error("--budget 与 --effort 互斥，端点不接受两者同现")
    args.effort = args.effort or "low"
    if not (
        1 <= args.seeds <= 200
        and 1 <= args.repeat <= 20
        and 1 <= args.workers <= 8
        and args.minutes > 0
        and args.max_tokens > 0
    ):
        parser.error("seeds 1–200，repeat 1–20，workers 1–8，时间和输出预算为正整数")
    if (args.live or args.batch) and not args.out:
        parser.error("请指定新目录 --out")
    if args.resume and not args.live:
        parser.error("--resume 仅用于实时请求")
    try:
        profiles, tasks, arms, manifest = build(args)
        count = len(tasks) * args.repeat
        extra = count * sum(
            {"both": 2, "classify": 1, "compress": 1}.get(arm_config.helper, 0)
            for arm_config in arms.values()
        )
        print(
            len(tasks),
            "道题",
            list(arms),
            "决策调用上限",
            len(manifest["jobs"]) * (8 if args.study == "agent" else 1),
            "辅助",
            extra,
            "每次决策 max_tokens",
            args.max_tokens,
        )
        if args.live or args.batch:
            execute(args, profiles, tasks, arms, manifest)
        else:
            print("仅预览，没有发起请求。")
    except (ValueError, OSError, KeyError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
