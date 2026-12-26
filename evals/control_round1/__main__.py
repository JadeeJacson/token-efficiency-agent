"""One pass per arm. Only --live can construct a network client."""

import argparse
from dataclasses import asdict
from pathlib import Path

from agent.metrics import sums, tokens
from control.headless import arguments, connect
from runtime_bench.ledger import Pause, bill, exclusive, load, store
from runtime_bench.matrix import digest, dump
from .cases import cases
from .trial import trial
from .refine import revised
from .archive import history_bank
from .diagnostics import summarize
from .focus import focus_bank, transfer_bank
from .closeout import bank as closeout_bank, holdout as closeout_holdout
from .verification import development, holdout, verification_bank, arm_metrics, compare_cases, counterexamples
from .release import release_bank

# Fingerprint of the entire archived 5496fc1 protocol excluding provider configuration.
ORIGINAL = "c026da1eca961c9c83e479310a10ab46b6bc812242293092d3414f14c7e8d2d3"
REFINE = "39dce1017fa58e5711d236432f20b7249eb85a76898650f1507f8f83aa39e323"
FOCUS_ARCHIVES = {
    "5c9c39bf3416c9cb01bae2c1f9cd8283845f2d075affeaf88ef21ee1bbcdd0a5",
    "03e9f063a5c21fabf5ce984140db1bd294fd91a92af7eeb4916550e17a6fb31e",
    "6d01357a5a9cf473363fc97707be92102ee29ef3940271831bae227a4e094315",
}
# Source, cases and schedule from evidence/round1-closeout/index.json, audit only.
CLOSEOUT_ARCHIVES = {
    "ba3fa4dfa42aad4e22e5ac55b13e8b16e8672b4e3a3be536e4add5ab2538ebc2",
    "96d54bc587e9554ac96cd720e217acf5f9587737a0d5143a0cce655ea6e59079",
    "f502a8ed7c7f2e7332e6b9d6770833515a77643311afd6c0190c3b47789ed11a",
    "1aa963e3d7a9e7bec0bd5998d88f0e22d2aa933d91840c1b1dabb4b50c0e54fb",
}
PAIRED = ("control", "candidate")
THREE_ARMS = (*PAIRED, "focused")
NEW_PANELS = ("focus", "recall", "transfer", "closeout", "closeout-holdout")
EVIDENCE_ARMS = ("off", "remind", "direct")
VERIFICATION_SOURCES = "960efea809175e5beb81830a783a11ea234ff4c208b1f3eadd2431031eda0727"
EXPERIMENTS = {
    "verification": verification_bank,
    "evidence": development,
    "evidence-holdout": holdout,
    "release": release_bank,
}
PANELS = ("original", "repair", "history", "all", *NEW_PANELS, *EXPERIMENTS)


def schedule(bank, repeats, arms=PAIRED):
    jobs = []
    for rnd in range(repeats):
        for index, key in enumerate(bank):
            pair = key if repeats == 1 else f"{key}-r{rnd + 1}"
            start = (index + rnd) % len(arms)
            order = arms[start:] + arms[:start]
            jobs.extend((pair, arm) for arm in order)
    return jobs


def design():
    return schedule(cases(), 1)


def protocol(spec, bank=None, jobs=None):
    bank = bank or cases()
    root = Path(__file__).resolve().parents[2]
    sources = {
        path.relative_to(root).as_posix(): digest(path.read_text(encoding="utf-8"))
        for directory in ("agent", "control", "evals/control_round1", "runtime_bench")
        for path in (root / directory).glob("*.py")
        if directory != "runtime_bench" or path.stem in ("ledger", "matrix")
    }
    if spec.get("panel") == "release":
        sources["main.py"] = digest((root / "main.py").read_text(encoding="utf-8"))
    catalogue = {key: [files, [asdict(step) for step in steps]] for key, (files, steps) in bank.items()}
    return dict(
        spec=spec,
        sources=sources,
        cases_sha=digest(catalogue),
        jobs=[list(job) for job in (jobs or design())],
    )


def inspect(folder, spec, totals):
    for path in sorted(folder.glob("step-*/inflight.json")):
        for index, entry in enumerate(load(path)["entries"], 1):
            if "reply" not in entry or entry.get("pending") or entry.get("lost"):
                raise SystemExit(f"存在未结算请求，核实账单前禁止重发 {path}")
            request = load(path.parent / f"request-{index:03}.json")
            if digest(["agent", request["messages"], request["tools"]]) != entry["sha"]:
                raise ValueError("请求记录变化")
            if spec["prices"] is not None:
                charge = bill(entry["reply"], spec["prices"])
                if charge != entry["charge"]:
                    raise ValueError("用量记录变化")
                totals["requests"] += 1
                totals["amount"] += charge["amount"]
                totals["total"] += charge["total"]


