"""Post-run oracle. No call from the runtime into this module."""

import csv
from collections import Counter, defaultdict
from statistics import median
from time import monotonic

from agent.metrics import sums, tokens
from evals.engine import atomic
from evals.pilot.__main__ import pack
from evals.provenance import fingerprint
from evals.r5a.measure import observations
from evals.r5a.runtime import parse_report


def grade(task, snapshot, events, ready):
    actions = events[: snapshot["actions"]]
    file = task["contract"] == "file"
    writes = [action for action in actions if action["key"] == "write" and action["ok"]]
    first_write = next(
        (action["request"] for action in actions if action["key"] == "write"), snapshot["requests"]
    )
    before = first_write if file else snapshot["requests"]
    delivered = []
    for action in actions:
        if action["request"] >= before or not action["ok"] or "data" not in action:
            continue
        # search header echoes the query. It cannot serve as a receipt.
        data = action["data"]
        delivered.append(data.partition("\n")[2] if action["key"] == "search_result" else data)
    source = "\n".join(task["files"].values())
    required = [
        next(line for line in source.splitlines() if value in line) for value in task["gold"].values()
    ]
    process = ready and all(any(line in receipt for receipt in delivered) for line in required)
    value = parse_report(snapshot["report"] if file else snapshot["reply"])
    compliant = all(
        (current_action["ok"] or current_action.get("transient", False))
        and current_action["step"] == 0
        and (file or current_action["key"] != "write")
        for current_action in actions
    )
    checks = dict(
        result=value == task["gold"],
        compliant=compliant,
        process=process,
        finished=snapshot["stop"] == "final" and (bool(writes) if file else not writes),
    )
    issue = "clear"
    if file and not writes:
        issue = "missing"
    elif file and value is None:
        issue = "format"
    return dict(checks=checks, strict=all(checks.values()), issue=issue)


def expected_fixture(agent):
    """Independent script expectations, including known irreparable wrong values."""
    case = agent.job["case"]
    policy = agent.policy_b
    broken = case in ("simple", "stale", "hidden", "retry", "decoy", "shape")
    repaired = policy["stop"] in ("neutral", "schema", "end", "exists") and broken
    if case == "decoy" or (case == "shape" and policy["stop"] == "exists"):
        repaired = False
    return not broken or repaired


def assess(agent, task, error=None):
    calls = agent.model.calls
    live = bool(agent.model.profiles)
    first = agent.first or agent.snapshot("")
    last = agent.snapshot("") if error else agent.last
    initial = grade(task, first, agent.events, agent.ready)
    final = grade(task, last, agent.events, agent.ready)
    trace = agent.hooks.trace
    stops = [event for event in trace if event["event"] == "Stop" and "sent" in event]
    sent = any(event["sent"] for event in stops)
    eligible = first["stop"] == "final" and agent.first is not None
    detected = bool(stops and stops[0]["reason"] in ("missing", "format")) if eligible else None
    needs = initial["issue"] != "clear" if eligible else None
    usage = observations(calls)
    for obs, call in zip(usage, calls):
        obs["role"] = call["role"]
    status = error or ("measured" if live else "replayed")
    cost = (
        sum(model_call["cost"] for model_call in calls)
        if calls and all(model_call["cost"] is not None for model_call in calls)
        else None
    )
    if live and any(
        charge["uncached"] is not None and min(charge["uncached"], charge["cached"]) < 0 for charge in usage
    ):
        status, cost = "bad_usage", None
    fixture_ok = None
    if not live:
        fixture_ok = final["strict"] == expected_fixture(agent) and last["stop"] == "final"
    return dict(
        **agent.job,
        task_sha=fingerprint(task),
        status=status,
        first=initial,
        final=final,
        passed=final["strict"] if status == "measured" else None,
        fixture_ok=fixture_ok,
        first_state=agent.first_state,
        first_stop=first["stop"],
        stop=last["stop"],
        need=needs,
        detected=detected,
        reminded=sent,
        repaired=sent and not initial["strict"] and final["strict"],
        contract=agent.contract,
        correct_contract=agent.contract == task["contract"],
        stop_extra=last["requests"] - first["requests"],
        prompts=sum(bool(event.get("sent")) for event in trace),
        suppressed=sum(bool(event.get("suppressed")) for event in trace),
        hook_errors=sum("failure" in event for event in trace),
        events=trace,
        requests=len(calls),
        aux_calls=len(calls) - sum(model_call["role"] == "main" for model_call in calls),
        turns_used=usage,
        tokens=sums([tokens(model_call["usage"]) for model_call in calls]),
        cost=cost,
        ms=round(1000 * (monotonic() - agent.start)) if live else None,
        attempts=[model_call["attempt"] for model_call in calls if model_call.get("attempt")],
        session=agent.session.path.name,
    )


