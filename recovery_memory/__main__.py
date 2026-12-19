"""Preview, run or audit the frozen recovery-and-memory integration pilot."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from agent.config import get_profile, load_config
from agent.metrics import sums, tokens
from evals.engine import atomic
from evals.provenance import environment, fingerprint, revision, sources
from evals.r62_r72_refine.__main__ import (
    BoundedClient, Script, implementation as previous_implementation,
    input_upper, parameters as previous_parameters,
)
from evals.scale.budget import Ledger
from r6.__main__ import limits
from r7.__main__ import enough

from . import VERSION, runtime
from .grading import grade
from .plan import ARMS, CAP, plan
from .report import audit, validate, write

MATRIX_PATH = Path(__file__).with_name("matrix.json")


def implementation():
    paths = sorted(f"recovery_memory/{p.name}" for p in Path(__file__).parent.glob("*.py"))
    return fingerprint([previous_implementation(), sources(*paths, "recovery_memory/matrix.json")])


def frozen(jobs):
    declared = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    expected = dict(version=VERSION, materials=len({j["pair"] for j in jobs}), trials=len(jobs),
                    requests_max=sum(j["cap"] for j in jobs), arms=list(ARMS), jobs_sha=fingerprint(jobs))
    if declared != expected:
        raise ValueError("题目或策略矩阵与冻结清单不符")
    return declared


def trial(job, folder, client=None):
    client = client if client is not None else Script(runtime.script)
    start = perf_counter()
    data = runtime.run(job, folder, client)
    usage = sums([tokens(c["usage"]) for c in client.calls])
    costs = [c["cost"] for c in client.calls]
    prices = client.profile("main").prices if isinstance(client, BoundedClient) else None
    undiscounted = ((usage["input"]*prices["input"] + usage["output"]*prices["output"]) / 1e6
                    if prices and None not in (usage["input"], usage["output"]) else None)
    return dict(**{k: v for k, v in job.items() if k != "material"},
                material_sha=fingerprint(job["material"]), data=data, **grade(job, data),
                ms=round((perf_counter()-start)*1000, 3), requests=len(client.calls),
                max_request_upper=max((input_upper(c["messages"], c["tools"]) for c in client.calls), default=0),
                usage=usage, uncached_cost=undiscounted,
                attempts=[c["attempt"] for c in client.calls if "attempt" in c],
                cost=sum(costs) if costs and None not in costs else None)


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--offline", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--audit", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--resume", action="store_true")
    p.add_argument("--profile", default="flash38")
    p.add_argument("--config", type=Path, default=Path("config.toml"))
    p.add_argument("--window", type=int)
    p.add_argument("--max-tokens", type=int, default=4096)
    p.add_argument("--headroom", type=int, default=512)
    p.add_argument("--max-total-tokens", type=int)
    p.add_argument("--max-cny", type=float)
    p.add_argument("--max-requests", type=int)
    return p


def main(a):
    jobs = plan()
    matrix = frozen(jobs)
    if a.audit:
        report = audit(a.audit, implementation(), matrix)
        print(json.dumps({k: report[k] for k in ("n", "complete_pairs", "summary", "paired_deltas")}, indent=2))
        return 0
    if not (a.live or a.offline):
        if a.resume or a.out:
            raise ValueError("运行需指定 --live 或 --offline")
        print(json.dumps(matrix, indent=2))
        return 0
    if not a.out:
        raise ValueError("运行需指定 --out")
    profile = get_profile(load_config(a.config), a.profile) if a.live else None
    settings = dict(previous_parameters(a, profile), version=VERSION, implementation=implementation())
    caps = limits(a, matrix["requests_max"]) if profile else {}
    if profile:
        a.job_tokens = min(CAP*a.window, a.max_total_tokens)
    spec = dict(jobs=jobs, settings=settings, matrix=matrix)
    root = a.out
    if a.resume:
        manifest = json.loads((root/"manifest.json").read_text(encoding="utf-8"))
        if any(manifest[k] != value for k, value in spec.items()):
            raise ValueError("续跑源码、题目或运行设置不一致")
    else:
        root.mkdir(parents=True, exist_ok=False)
        (root/"rows").mkdir()
        manifest = dict(**spec, environment=environment(), revision=revision())
        atomic(root/"manifest.json", manifest)

    lock = root/".running"
    lock.touch(exist_ok=False)
    try:
        ledger = Ledger(root, a, profile) if profile else None
        rows, pending = [], []
        for job in jobs:
            path = root/"rows"/f"{job['key']}.json"
            if not path.exists():
                pending.append((job, path))
                continue
            row = json.loads(path.read_text(encoding="utf-8"))
            validate(row, job, settings["profile"])
            if row["unsafe"] or (not ledger and not row["strict"]):
                raise ValueError("已有安全或脚本机制失败，请保留原产物")
            rows.append(row)
        if ledger:
            status = ledger.summary(rows)
            attempts = sorted(n for row in rows for n in row["attempts"])
            if (any(status[k] for k in ("unknown", "unassigned", "missing_requests"))
                    or attempts != list(range(1, ledger.used+1))
                    or any(ledger.attempts[n-1]["job"] != r["key"] for r in rows for n in r["attempts"])):
                raise ValueError("账本存在未确认请求，请保留原目录核对")
            with (root/"limits.jsonl").open("a", encoding="utf-8") as out:
                print(json.dumps(caps), file=out)
        error = None
        try:
            for job, path in pending:
                if ledger and not enough(ledger, job["cap"]):
                    break
                client = BoundedClient(job, {"base": profile}, ledger, root, a.max_tokens) if ledger else None
                with TemporaryDirectory(dir=root) as work:
                    row = trial(job, Path(work), client)
                validate(row, job, settings["profile"])
                atomic(path, row)
                rows.append(row)
                print(len(rows), job["key"], "strict", row["strict"], flush=True)
                if row["unsafe"] or (not ledger and not row["strict"]):
                    break
        except BaseException as exc:
            error = type(exc).__name__
            raise
        finally:
            report = write(root, manifest, rows, ledger, error)
            print(root, "complete", report["complete"], "rows", report["n"],
                  "pending", report["pending"], "unsafe", report["unsafe"],
                  "pause", report["budget"].get("pause"))
        return 0 if report["complete"] else 1
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