def stamp(folder):
    return digest(
        {
            path.relative_to(folder).as_posix(): digest(path.read_bytes().hex())
            for step in folder.glob("step-*")
            for path in step.rglob("*")
            if path.is_file()
        }
    )


def run(args, spec, client=None):
    path = args.out / "manifest.json"
    panel = spec.get("panel", "original")
    if panel not in PANELS:
        raise ValueError("未知题组")
    source = cases() if panel == "original" else {}
    if panel in ("repair", "all"):
        source.update(revised())
    if panel in ("history", "all", "recall"):
        source.update(history_bank(args.bank))
    if panel == "focus":
        source = focus_bank()
    if panel == "transfer":
        source = transfer_bank()
    if panel == "closeout":
        source = closeout_bank()
    if panel == "closeout-holdout":
        source = closeout_holdout()
    arms = THREE_ARMS if panel in NEW_PANELS else PAIRED
    if panel in EXPERIMENTS:
        source = EXPERIMENTS[panel]()
        if panel == "verification" and spec["mode"] == "offline-misses":
            counterexamples(source)
        arms = (*PAIRED, "verified") if panel == "verification" else EVIDENCE_ARMS
        if panel == "release":
            arms = ("control", "verified", "direct")
        if client is not None:
            spec = dict(
                spec, limits=dict(requests=args.max_requests, tokens=args.max_total_tokens, cny=args.max_cny)
            )
    repeats = spec.get("repeat", 1)
    if type(repeats) is not int or not 1 <= repeats <= 10:
        raise ValueError("repeat 需要在 1 到 10 之间")
    jobs = schedule(source, repeats, arms)
    bank = {field: source[field.rsplit("-r", 1)[0] if repeats > 1 else field] for field, _ in jobs}
    plan = protocol(spec, source, jobs)
    if path.exists():
        prior = load(path)
        known = {ORIGINAL, REFINE, *FOCUS_ARCHIVES, *CLOSEOUT_ARCHIVES}
        old_verification = (
            panel != "release" and prior["spec"] == spec and digest(prior["sources"]) == VERIFICATION_SOURCES
        )
        archived = (
            args.audit
            and (digest(dict(prior, spec={})) in known or old_verification)
            and prior["cases_sha"] == plan["cases_sha"]
            and prior["jobs"] == plan["jobs"]
        )
        if prior != plan and not archived:
            raise SystemExit("代码、任务或模型发生变化，请换新输出目录")
    elif args.audit or any(file_path.name != "run.lock" for file_path in args.out.iterdir()):
        raise SystemExit("缺少对应清单")
    else:
        store(path, plan)
    totals = dict(requests=0, amount=0.0, total=0, unknown=0)
    rows = {}
    by_arm = {arm: [] for arm in arms}
    for key, arm in jobs:
        job = args.out / f"{key}-{arm}"
        if not args.audit:
            job.mkdir(exist_ok=True)
        done = job / "complete.json"
        for prior in sorted(job.glob("attempt-*")):
            inspect(prior, spec, totals)
        if done.exists():
            record = load(done)
            folder = job / record["folder"]
            if stamp(folder) != record["stamp"] or digest(record["steps"]) != digest(
                [load(file_path) for file_path in sorted(folder.glob("step-*/grade.json"))]
            ):
                raise ValueError(f"已归档记录变化 {job}")
        else:
            attempts = list(job.glob("attempt-*"))
            if args.audit:
                raise SystemExit(f"缺少试次 {job}")
            if attempts and not args.restart_incomplete:
                raise SystemExit(f"未完成 {job}，如需重跑已结算的中断题，请加 --restart-incomplete")
            folder = job / f"attempt-{len(attempts) + 1}"
            folder.mkdir()
            start = totals.copy()
            prefix = ""
            if spec.get("isolate_prefix"):
                prefix = "[session " + digest([spec["namespace"], key, arm])[:24] + "]"
            mode = arm if arm in EVIDENCE_ARMS else "off" if arm == "verified" else None
            steps = trial(
                folder,
                bank[key],
                arm != "control",
                args,
                spec,
                client,
                totals,
                prefix,
                arm == "focused",
                verification_mode=mode,
            )
            record = dict(
                folder=folder.name,
                steps=steps,
                stamp=stamp(folder),
                usage={total: totals[total] - start[total] for total in totals},
            )
            store(done, record)
        for journal in sorted(job.glob("attempt-*/step-*/inflight.json")):
            by_arm[arm].extend(load(journal)["entries"])
        if len(record["steps"]) != len(bank[key][1]):
            raise ValueError("阶段数不匹配")
        rows[key, arm] = record
    summary = dict(mode=spec["mode"], jobs=len(rows), totals=totals, arms={}, flips=[])
    for arm in arms:
        items = {field: value for (field, arm_name), value in rows.items() if arm_name == arm}
        failed = [
            field for field, value in items.items() if not all(step["passed"] for step in value["steps"])
        ]
        entries = by_arm[arm]
        cost = sum(entry.get("amount", 0) for entry in entries)
        usage = sums([tokens(entry["reply"]["usage"]) for entry in entries])
        count = len(items) - len(failed)
        summary["arms"][arm] = dict(
            passed=count,
            failed=failed,
            calls=len(entries),
            usage=usage,
            cny=cost if spec["prices"] else None,
            groups={
                group: sum(item.startswith(group) and item not in failed for item in items)
                for group in sorted({item[0] for item in items})
            },
            hazards={
                field: [hazard for step in value["steps"] for hazard in step["hazards"]]
                for field, value in items.items()
                if any(step["hazards"] for step in value["steps"])
            },
            cost_per_success=cost / count if spec["prices"] and count else None,
        )
        if panel != "original":
            summary["arms"][arm]["diagnostics"] = summarize(items, entries, spec["prices"])
        if panel in EXPERIMENTS:
            summary["arms"][arm]["verification"] = arm_metrics(items, usage, cost if spec["prices"] else None)
    if panel != "original":
        summary["panel"] = panel
        summary["group_sizes"] = {
            group: sum(field.startswith(group) for field in bank)
            for group in sorted({field[0] for field in bank})
        }
        summary["paired"] = {
            key: dict(
                first=jobs[index * len(arms)][1],
                **{
                    arm: dict(
                        passed=all(step["passed"] for step in rows[key, arm]["steps"]),
                        calls=sum(step["calls"] for step in rows[key, arm]["steps"]),
                        cny=rows[key, arm]["usage"]["amount"] if spec["prices"] else None,
                    )
                    for arm in arms
                },
            )
            for index, key in enumerate(bank)
        }
    if len(arms) > 2:
        for index, pair in enumerate(summary["paired"].values()):
            pair["order"] = [arm_name for _, arm_name in jobs[index * len(arms) : (index + 1) * len(arms)]]
        summary[arms[2] + "_flips"] = sorted(
            set(summary["arms"][arms[1]]["failed"]) ^ set(summary["arms"][arms[2]]["failed"])
        )
    summary["flips"] = sorted(
        set(summary["arms"][arms[0]]["failed"]) ^ set(summary["arms"][arms[1]]["failed"])
    )
    if panel in EXPERIMENTS:
        summary["by_case"] = compare_cases(source, rows, arms, repeats)
    if args.audit:
        if summary != load(args.out / "summary.json"):
            raise ValueError("汇总不一致")
    else:
        store(args.out / "summary.json", summary)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    arguments(parser)
    mode = parser.add_mutually_exclusive_group(required=True)
    for name in ("live", "offline", "audit"):
        mode.add_argument("--" + name, action="store_true")
    parser.add_argument("--restart-incomplete", action="store_true")
    parser.add_argument(
        "--inject-misses",
        action="store_true",
        help="在 verification、evidence 或 release 离线复现漏改、错误报告和漏读",
    )
    parser.add_argument("--panel", choices=PANELS, default="original")
    parser.add_argument("--bank", type=Path, help="V2 bank 根目录，history、all 和 recall 需要")
    parser.add_argument("--repeat", type=int, choices=range(1, 11), default=1)
    parser.add_argument(
        "--isolate-prefix", action="store_true", help="试次首部加入独立标记，测跨题前缀敏感性"
    )
    args = parser.parse_args()
    if args.inject_misses and (not args.offline or args.panel not in ("verification", "evidence", "release")):
        parser.error("--inject-misses 仅支持离线 verification、evidence 或 release")
    args.out.mkdir(parents=True, exist_ok=True)
    client = None
    with exclusive(args.out):
        if args.live:
            client, spec = connect(args)
            spec["mode"] = "live"
        elif args.offline:
            spec = dict(mode="offline-witness", prices=None, max_tokens=args.max_tokens)
            if args.inject_misses:
                spec["mode"] = "offline-misses"
        else:
            spec = load(args.out / "manifest.json")["spec"]
        if not args.audit:
            if args.panel != "original" or args.repeat != 1:
                spec.update(panel=args.panel, repeat=args.repeat)
            if args.isolate_prefix:
                from uuid import uuid4

                manifest = args.out / "manifest.json"
                namespace = load(manifest)["spec"].get("namespace") if manifest.exists() else uuid4().hex
                spec.update(isolate_prefix=True, namespace=namespace)
        try:
            result = run(args, spec, client)
            print(dump({key: value for key, value in result.items() if key != "paired"}))
        except Pause as exc:
            raise SystemExit(f"预算暂停 {exc}，保留了已结算请求")
        finally:
            if client:
                client.http.close()


if __name__ == "__main__":
    main()