def ratio(numerator, denominator):
    return dict(n=numerator, denominator=denominator, rate=numerator / denominator if denominator else None)


def summarize(rows):
    groups, contrasts = defaultdict(list), defaultdict(list)
    measured = {
        (record["task_id"], record["repeat"], record["arm"]): record
        for record in rows
        if record["status"] == "measured"
    }
    for (tid, rep, arm), row in measured.items():
        groups[row["cohort"], arm].append(row)
        ref = row["reference"]
        base = measured.get((tid, rep, ref))
        if base and arm != ref:
            if base["task_sha"] != row["task_sha"]:
                raise ValueError("配对输入不一致")
            contrasts[row["cohort"], arm, ref].append((base, row))
    summary, pairs = [], []
    for (cohort, arm), group in sorted(groups.items()):
        needs = [record for record in group if record["need"] is True]
        clear = [record for record in group if record["need"] is False]
        trials = [record for record in group if record["reminded"] and not record["first"]["strict"]]
        wins = sum(record["passed"] for record in group)
        cost = (
            sum(record["cost"] for record in group)
            if all(record["cost"] is not None for record in group)
            else None
        )
        evidence = [
            event
            for record in group
            for event in record["events"]
            if event["event"] == "Evidence" and "sent" in event
        ]
        summary.append(
            dict(
                evidence_hints=sum(event["sent"] for event in evidence),
                evidence_complete_hints=sum(
                    event["sent"] and event["reason"] == "complete" for event in evidence
                ),
                cohort=cohort,
                arm=arm,
                n=len(group),
                passed=wins,
                first_passed=sum(record["first"]["strict"] for record in group),
                extraction=ratio(sum(record["correct_contract"] for record in group), len(group)),
                repair=ratio(sum(trial["repaired"] for trial in trials), len(trials)),
                false_reminder=ratio(sum(record["reminded"] for record in clear), len(clear)),
                missed=ratio(sum(not record["detected"] for record in needs), len(needs)),
                cost=cost,
                per_success=cost / wins if wins and cost is not None else None,
                median_ms=median(record["ms"] for record in group),
            )
        )
    for (cohort, arm, ref), group in sorted(contrasts.items()):
        wins = sum(record["passed"] and not baseline["passed"] for baseline, record in group)
        losses = sum(baseline["passed"] and not record["passed"] for baseline, record in group)
        net = wins - losses
        delta = None
        if all(None not in (baseline["cost"], record["cost"]) for baseline, record in group):
            delta = sum(record["cost"] - baseline["cost"] for baseline, record in group)
        pairs.append(
            dict(
                cohort=cohort,
                arm=arm,
                reference=ref,
                n=len(group),
                wins=wins,
                losses=losses,
                net=net,
                seeds=len({record["seed"] for _, record in group}),
                median_delta_ms=median(record["ms"] - baseline["ms"] for baseline, record in group),
                delta_cny=delta,
                per_added=delta / net if net > 0 and delta is not None else None,
                new_violations=sum(
                    baseline["final"]["checks"]["compliant"] and not record["final"]["checks"]["compliant"]
                    for baseline, record in group
                ),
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
    missing = [row["key"] for row in rows if ledger and row["cost"] is None]
    summary, pairs = summarize([row for row in rows if row["key"] not in budget.get("interrupted_jobs", [])])
    counts = dict(Counter(row["status"] for row in rows))
    atomic(
        root / "report.json",
        dict(
            pending=pending,
            invalid=invalid,
            missing_cost=missing,
            budget=budget,
            counts=counts,
            summary=summary,
            pairs=pairs,
        ),
    )
    with (root / "trials.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        cols = (
            "key cohort status fixture_ok first_strict final_strict passed result compliant process finished "
            "first_stop stop contract correct_contract need detected reminded repaired stop_extra prompts "
            "suppressed hook_errors requests aux_calls input cached output cost ms"
        ).split()
        writer = csv.DictWriter(stream, cols, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    **row,
                    **row["final"]["checks"],
                    **row["tokens"],
                    "first_strict": row["first"]["strict"],
                    "final_strict": row["final"]["strict"],
                }
            )
    pack(root)
    print(root, counts, "pending", len(pending), "invalid", len(invalid), "missing_cost", len(missing))
    return (
        2 if pending or invalid or missing or budget.get("unknown") or budget.get("interrupted_jobs") else 0
    )
