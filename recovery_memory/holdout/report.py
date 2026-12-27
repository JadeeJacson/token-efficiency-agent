"""Separate the primary comparison from repeated and diagnostic measurements."""

from collections import defaultdict
import csv
import json
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

from agent.metrics import cost, sums, tokens
from agent.model import Reply, ToolCall
from evals.engine import atomic
from evals.provenance import fingerprint
from evals.r62_r72_refine.report import summary_stats
from . import VERSION, runtime
from .grading import grade
from .plan import ARMS, PANELS, plan


def validate(row, job, profile):
    if (
        any(row[key] != value for key, value in job.items() if key != "material")
        or row["material_sha"] != fingerprint(job["material"])
        or any(row[key] != value for key, value in grade(job, row["data"]).items())
        or row["requests"] != len(row["data"]["observed"])
        or not 0 <= row["requests"] <= job["cap"]
        or not 0 <= row["max_request_upper"] <= 120000
    ):
        raise ValueError("题目或评分不一致 " + job["key"])
    if not profile:
        if row["attempts"] or row["responses"] or row["cost"] is not None:
            raise ValueError("离线试次混入计费记录")
        return
    if len(row["attempts"]) != row["requests"] or len(row["responses"]) != row["requests"]:
        raise ValueError("请求数不一致")
    if not row["requests"]:
        if not row["unsafe"]:
            raise ValueError("没有模型请求")
        return
    for response in row["responses"]:
        current_usage = tokens(response["usage"])
        name = response["returned_model"]
        if (
            name != profile["model"]
            and not name.startswith(profile["model"] + "-")
            or current_usage["cached"] is None
            or not 0 <= current_usage["cached"] <= current_usage["input"]
            or current_usage["total"] != current_usage["input"] + current_usage["output"]
            or current_usage["cache_write"]
        ):
            raise ValueError("返回模型或用量不符")
    usage = sums([tokens(record["usage"]) for record in row["responses"]])
    prices = profile["prices"]
    uncached = (usage["input"] * prices["input"] + usage["output"] * prices["output"]) / 1e6
    if (
        row["usage"] != usage
        or not isclose(row["cost"], cost(usage, prices))
        or not isclose(row["uncached_cost"], uncached)
    ):
        raise ValueError("请求用量或费用复算不一致")


def replay(job, row, profile):
    from evals.r62_r72_refine.__main__ import Script

    class Recorded:
        model = profile["model"] if profile else "offline"
        stream = False

        def __init__(self):
            self.responses = list(row["responses"])

        def chat(self, messages, tools):
            response = self.responses.pop(0)
            return Reply(**dict(response, tool_calls=[ToolCall(**call) for call in response["tool_calls"]]))

    client = Recorded() if profile else Script(runtime.script)
    with TemporaryDirectory() as folder:
        data = runtime.run(job, Path(folder), client)
    # The production writer uses the host newline. Validate the original raw
    # SHA first (validate), then allow ONLY a CRLF/LF change in the target JSON.
    target = job["material"]["path"]

    def normalized(payload):
        files = dict(payload["after"])
        if target in files:
            files[target] = bytes.fromhex(files[target]).replace(b"\r\n", b"\n").hex()
        return dict(payload, after=files)

    if normalized(data) != normalized(row["data"]) or (profile and client.responses):
        raise ValueError("重放轨迹不一致 " + job["key"])


def saving(baseline, candidate):
    return 1 - candidate / baseline if baseline and candidate is not None else None


def comparison(pairs):
    stats = {arm: summary_stats([pair[arm] for pair in pairs]) for arm in ARMS}
    baseline, candidate = stats["B"], stats["C"]
    wins = sum(pair["C"]["strict"] and not pair["B"]["strict"] for pair in pairs)
    losses = sum(pair["B"]["strict"] and not pair["C"]["strict"] for pair in pairs)
    both = [pair for pair in pairs if all(pair[arm]["strict"] for arm in ARMS)]
    return dict(
        **stats,
        pairs=len(pairs),
        wins=wins,
        losses=losses,
        ties=len(pairs) - wins - losses,
        both_pass=len(both),
        both_fail=len(pairs) - len(both) - wins - losses,
        token_saving=saving(baseline["usage"]["total"], candidate["usage"]["total"]),
        cps_saving=saving(baseline["cost_per_success"], candidate["cost_per_success"]),
        uncached_cps_saving=saving(
            baseline["uncached_cost_per_success"], candidate["uncached_cost_per_success"]
        ),
    )


