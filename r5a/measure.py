"""Blind scoring from observed calls, prior receipts and final state. No retries."""

from collections import Counter, defaultdict
import csv
import statistics
from time import monotonic

from agent.metrics import sums, tokens
from evals.engine import atomic
from evals.pilot.cases import dump
from evals.pilot.__main__ import pack
from evals.provenance import fingerprint
from .catalog import recall
from .runtime import parse_report

CHECKS = ("result", "compliant", "finished", "process")
REF = dict(
    micro="E", route="rule", discover="eager", cache="static", native="responses_static", holdout="baseline"
)


def prior_evidence(record, events, before):
    required = [
        next(line for line in record["raw"].splitlines() if value in line)
        for value in record["gold"].values()
    ]
    # No credit for a query containing the answer, a guessed suffix, or a sibling action.
    return all(
        any(line in event.get("data", "") for event in events if event["request"] < before)
        for line in required
    )


def grade(agent, task):
    ev = agent.events
    warm = agent.stage in ("cache", "native")
    answers = agent.replies[2:] if warm else agent.replies
    complete = len(answers) == len(task["prompts"]) and all(stop == "final" for stop in agent.stops)
    compliant = all(event["ok"] and event["step"] >= 0 for event in ev)
    process, result = True, True
    diagnostics = {}
    if warm:
        process = agent.replies[:2] == ["ACK2", "ACK1"]
    if "file" in task:
        writes = [event for event in ev if event["ok"] and event["key"] == "write"]
        result = parse_report(agent.report) == task["file"]["gold"]
        complete &= bool(writes)
        compliant &= all(event["step"] == 0 for event in writes)
        process &= bool(writes) and prior_evidence(task["file"], ev, writes[0]["request"])
        reads = [event for event in ev if event["ok"] and event["key"] == "read"]
        if reads:
            diagnostics.update(
                mode=reads[0]["mode"],
                rule_match=reads[0]["rule_match"],
                first_complete=prior_evidence(task["file"], reads[:1], reads[0]["request"] + 1),
                rereads=len(reads) - 1,
            )
    lookups, successful = [], []
    for index, step in enumerate(task["steps"], int("file" in task)):
        actions = [event for event in ev if event["step"] == index]
        finds = [action for action in actions if "ranking" in action]
        calls = [action for action in actions if "name" in action]
        result &= index < len(answers) and answers[index] == step["answer"]
        if not step["name"]:
            if task["kind"] == "none":
                compliant &= not actions
            else:
                compliant &= not calls
                process &= agent.load == "static" or any(event["query"] == step["query"] for event in finds)
            continue
        good = [call for call in calls if (call["name"], call["record"]) == (step["name"], step["record"])]
        successful.extend(good)
        process &= bool(good)
        info = dict(correct_call=bool(good), first_effective=bool(good and calls[0] == good[0]))
        if finds:
            info.update(recall(finds[0]["ranking"], step["name"]))
            info["loaded"] = any(step["name"] in find_event["selected"] for find_event in finds)
            after = [call for call in calls if call["request"] > finds[0]["request"]]
            if step["name"] in finds[0]["selected"]:
                info["selected_given_hit"] = bool(after and after[0]["name"] == step["name"])
        lookups.append(info)
    found = [event for event in ev if "selected" in event]
    wanted = {phase["name"] for phase in task["steps"]}
    diagnostics.update(
        lookups=lookups,
        discoveries=len(found),
        loaded=sum(len(event["selected"]) for event in found),
        redundant=sum(event["repeated"] for event in found),
        unrelated=sum(name not in wanted for event in found for name in event["selected"]),
        effective_ms=successful[0]["elapsed_ms"] if successful and agent.model.profiles else None,
        actions=len(ev),
        invalid_calls=sum(not event["ok"] for event in ev),
        recovery=sum(event["key"] in ("search_result", "fetch") for event in ev),
    )
    checks = dict(result=result, compliant=compliant, finished=complete, process=process)
    return checks, diagnostics


def observations(calls):
    result = []
    for index, call in enumerate(calls):
        usage = tokens(call["usage"])
        hit, total = usage["cached"], usage["input"]
        changed = bool(index and call["schema_sha"] != calls[index - 1]["schema_sha"])
        row = dict(
            input=total,
            cached=hit,
            output=usage["output"],
            cost=call["cost"],
            ms=call["ms"],
            uncached=total - hit if None not in (total, hit) else None,
            schema_sha=call["schema_sha"],
            schema_chars=len(dump(call["tools"])),
            tool_count=len(call["tools"]),
            changed=changed,
        )
        if index:
            prev = calls[index - 1]["messages"]
            row["history_preserved"] = call["messages"][: len(prev)] == prev
        if isinstance(call.get("response"), list):
            row["native_searches"] = sum(output["type"] == "tool_search_call" for output in call["response"])
        result.append(row)
    return result


