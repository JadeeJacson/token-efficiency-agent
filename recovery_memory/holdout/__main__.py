"""Preview, run or audit the paired recovery and memory holdout."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from agent.config import get_profile, load_config
from agent.metrics import sums, tokens
from evals.engine import atomic
from evals.provenance import environment, fingerprint, revision, sources
from evals.r62_r72_refine.__main__ import (
    BoundedClient,
    Script,
    input_upper,
    parameters as previous_parameters,
)
from evals.scale.budget import Ledger
from r6.__main__ import limits
from r7.__main__ import enough

from . import VERSION, runtime
from recovery_memory.__main__ import parser as pilot_parser
from recovery_memory.setting_retest.__main__ import implementation as previous_implementation
from .grading import grade
from recovery_memory.plan import CAP
from .report import validate
from .runtime import script
from .plan import PANELS, matrix as describe, plan
from .report import audit, write

MATRIX_PATH = Path(__file__).with_name("matrix.json")


def implementation():
    paths = sorted(f"recovery_memory/holdout/{path.name}" for path in Path(__file__).parent.glob("*.py"))
    return fingerprint(
        [
            previous_implementation(),
            sources(*paths, "recovery_memory/holdout/catalog.tsv", "recovery_memory/holdout/matrix.json"),
        ]
    )


def frozen(jobs):
    declared = json.loads(MATRIX_PATH.read_text(encoding="utf-8"))
    expected = describe(jobs)
    if declared != expected:
        raise ValueError("题目或策略矩阵与冻结清单不符")
    return declared


def trial(job, folder, client=None):
    client = client if client is not None else Script(script)
    start = perf_counter()
    data = runtime.run(job, folder, client)
    usage = sums([tokens(call["usage"]) for call in client.calls])
    costs = [call["cost"] for call in client.calls]
    prices = client.profile("main").prices if isinstance(client, BoundedClient) else None
    undiscounted = (
        (usage["input"] * prices["input"] + usage["output"] * prices["output"]) / 1e6
        if prices and None not in (usage["input"], usage["output"])
        else None
    )
    return dict(
        **{key: value for key, value in job.items() if key != "material"},
        material_sha=fingerprint(job["material"]),
        data=data,
        **grade(job, data),
        ms=round((perf_counter() - start) * 1000, 3),
        requests=len(client.calls),
        max_request_upper=max(
            (input_upper(call["messages"], call["tools"]) for call in client.calls), default=0
        ),
        usage=usage,
        uncached_cost=undiscounted,
        responses=[call["response"] for call in client.calls if "attempt" in call],
        attempts=[call["attempt"] for call in client.calls if "attempt" in call],
        cost=sum(costs) if costs and None not in costs else None,
    )


def parser():
    arg_parser = pilot_parser()
    arg_parser.description = __doc__
    arg_parser.add_argument("--through", choices=PANELS, default="linked", help="执行至指定阶段（含）")
    return arg_parser


def main(args):
    jobs = plan()
    matrix = frozen(jobs)
    if args.audit:
        report = audit(args.audit, implementation(), matrix)
        print(
            json.dumps(
                {
                    key: report[key]
                    for key in ("n", "complete", "complete_pairs", "primary_checks", "stability")
                },
                indent=2,
            )
        )
        return 0
    if not (args.live or args.offline):
        if args.resume or args.out:
            raise ValueError("运行需指定 --live 或 --offline")
        print(json.dumps(matrix, indent=2))
        return 0
    if not args.out:
        raise ValueError("运行需指定 --out")
    end = sum(matrix["panels"][panel] for panel in PANELS[: PANELS.index(args.through) + 1])
    profile = get_profile(load_config(args.config), args.profile) if args.live else None
    settings = dict(previous_parameters(args, profile), version=VERSION, implementation=implementation())
    caps = limits(args, matrix["requests_max"]) if profile else {}
    if profile:
        args.job_tokens = min(CAP * args.window, args.max_total_tokens)
    spec = dict(jobs=jobs, settings=settings, matrix=matrix)
    root = args.out
    if args.resume:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        if any(manifest[key] != value for key, value in spec.items()):
            raise ValueError("续跑源码、题目或运行设置不一致")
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
            if not path.exists():
                pending.append((job, path))
                continue
            row = json.loads(path.read_text(encoding="utf-8"))
            if pending:
                raise ValueError("试次文件不连续")
            validate(row, job, settings["profile"])
            if row["unsafe"] or (not ledger and not row["strict"]):
                raise ValueError("已有安全或脚本机制失败，请保留原产物")
            rows.append(row)
        if len(rows) > end:
            raise ValueError("已有结果超过目标阶段")
        if ledger:
            status = ledger.summary(rows)
            attempts = sorted(attempt for row in rows for attempt in row["attempts"])
            if (
                any(status[key] for key in ("unknown", "unassigned", "missing_requests"))
                or attempts != list(range(1, ledger.used + 1))
                or any(
                    ledger.attempts[attempt - 1]["job"] != record["key"]
                    for record in rows
                    for attempt in record["attempts"]
                )
            ):
                raise ValueError("账本存在未确认请求，请保留原目录核对")
            with (root / "limits.jsonl").open("a", encoding="utf-8") as out:
                print(json.dumps(caps), file=out)
        error = None
        try:
            for job, path in pending[: end - len(rows)]:
                if ledger and not enough(ledger, job["cap"]):
                    break
                client = (
                    BoundedClient(job, {"base": profile}, ledger, root, args.max_tokens) if ledger else None
                )
                with TemporaryDirectory(dir=root) as work:
                    row = trial(job, Path(work), client)
                validate(row, job, settings["profile"])
                atomic(path, row)
                rows.append(row)
                print(len(rows), job["key"], "strict", row["strict"], flush=True)
                if row["unsafe"] or (not ledger and not row["strict"]):
                    break
            if len(rows) == end and end < len(jobs):
                print("已抵达阶段", args.through, "使用 --resume 继续")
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
        return (
            0
            if len(rows) == end
            and not any(
                (report["unsafe"], report["offline_failures"], report["error"], report["budget"].get("pause"))
            )
            else 1
        )
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    raise SystemExit(main(parser().parse_args()))