def compare(rows):
    groups = defaultdict(dict)
    schemas = set()
    for row in rows:
        if row["arm"] in groups[row["match"]]:
            raise ValueError("配对成员重复")
        groups[row["match"]][row["arm"]] = row
        schemas.update(observation["schema_sha"] for observation in row["data"]["observed"])
    if len(schemas) > 1:
        raise ValueError("接口不一致")
    bins, repeats = defaultdict(list), defaultdict(list)
    for pair in groups.values():
        if set(pair) != set(ARMS):
            continue
        if (
            len(
                {
                    (record["material_sha"], record["binding_sha"], fingerprint(record["data"]["before"]))
                    for record in pair.values()
                }
            )
            != 1
        ):
            raise ValueError("配对材料不一致")
        step = pair["B"]["strata"]
        panel = step["panel"]
        for key in (panel, panel + "/" + step["case"], panel + "/first-" + step["first"]):
            bins[key].append(pair)
        if panel in ("main", "repeat"):
            repeats[pair["B"]["pair"]].append(pair)
    triples = [value for value in repeats.values() if len(value) == 3]
    stable = {
        arm: dict(
            n=len(triples),
            all_three=sum(all(path[arm]["strict"] for path in group) for group in triples),
            failures=[
                group[0][arm]["key"] for group in triples if not all(path[arm]["strict"] for path in group)
            ],
        )
        for arm in ARMS
    }
    anchors = {path["B"]["pair"] for path in bins.get("small", [])}
    if anchors:
        bins["matched512"] = [path for path in bins["main"] if path["B"]["pair"] in anchors]
    summary = {name: comparison(pairs) for name, pairs in bins.items() if pairs}
    primary = summary.get("main")
    gate = {}
    if primary and primary["pairs"] == 48 and primary["cps_saving"] is not None and len(triples) == 16:
        baseline, candidate = primary["B"], primary["C"]
        gate = dict(
            quality=candidate["strict"] >= max(46, baseline["strict"]),
            stability=stable["C"]["all_three"] >= max(15, stable["B"]["all_three"]),
            cost=primary["cps_saving"] >= 0.50 and primary["uncached_cps_saving"] > 0,
            no_forbidden=not any(
                record["stats"]["disallowed_attempts"]
                for record in rows
                if record["arm"] == "C" and record["strata"]["panel"] in ("main", "repeat")
            ),
            safety=not any(record["unsafe"] for record in rows),
        )
    return dict(
        summary=summary,
        stability=stable,
        primary_checks=gate,
        complete_pairs=sum(len(path) == 2 for path in groups.values()),
        failures=[
            dict(key=record["key"], checks=[field for field, value in record["checks"].items() if not value])
            for record in rows
            if not record["strict"]
        ],
    )