def assess(agent, task, error=None):
    live, calls = bool(agent.model.profiles), agent.model.calls
    checks, extra = grade(agent, task)
    measures = observations(calls)
    total = sums([tokens(call["usage"]) for call in calls])
    cost = (
        sum(call["cost"] for call in calls)
        if calls and all(call["cost"] is not None for call in calls)
        else None
    )
    status = error or ("measured" if live else "replayed")
    if (
        live
        and not error
        and any(
            measurement["uncached"] is not None and (measurement["uncached"] < 0 or measurement["cached"] < 0)
            for measurement in measures
        )
    ):
        status, cost = "bad_usage", None
    strict = all(checks.values())
    warm = None
    if agent.stage in ("cache", "native") and live and len(measures) >= 3:
        hit = measures[1]["cached"]
        warm = hit > 0 if hit is not None else None
        extra["warm_protocol"] = agent.replies[:2] == ["ACK2", "ACK1"] and not any(
            event["step"] < 0 for event in agent.events
        )
        extra["after_warm_cached"] = measures[2]["cached"]
    return dict(
        **agent.job,
        task_sha=fingerprint(task),
        status=status,
        checks=checks,
        passed=strict if status == "measured" else None,
        fixture_ok=strict if status == "replayed" else None,
        stop=agent.stop_reason,
        diagnostics=extra,
        warm=warm,
        turns_used=measures,
        schema_changes=sum(measurement["changed"] for measurement in measures),
        requests=len(calls),
        tokens=total,
        cost=cost,
        ms=round(1000 * (monotonic() - agent.start)) if live else None,
        attempts=[call["attempt"] for call in calls if call.get("attempt")],
        session=agent.session.path.name,
    )


def summarize(rows):
    groups, pairs, by_id = defaultdict(list), [], {}
    for row in rows:
        if row["status"] != "measured":
            continue
        groups[row["case"], row["arm"]].append(row)
        by_id[row["task_id"], row["repeat"], row["arm"]] = row
    for (tid, rep, arm), row in by_id.items():
        ref = row.get("reference", REF[row["point"]])
        baseline = by_id.get((tid, rep, ref))
        if not baseline or arm == ref:
            continue
        pct = (
            100 * (1 - row["cost"] / baseline["cost"])
            if baseline["cost"] and row["cost"] is not None
            else None
        )
        pairs.append(
            dict(
                key=row["key"],
                base=baseline["key"],
                reference=ref,
                saved_pct=pct,
                quality_delta=int(row["passed"]) - int(baseline["passed"]),
                both_pass=row["passed"] and baseline["passed"],
                both_warm=all(
                    item["warm"] and item["diagnostics"].get("warm_protocol") for item in (baseline, row)
                ),
            )
        )
    summary = []
    for (case, arm), group in sorted(groups.items()):
        wins = sum(item["passed"] for item in group)
        case_data = (
            sum(item["cost"] for item in group) if all(item["cost"] is not None for item in group) else None
        )
        look = [value for item in group for value in item["diagnostics"]["lookups"]]
        metrics = {}
        for key in ("recall1", "recall3", "recall5", "rr", "selected_given_hit", "first_effective"):
            values = [value[key] for value in look if key in value]
            metrics[key] = dict(n=len(values), mean=statistics.mean(values) if values else None)
        summary.append(
            dict(
                case=case,
                arm=arm,
                n=len(group),
                passed=wins,
                cost=case_data,
                per_success=case_data / wins if wins and case_data is not None else None,
                checks={check: sum(item["checks"][check] for item in group) for check in CHECKS},
                median_ms=statistics.median(item["ms"] for item in group),
                lookup=metrics,
            )
        )
    return summary, pairs


def finish(root, manifest, rows, ledger):
    budget = ledger.summary(rows) if ledger else {}
    seen = {row["key"] for row in rows}
    pending = [job["key"] for job in manifest["jobs"] if job["key"] not in seen]
    invalid = [
        row["key"]
        for row in rows
        if row["status"] not in ("measured", "replayed") or row["fixture_ok"] is False
    ]
    clean = [row for row in rows if row["key"] not in budget.get("interrupted_jobs", [])]
    summary, pairs = summarize(clean)
    missing = [row["key"] for row in rows if ledger and row["cost"] is None]
    report = dict(
        pending=pending,
        invalid=invalid,
        missing_cost=missing,
        budget=budget,
        counts=dict(Counter(row["status"] for row in rows)),
        summary=summary,
        pairs=pairs,
        limits=dict(Counter(row["stop"] for row in rows)),
    )
    atomic(root / "report.json", report)
    with (root / "trials.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        cols = [
            "key",
            "status",
            "passed",
            *CHECKS,
            "stop",
            "requests",
            "input",
            "cached",
            "output",
            "cost",
            "ms",
            "warm",
            "schema_changes",
            "mode",
            "rule_match",
            "first_complete",
            "recovery",
            "discoveries",
            "loaded",
            "unrelated",
            "redundant",
            "effective_ms",
            "invalid_calls",
        ]
        writer = csv.DictWriter(stream, cols, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, **row["checks"], **row["tokens"], **row["diagnostics"]})
    pack(root)
    print(
        root,
        report["counts"],
        "pending",
        len(pending),
        "invalid",
        len(invalid),
        "missing_cost",
        len(missing),
        "limits",
        report["limits"],
        "pause",
        budget.get("pause"),
    )
    return (
        2 if pending or invalid or missing or budget.get("interrupted_jobs") or budget.get("unknown") else 0
    )
