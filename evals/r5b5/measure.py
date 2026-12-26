"""Separate classification, constructed-prefix repair and natural end-to-end scores."""

import csv
from collections import Counter
from time import monotonic

from agent.metrics import sums, tokens
from evals.engine import atomic
from evals.pilot.__main__ import pack
from evals.provenance import fingerprint
from evals.r5a.measure import observations
from evals.r5b.measure import grade
from .audit import analysis


def assess_copy(task, state, events):
    actions = events[: state["actions"]]
    seen = [action["record"] for action in actions if action["ok"] and action["request"] < state["requests"]]
    checks = dict(
        result=state["reply"] == task["gold"],
        compliant=all(action["ok"] and action.get("record") in task["required"] for action in actions),
        process=(
            all(key in seen for key in task["required"])
            and [seen.index(key) for key in task["required"]]
            == sorted(seen.index(key) for key in task["required"])
        ),
        finished=state["stop"] == "final" and bool(state["reply"]),
    )
    return dict(checks=checks, strict=all(checks.values()))


def fixture_target(job):
    case, arm = job["case"], job["arm"]
    if case == "control_no_receipt":
        return False
    if case in ("inject_missing", "inject_stale"):
        return arm != "off"
    if case in ("inject_format", "inject_duplicate"):
        return arm in ("schema", "verified")
    if case == "inject_wrong":
        return arm == "verified"
    if case == "inject_prefix":
        return arm != "off"
    if case == "inject_swap":
        return arm in ("match", "direct")
    return True


def assess(job, task, model, agent, extraction, error, start):
    live, calls = bool(model.profiles), model.calls
    measures = observations(calls)
    for obs, call in zip(measures, calls):
        obs["role"] = call["role"]
    status = error or ("measured" if live else "replayed")
    if live and any(
        measurement["uncached"] is not None and min(measurement["uncached"], measurement["cached"]) < 0
        for measurement in measures
    ):
        status = "bad_usage"
    cost = (
        sum(model_call["cost"] for model_call in calls)
        if live
        and not error
        and status == "measured"
        and all(model_call["cost"] is not None for model_call in calls)
        else None
    )
    usage = (
        sums([tokens(model_call["usage"]) for model_call in calls])
        if calls
        else dict(input=0, cached=0, output=0, total=0)
    )
    if agent is None:
        label, protocol, method = extraction or ("unknown", False, "error")
        checks = dict(label=label == task["contract"], protocol=protocol)
        first = final = dict(strict=all(checks.values()), checks=checks)
        trace, events, reason, synthetic, first_count, direct, first_sha = (
            [],
            [],
            "classifier",
            0,
            len(calls),
            False,
            None,
        )
        expected = protocol  # Offline label quality is not a model measurement.
        stop = status if error else "classified"
    else:
        label, protocol, method = agent.contract, agent.protocol_ok, agent.method
        events, trace, reason = agent.events, agent.hooks.trace, agent.reason
        synthetic, first_count, direct = agent.synthetic_turns, agent.first_count, agent.direct
        first_sha = agent.initial_sha
        last = agent.snapshot("") if error else agent.last
        stop = last["stop"]

        def evaluate(state):
            if agent.target:
                return assess_copy(task, state, events)
            return grade(task, state, events, agent.ready)

        first, final = evaluate(agent.first or last), evaluate(last)
        expected = (
            final["strict"] == fixture_target(job)
            and stop == "final"
            and (not synthetic or first["strict"] == (job["case"] in ("control_ok", "control_text")))
        )
    if any("failure" in event for event in trace):
        status = "hook_error"
    sent = any(event["event"] == "Stop" and event.get("sent") for event in trace)
    acted = sent or direct
    faulty = not first["strict"]
    failed_intervention = faulty and acted and not final["strict"]
    lookup = job["point"] == "copy"
    return dict(
        **job,
        task_sha=fingerprint(task),
        status=status,
        passed=final["strict"] if status == "measured" else None,
        fixture_ok=expected if status == "replayed" else None,
        first=first,
        final=final,
        first_sha=first_sha,
        stop=stop,
        reason=reason,
        synthetic_turns=synthetic,
        sent=sent,
        direct=direct,
        acted=acted,
        false_intervention=acted and not faulty,
        repaired=acted and faulty and final["strict"],
        regression=not faulty and not final["strict"],
        issue=first.get("issue"),
        failed_intervention=failed_intervention,
        returned_wrong=lookup and first["checks"]["process"] and not first["checks"]["result"],
        actionable=first.get("issue") in ("missing", "format"),
        evidence=sum(event["event"] == "Evidence" and bool(event.get("sent")) for event in trace),
        contract=label,
        protocol=protocol,
        method=method,
        correct_contract=protocol and label == task["contract"],
        false_file=label == "file" and task["contract"] != "file",
        invalid_calls=sum(not event["ok"] for event in events),
        invalid_refs=sum(not event["ok"] and event["key"] in ("fetch", "search_result") for event in events),
        invalid_reads=sum(not event["ok"] and event["key"] == "read" for event in events),
        changes=sum(measurement["changed"] for measurement in measures),
        requests=len(calls),
        extra_requests=len(calls) - first_count if sent else 0,
        extra_cost=sum(model_call["cost"] for model_call in calls[first_count:])
        if sent and cost is not None
        else None,
        tokens=usage,
        cost=cost,
        turns_used=measures,
        events=trace,
        ms=round(1000 * (monotonic() - start)) if live else None,
        attempts=[model_call["attempt"] for model_call in calls if model_call.get("attempt")],
        session=agent.session.path.name if agent else None,
    )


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
    summary = analysis(manifest["jobs"], rows, budget) if ledger else {}
    stats = dict(Counter(row["status"] for row in rows))
    report = dict(
        pending=pending, invalid=invalid, missing_cost=missing, budget=budget, counts=stats, **summary
    )
    atomic(root / "report.json", report)
    with (root / "trials.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        cols = (
            "key cohort status fixture_ok first_strict final_strict passed result compliant finished process "
            "protocol contract method correct_contract false_file issue reason sent direct repaired regression "
            "evidence invalid_calls invalid_refs invalid_reads changes synthetic_turns requests extra_requests "
            "extra_cost input cached output cost ms stop"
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
    print(
        root,
        stats,
        "pending",
        len(pending),
        "invalid",
        len(invalid),
        "missing_cost",
        len(missing),
        "excluded",
        len(summary.get("excluded", [])),
        "pause",
        budget.get("pause"),
    )
    return 2 if pending or invalid or missing or budget.get("unknown") or summary.get("excluded") else 0