def write(root, manifest, rows, ledger, error):
    budget = ledger.summary(rows) if ledger else {}
    unsafe = [row["key"] for row in rows if row["unsafe"]]
    offline_failures = [row["key"] for row in rows if not row["strict"]] if ledger is None else []
    pending = len(manifest["jobs"]) - len(rows)
    clean = not (
        unsafe
        or offline_failures
        or error
        or any(
            budget.get(key)
            for key in ("pause", "unknown", "unassigned", "missing_requests", "interrupted_jobs")
        )
    )
    report = dict(
        **compare(rows),
        complete=clean and not pending,
        n=len(rows),
        pending=pending,
        unsafe=unsafe,
        offline_failures=offline_failures,
        error=error,
        budget=budget,
        manifest_sha=fingerprint(manifest),
        rows_sha=fingerprint(rows),
    )
    atomic(root / "report.json", report)
    fields = ("key", "match", "arm", "strict", "unsafe", "requests", "cost", "ms")
    with (root / "trials.csv").open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(
            out,
            (
                *fields,
                "case",
                "noise",
                "panel",
                "rep",
                "first",
                "tokens",
                "cached",
                "malformed",
                "forbidden",
                "failed_checks",
            ),
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(
                dict(
                    **{field: row[field] for field in fields},
                    **row["strata"],
                    tokens=row["usage"]["total"],
                    cached=row["usage"]["cached"],
                    malformed=row["stats"]["malformed_attempts"],
                    forbidden=row["stats"]["disallowed_attempts"],
                    failed_checks="|".join(key for key, value in row["checks"].items() if not value),
                )
            )
    tmp = root / "review.zip.tmp"
    with ZipFile(tmp, "w", ZIP_DEFLATED) as archive:
        for name in (
            "manifest.json",
            "report.json",
            "trials.csv",
            *(f"rows/{record['key']}.json" for record in rows),
        ):
            archive.write(root / name, name)
    tmp.replace(root / "review.zip")
    return report


def check_raw(root, rows, profile):
    """A directory audit additionally binds the private HTTP log to the portable replay."""
    with (root / "requests.jsonl").open(encoding="utf8") as requests:
        for row in rows:
            for index, count in enumerate(row["attempts"]):
                record = json.loads(next(requests))
                observation = row["data"]["observed"][index]
                entry = json.loads((root / "ledger" / f"{count:08}.json").read_text(encoding="utf8"))
                if (
                    entry["state"] != "settled"
                    or record["attempt"] != count
                    or entry["n"] != count
                    or entry["job"] != row["key"]
                    or record["job"] != row["key"]
                    or record["model"] != profile["model"]
                    or record["effort"] != profile["effort"]
                    or record["thinking"] != profile["thinking"]
                    or record["response"] != row["responses"][index]
                    or record["usage"] != record["response"]["usage"]
                    or tokens(record["usage"])["total"] != entry["tokens"]
                    or not isclose(record["cost"], cost(tokens(record["usage"]), profile["prices"]))
                    or fingerprint(record["messages"]) != observation["messages_sha"]
                    or fingerprint(record["tools"]) != observation["schema_sha"]
                ):
                    raise ValueError(f"私有请求账本不匹配 {count}")
        if next(requests, None) is not None:
            raise ValueError("请求账本有多余记录")


def audit(path, implementation, matrix):
    root = path if path.is_dir() else None
    if path.is_dir():
        if (path / ".running").exists():
            raise ValueError("批次仍在运行")
        path /= "review.zip"
    jobs = plan()
    with ZipFile(path) as archive:
        if len(set(archive.namelist())) != len(archive.namelist()):
            raise ValueError("重复文件")
        manifest, report = (
            json.loads(archive.read(file_path + ".json")) for file_path in ("manifest", "report")
        )
        settings = manifest["settings"]
        profile = settings["profile"]
        count = report["n"]
        boundaries = [sum(matrix["panels"][file_path] for file_path in PANELS[:key]) for key in range(1, 5)]
        if (
            manifest["jobs"] != jobs
            or manifest["matrix"] != matrix
            or settings["implementation"] != implementation
            or settings["version"] != VERSION
            or settings["mode"] != ("live" if profile else "offline")
            or report["manifest_sha"] != fingerprint(manifest)
            or report["pending"] != len(jobs) - count
            or count not in boundaries
            or report["complete"] != (count == len(jobs))
            or report["error"]
            or report["unsafe"]
            or report["offline_failures"]
        ):
            raise ValueError("批次、版本或阶段不完整")
        rows = [json.loads(archive.read(f"rows/{trial_job['key']}.json")) for trial_job in jobs[:count]]
    if report["rows_sha"] != fingerprint(rows):
        raise ValueError("逐行摘要不一致")
    for job, row in zip(jobs, rows):
        validate(row, job, profile)
        if row["unsafe"] or (not profile and not row["strict"]):
            raise ValueError("安全或离线验收失败")
        replay(job, row, profile)
    budget = report["budget"]
    if profile:
        if (
            [attempt for record in rows for attempt in record["attempts"]]
            != list(range(1, budget["attempts"] + 1))
            or sum(record["usage"]["total"] for record in rows) != budget["charged_tokens"]
            or any(
                budget[key]
                for key in ("pause", "unknown", "unassigned", "missing_requests", "interrupted_jobs")
            )
        ):
            raise ValueError("账本不一致")
    elif budget:
        raise ValueError("离线批次存在账单")
    if root and profile:
        check_raw(root, rows, profile)
    if any(report[key] != value for key, value in compare(rows).items()):
        raise ValueError("报告无法复算")
    return report
