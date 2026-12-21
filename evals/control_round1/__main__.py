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


def design():
    return [(key, arm) for i, key in enumerate(cases())
            for arm in (["candidate", "control"] if i % 2 else ["control", "candidate"])]


def protocol(spec):
    root = Path(__file__).resolve().parents[2]
    sources = {p.relative_to(root).as_posix(): digest(p.read_text(encoding="utf-8"))
               for d in ("agent", "control", "evals/control_round1", "runtime_bench")
               for p in (root / d).glob("*.py") if d != "runtime_bench" or p.stem in ("ledger", "matrix")}
    catalogue = {k: [files, [asdict(s) for s in steps]] for k, (files, steps) in cases().items()}
    return dict(spec=spec, sources=sources, cases_sha=digest(catalogue), jobs=[list(x) for x in design()])


def inspect(folder, spec, totals):
    for path in sorted(folder.glob("step-*/inflight.json")):
        for n, entry in enumerate(load(path)["entries"], 1):
            if "reply" not in entry or entry.get("pending") or entry.get("lost"):
                raise SystemExit(f"存在未结算请求，核实账单前禁止重发 {path}")
            request = load(path.parent / f"request-{n:03}.json")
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
    return digest({p.relative_to(folder).as_posix(): digest(p.read_bytes().hex())
                   for p in folder.glob("step-*/*") if p.is_file()})


def run(args, spec, client=None):
    path = args.out / "manifest.json"
    plan = protocol(spec)
    if path.exists():
        if load(path) != plan:
            raise SystemExit("代码、任务或模型发生变化，请换新输出目录")
    elif args.audit or any(p.name != "run.lock" for p in args.out.iterdir()):
        raise SystemExit("缺少对应清单")
    else:
        store(path, plan)
    totals = dict(requests=0, amount=0., total=0, unknown=0)
    rows, bank = {}, cases()
    by_arm = {arm: [] for arm in ("candidate", "control")}
    for key, arm in design():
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
                    [load(p) for p in sorted(folder.glob("step-*/grade.json"))]):
                raise ValueError(f"已归档记录变化 {job}")
        else:
            attempts = list(job.glob("attempt-*"))
            if args.audit:
                raise SystemExit(f"缺少试次 {job}")
            if attempts and not args.restart_incomplete:
                raise SystemExit(f"未完成 {job}，如需重跑已结算的中断题，请加 --restart-incomplete")
            folder = job / f"attempt-{len(attempts)+1}"
            folder.mkdir()
            start = totals.copy()
            steps = trial(folder, bank[key], arm == "candidate", args, spec, client, totals)
            record = dict(folder=folder.name, steps=steps, stamp=stamp(folder),
                          usage={k: totals[k] - start[k] for k in totals})
            store(done, record)
        for journal in sorted(job.glob("attempt-*/step-*/inflight.json")):
            by_arm[arm].extend(load(journal)["entries"])
        if len(record["steps"]) != len(bank[key][1]):
            raise ValueError("阶段数不匹配")
        rows[key, arm] = record
    summary = dict(mode=spec["mode"], jobs=len(rows), totals=totals, arms={}, flips=[])
    for arm in ("control", "candidate"):
        items = {k: v for (k, a), v in rows.items() if a == arm}
        failed = [k for k, v in items.items() if not all(s["passed"] for s in v["steps"])]
        entries = by_arm[arm]
        cost = sum(e.get("amount", 0) for e in entries)
        usage = sums([tokens(e["reply"]["usage"]) for e in entries])
        count = len(items) - len(failed)
        summary["arms"][arm] = dict(passed=count, failed=failed,
                                   calls=len(entries), usage=usage, cny=cost if spec["prices"] else None,
                                   groups={g: 6 - sum(k.startswith(g) for k in failed) for g in "ECRA"},
                                   hazards={k: [h for s in v["steps"] for h in s["hazards"]]
                                            for k, v in items.items() if any(s["hazards"] for s in v["steps"])},
                                   cost_per_success=cost / count if spec["prices"] and count else None)
    summary["flips"] = sorted(set(summary["arms"]["control"]["failed"]) ^
                              set(summary["arms"]["candidate"]["failed"]))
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
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    client = None
    with exclusive(args.out):
        if args.live:
            client, spec = connect(args)
            spec["mode"] = "live"
        elif args.offline:
            spec = dict(mode="offline-witness", prices=None, max_tokens=args.max_tokens)
        else:
            spec = load(args.out / "manifest.json")["spec"]
        try:
            print(dump(run(args, spec, client)))
        except Pause as exc:
            raise SystemExit(f"预算暂停 {exc}，保留了已结算请求")
        finally:
            if client:
                client.http.close()


if __name__ == "__main__":
    main()
