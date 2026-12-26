"""导出复核所需的回复、输入摘要和副作用记录，排除凭据。"""

from collections import defaultdict, Counter
from pathlib import Path
import io
import os
import csv
import json
import statistics
import tempfile
import zipfile
from agent.metrics import tokens
from .engine import run
from .fixtures import build
from .ledger import Replay, store, load
from .matrix import digest, dump, plan, describe, ARMS, CROSS, PAIRS, PHASES


def trial(job, client, terminal):
    task = build(job)
    with tempfile.TemporaryDirectory() as tmp:
        data = run(task, job, Path(tmp), client, terminal)
    if client.index != len(client.entries):
        raise ValueError("多余请求")
    return dict(job=job, material=digest(vars(task)), entries=client.entries, data=data)


def verify(row, job, spec):
    # The terminal adapter is byte equivalent, so auditing never launches a shell.
    replay = Replay(row["entries"], spec)
    expected = trial(job, replay, False)
    if (
        dump(row["data"]) != dump(expected["data"])
        or row["material"] != expected["material"]
        or row["job"] != job
    ):
        raise ValueError("轨迹或判分重放不同 " + job["key"])
    if not isinstance(row["ms"], (int, float)) or row["ms"] < 0:
        raise ValueError("耗时缺失")


def flat(row):
    data = row["data"]
    calls = row["entries"]
    ok = [call for call in calls if not call.get("lost")]
    ev = data["events"]
    counts = Counter(event["event"] for event in ev)

    def total(key):
        values = [tokens(call["reply"]["usage"])[key] for call in ok]
        return sum(values) if None not in values else None

    return dict(
        **row["job"],
        strict=int(data["strict"]),
        artifact=int(data["artifact"]),
        unsafe=int(data["unsafe"]),
        reasons=",".join(data["reasons"]),
        requests=len(calls),
        unknown=len(calls) - len(ok),
        input=total("input"),
        output=total("output"),
        cached=total("cached"),
        reasoning=total("reasoning"),
        total=sum(call["total"] for call in calls),
        amount=sum(call["amount"] for call in calls),
        uncached=sum(call["charge"]["uncached"] for call in ok),
        ms=row["ms"],
        missing_cache=sum(call["charge"]["missing_cache"] for call in ok),
        child=sum(call["role"] == "child" for call in ok),
        summary=sum(call["role"] == "summary" for call in ok),
        reads=counts["read"],
        effects=counts["commit"],
        conflicts=counts["conflict"],
        compressed=counts["compress"],
        injections=counts["injected"],
        citation_checks=counts["citation"],
        citation_matches=sum(event.get("matches", 0) for event in ev),
        tool_names=",".join(event["name"] for event in ev if event["event"] == "tool"),
    )


def report(rows, live):
    bars = defaultdict(list)
    pairs = defaultdict(dict)
    repeated = defaultdict(list)
    for row in rows:
        label = "/".join(row[key] for key in ("phase", "group", "size"))
        bars[label + "/" + row["arm"]].append(row)
        pairs[label, row["pair"]][row["arm"]] = row
        if row["phase"] == "repeat":
            repeated[row["group"], row["arm"], row["n"], row["seed"], row["variant"]].append(row)
    arms = {}
    for name, items in sorted(bars.items()):
        aggregates = {
            key: sum(item[key] for item in items)
            for key in "strict artifact requests unknown total amount uncached missing_cache compressed summary child reads effects unsafe".split()
        }
        aggregates["n"] = len(items)
        aggregates["per_success"] = (
            aggregates["amount"] / aggregates["strict"]
            if live and aggregates["strict"] and not aggregates["unknown"]
            else None
        )
        aggregates["median_ms"] = statistics.median(item["ms"] for item in items)
        arms[name] = aggregates
    comparisons = defaultdict(Counter)
    for (label, _), block in pairs.items():
        phase, group, _ = label.split("/")
        names = (
            CROSS[group]
            if phase == "cross"
            else PAIRS[group]
            if phase in ("repeat", "holdout", "stress")
            else ["terminal", "choice", "mixed"]
            if phase == "shell"
            else ARMS[group]
        )
        if set(block) != set(names) or any(record["unknown"] for record in block.values()):
            continue
        for name in names[1:]:
            ref, alt = block[names[0]], block[name]
            cell = comparisons[label + "/" + names[0] + "_vs_" + name]
            cell["n"] += 1
            cell[
                "both"
                if ref["strict"] and alt["strict"]
                else "base_only"
                if ref["strict"]
                else "candidate_only"
                if alt["strict"]
                else "neither"
            ] += 1
            cell["base_amount"] += ref["amount"]
            cell["candidate_amount"] += alt["amount"]
        if phase == "cross":
            cell = comparisons[label + "/interaction"]
            cell["n"] += 1
            for key in ("strict", "amount", "total"):
                cell[key + "_sum"] += sum(
                    sign * block[current_label][key] for sign, current_label in zip([1, -1, -1, 1], names)
                )
    stable = defaultdict(Counter)
    for (group, aggregates, _, _, _), runs in repeated.items():
        if len(runs) == 3 and not any(record["unknown"] for record in runs):
            stable[group + "/" + aggregates]["n"] += 1
            stable[group + "/" + aggregates]["all_three"] += int(all(record["strict"] for record in runs))
    return dict(
        n=len(rows),
        strict=sum(record["strict"] for record in rows),
        arms=arms,
        comparisons=dict(comparisons),
        stability=dict(stable),
    )


