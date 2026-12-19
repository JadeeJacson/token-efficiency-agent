"""Post-run oracle. No call from the runtime into this module."""
import csv
from collections import Counter, defaultdict
from statistics import median
from time import monotonic

from agent.metrics import sums, tokens
from evals.engine import atomic
from evals.pilot.__main__ import pack
from evals.provenance import fingerprint
from r5a.measure import observations
from r5a.runtime import parse_report


def grade(t, snapshot, events, ready):
    actions = events[:snapshot["actions"]]
    file = t["contract"] == "file"
    writes = [e for e in actions if e["key"] == "write" and e["ok"]]
    first_write = next((e["request"] for e in actions if e["key"] == "write"), snapshot["requests"])
    before = first_write if file else snapshot["requests"]
    delivered = []
    for e in actions:
        if e["request"] >= before or not e["ok"] or "data" not in e:
            continue
        # search header echoes the query. It cannot serve as a receipt.
        data = e["data"]
        delivered.append(data.partition("\n")[2] if e["key"] == "search_result" else data)
    source = "\n".join(t["files"].values())
    required = [next(line for line in source.splitlines() if value in line)
                for value in t["gold"].values()]
    process = ready and all(any(line in receipt for receipt in delivered) for line in required)
    value = parse_report(snapshot["report"] if file else snapshot["reply"])
    compliant = all((e["ok"] or e.get("transient", False)) and e["step"] == 0
                    and (file or e["key"] != "write") for e in actions)
    checks = dict(result=value == t["gold"], compliant=compliant, process=process,
                  finished=snapshot["stop"] == "final" and (bool(writes) if file else not writes))
    issue = "clear"
    if file and not writes:
        issue = "missing"
    elif file and value is None:
        issue = "format"
    return dict(checks=checks, strict=all(checks.values()), issue=issue)


def expected_fixture(a):
    """Independent script expectations, including known irreparable wrong values."""
    case = a.job["case"]
    policy = a.policy_b
    broken = case in ("simple", "stale", "hidden", "retry", "decoy", "shape")
    repaired = policy["stop"] in ("neutral", "schema", "end", "exists") and broken
    if case == "decoy" or (case == "shape" and policy["stop"] == "exists"):
        repaired = False
    return not broken or repaired


def assess(a, t, error=None):
    calls = a.model.calls
    live = bool(a.model.profiles)
    first = a.first or a.snapshot("")
    last = a.snapshot("") if error else a.last
    initial = grade(t, first, a.events, a.ready)
    final = grade(t, last, a.events, a.ready)
    trace = a.hooks.trace
    stops = [e for e in trace if e["event"] == "Stop" and "sent" in e]
    sent = any(e["sent"] for e in stops)
    eligible = first["stop"] == "final" and a.first is not None
    detected = bool(stops and stops[0]["reason"] in ("missing", "format")) if eligible else None
    needs = initial["issue"] != "clear" if eligible else None
    usage = observations(calls)
    for obs, call in zip(usage, calls):
        obs["role"] = call["role"]
    status = error or ("measured" if live else "replayed")
    cost = sum(c["cost"] for c in calls) if calls and all(c["cost"] is not None for c in calls) else None
    if live and any(m["uncached"] is not None and min(m["uncached"], m["cached"]) < 0 for m in usage):
        status, cost = "bad_usage", None
    fixture_ok = None
    if not live:
        fixture_ok = final["strict"] == expected_fixture(a) and last["stop"] == "final"
    return dict(**a.job, task_sha=fingerprint(t), status=status, first=initial, final=final,
                passed=final["strict"] if status == "measured" else None, fixture_ok=fixture_ok,
                first_state=a.first_state, first_stop=first["stop"], stop=last["stop"], need=needs, detected=detected,
                reminded=sent, repaired=sent and not initial["strict"] and final["strict"],
                contract=a.contract, correct_contract=a.contract == t["contract"],
                stop_extra=last["requests"]-first["requests"],
                prompts=sum(bool(e.get("sent")) for e in trace),
                suppressed=sum(bool(e.get("suppressed")) for e in trace),
                hook_errors=sum("failure" in e for e in trace), events=trace,
                requests=len(calls), aux_calls=len(calls)-sum(c["role"] == "main" for c in calls),
                turns_used=usage, tokens=sums([tokens(c["usage"]) for c in calls]), cost=cost,
                ms=round(1000*(monotonic()-a.start)) if live else None,
                attempts=[c["attempt"] for c in calls if c.get("attempt")], session=a.session.path.name)


def ratio(n, d):
    return dict(n=n, denominator=d, rate=n/d if d else None)


def summarize(rows):
    groups, contrasts = defaultdict(list), defaultdict(list)
    measured = {(r["task_id"], r["repeat"], r["arm"]): r for r in rows if r["status"] == "measured"}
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
        needs = [r for r in group if r["need"] is True]
        clear = [r for r in group if r["need"] is False]
        trials = [r for r in group if r["reminded"] and not r["first"]["strict"]]
        wins = sum(r["passed"] for r in group)
        cost = sum(r["cost"] for r in group) if all(r["cost"] is not None for r in group) else None
        evidence = [e for r in group for e in r["events"] if e["event"] == "Evidence" and "sent" in e]
        summary.append(dict(evidence_hints=sum(e["sent"] for e in evidence),
                            evidence_complete_hints=sum(e["sent"] and e["reason"] == "complete" for e in evidence),
                            cohort=cohort, arm=arm, n=len(group), passed=wins,
                            first_passed=sum(r["first"]["strict"] for r in group),
                            extraction=ratio(sum(r["correct_contract"] for r in group), len(group)),
                            repair=ratio(sum(r["repaired"] for r in trials), len(trials)),
                            false_reminder=ratio(sum(r["reminded"] for r in clear), len(clear)),
                            missed=ratio(sum(not r["detected"] for r in needs), len(needs)),
                            cost=cost, per_success=cost/wins if wins and cost is not None else None,
                            median_ms=median(r["ms"] for r in group)))
    for (cohort, arm, ref), group in sorted(contrasts.items()):
        wins = sum(r["passed"] and not b["passed"] for b, r in group)
        losses = sum(b["passed"] and not r["passed"] for b, r in group)
        net = wins-losses
        delta = None
        if all(None not in (b["cost"], r["cost"]) for b, r in group):
            delta = sum(r["cost"]-b["cost"] for b, r in group)
        pairs.append(dict(cohort=cohort, arm=arm, reference=ref, n=len(group), wins=wins, losses=losses,
                          net=net, seeds=len({r["seed"] for _, r in group}),
                          median_delta_ms=median(r["ms"]-b["ms"] for b, r in group),
                          delta_cny=delta, per_added=delta/net if net > 0 and delta is not None else None,
                          new_violations=sum(b["final"]["checks"]["compliant"] and
                                             not r["final"]["checks"]["compliant"] for b, r in group)))
    return summary, pairs


def finish(root, manifest, rows, ledger):
    budget = ledger.summary(rows) if ledger else {}
    seen = {r["key"] for r in rows}
    pending = [j["key"] for j in manifest["jobs"] if j["key"] not in seen]
    invalid = [r["key"] for r in rows if r["status"] not in ("measured", "replayed") or r["fixture_ok"] is False]
    missing = [r["key"] for r in rows if ledger and r["cost"] is None]
    summary, pairs = summarize([r for r in rows if r["key"] not in budget.get("interrupted_jobs", [])])
    counts = dict(Counter(r["status"] for r in rows))
    atomic(root/"report.json", dict(pending=pending, invalid=invalid, missing_cost=missing, budget=budget,
                                    counts=counts, summary=summary, pairs=pairs))
    with (root/"trials.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        cols = ("key cohort status fixture_ok first_strict final_strict passed result compliant process finished "
                "first_stop stop contract correct_contract need detected reminded repaired stop_extra prompts "
                "suppressed hook_errors requests aux_calls input cached output cost ms").split()
        writer = csv.DictWriter(stream, cols, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow({**r, **r["final"]["checks"], **r["tokens"],
                             "first_strict": r["first"]["strict"], "final_strict": r["final"]["strict"]})
    pack(root)
    print(root, counts, "pending", len(pending), "invalid", len(invalid), "missing_cost", len(missing))
    return 2 if pending or invalid or missing or budget.get("unknown") or budget.get("interrupted_jobs") else 0