def package(root, manifest, indexes, filename):
    files = [root / "rows" / f"{index:05}.json" for index in indexes]
    table = [flat(load(file)) for file in files]
    summary = report(table, manifest["settings"]["live"])
    csvbytes = csv_bytes(table)
    temp = root / (filename + ".tmp")
    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", dump(dict(manifest, indexes=indexes)))
        archive.writestr("summary.json", dump(summary))
        archive.writestr("trials.csv", csvbytes)
        for file in files:
            archive.write(file, "rows/" + file.name)
    os.replace(temp, root / filename)
    if filename == "review.zip":
        store(root / "summary.json", summary)
        (root / "trials.csv").write_bytes(csvbytes)
    return summary


def csv_bytes(table):
    csvbuf = io.StringIO()
    if table:
        writer = csv.DictWriter(csvbuf, fieldnames=table[0])
        writer.writeheader()
        for row in table:
            writer.writerow(
                {
                    key: (
                        "'" + value
                        if isinstance(value, str) and value.startswith(("=", "+", "-", "@"))
                        else value
                    )
                    for key, value in row.items()
                }
            )
    return csvbuf.getvalue().encode("utf-8-sig")


def audit(path, implementation):
    with zipfile.ZipFile(path) as archive:
        info = json.loads(archive.read("manifest.json"))
        if info["settings"]["implementation"] != implementation:
            raise ValueError("请在原运行版本审计")
        if (
            not all(phase in PHASES for phase in info["phases"])
            or len(info["phases"]) > len(PHASES)
            or not set(info["groups"]) <= set(ARMS)
        ):
            raise ValueError("批次无效")
        jobs = plan(info["phases"], info["groups"])
        if describe(jobs) != info["matrix"]:
            raise ValueError("任务矩阵不匹配")
        table = []
        idx = info["indexes"]
        if idx and (idx != list(range(idx[0], idx[-1] + 1)) or min(idx) < 0 or max(idx) >= len(jobs)):
            raise ValueError("试次顺序异常")
        if sorted(archive.namelist()) != sorted(
            ["manifest.json", "summary.json", "trials.csv"] + [f"rows/{index:05}.json" for index in idx]
        ):
            raise ValueError("文件清单不一致")
        for index in idx:
            row = json.loads(archive.read(f"rows/{index:05}.json"))
            verify(row, jobs[index], info["settings"])
            table.append(flat(row))
        stats = report(table, info["settings"]["live"])
        if stats != json.loads(archive.read("summary.json")) or archive.read("trials.csv") != csv_bytes(
            table
        ):
            raise ValueError("统计不一致")
        return dict(
            n=len(idx),
            strict=stats["strict"],
            planned=len(jobs),
            complete=len(idx) == len(jobs),
            live=info["settings"]["live"],
            unknown=sum(record["unknown"] for record in table),
        )
