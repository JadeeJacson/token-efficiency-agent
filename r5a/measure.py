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
REF = dict(micro="E", route="rule", discover="eager", cache="static",
           native="responses_static", holdout="baseline")


def prior_evidence(record, events, before):
    required = [next(line for line in record["raw"].splitlines() if v in line) for v in record["gold"].values()]
    # No credit for a query containing the answer, a guessed suffix, or a sibling action.
    return all(any(line in e.get("data", "") for e in events if e["request"] < before) for line in required)


def grade(a, task):
    ev = a.events
    warm = a.stage in ("cache", "native")
    answers = a.replies[2:] if warm else a.replies
    complete = (len(answers) == len(task["prompts"]) and all(s == "final" for s in a.stops))
    compliant = all(e["ok"] and e["step"] >= 0 for e in ev)
    process, result = True, True
    diagnostics = {}
    if warm:
        process = a.replies[:2] == ["ACK2", "ACK1"]
    if "file" in task:
        writes = [e for e in ev if e["ok"] and e["key"] == "write"]
        result = parse_report(a.report) == task["file"]["gold"]
        complete &= bool(writes)
        compliant &= all(e["step"] == 0 for e in writes)
        process &= bool(writes) and prior_evidence(task["file"], ev, writes[0]["request"])
        reads = [e for e in ev if e["ok"] and e["key"] == "read"]
        if reads:
            diagnostics.update(mode=reads[0]["mode"], rule_match=reads[0]["rule_match"],
                               first_complete=prior_evidence(task["file"], reads[:1], reads[0]["request"]+1),
                               rereads=len(reads)-1)
    lookups, successful = [], []
    for i, s in enumerate(task["steps"], int("file" in task)):
        actions = [e for e in ev if e["step"] == i]
        finds = [e for e in actions if "ranking" in e]
        calls = [e for e in actions if "name" in e]
        result &= i < len(answers) and answers[i] == s["answer"]
        if not s["name"]:
            if task["kind"] == "none":
                compliant &= not actions
            else:
                compliant &= not calls
                process &= a.load == "static" or any(e["query"] == s["query"] for e in finds)
            continue
        good = [e for e in calls if (e["name"], e["record"]) == (s["name"], s["record"])]
        successful.extend(good)
        process &= bool(good)
        info = dict(correct_call=bool(good), first_effective=bool(good and calls[0] == good[0]))
        if finds:
            info.update(recall(finds[0]["ranking"], s["name"]))
            info["loaded"] = any(s["name"] in f["selected"] for f in finds)
            after = [e for e in calls if e["request"] > finds[0]["request"]]
            if s["name"] in finds[0]["selected"]:
                info["selected_given_hit"] = bool(after and after[0]["name"] == s["name"])
        lookups.append(info)
    found = [e for e in ev if "selected" in e]
    wanted = {s["name"] for s in task["steps"]}
    diagnostics.update(lookups=lookups, discoveries=len(found),
                       loaded=sum(len(e["selected"]) for e in found),
                       redundant=sum(e["repeated"] for e in found),
                       unrelated=sum(n not in wanted for e in found for n in e["selected"]),
                       effective_ms=successful[0]["elapsed_ms"] if successful and a.model.profiles else None,
                       actions=len(ev), invalid_calls=sum(not e["ok"] for e in ev),
                       recovery=sum(e["key"] in ("search_result", "fetch") for e in ev))
    checks = dict(result=result, compliant=compliant, finished=complete, process=process)
    return checks, diagnostics


def observations(calls):
    result = []
    for i, c in enumerate(calls):
        u = tokens(c["usage"])
        hit, total = u["cached"], u["input"]
        changed = bool(i and c["schema_sha"] != calls[i-1]["schema_sha"])
        row = dict(input=total, cached=hit, output=u["output"], cost=c["cost"], ms=c["ms"],
                   uncached=total-hit if None not in (total, hit) else None,
                   schema_sha=c["schema_sha"], schema_chars=len(dump(c["tools"])),
                   tool_count=len(c["tools"]), changed=changed)
        if i:
            prev = calls[i-1]["messages"]
            row["history_preserved"] = c["messages"][:len(prev)] == prev
        if isinstance(c.get("response"), list):
            row["native_searches"] = sum(o["type"] == "tool_search_call" for o in c["response"])
        result.append(row)
    return result


def assess(a, task, error=None):
    live, calls = bool(a.model.profiles), a.model.calls
    checks, extra = grade(a, task)
    measures = observations(calls)
    total = sums([tokens(c["usage"]) for c in calls])
    cost = sum(c["cost"] for c in calls) if calls and all(c["cost"] is not None for c in calls) else None
    status = error or ("measured" if live else "replayed")
    if live and not error and any(m["uncached"] is not None and (m["uncached"] < 0 or m["cached"] < 0)
                                  for m in measures):
        status, cost = "bad_usage", None
    strict = all(checks.values())
    warm = None
    if a.stage in ("cache", "native") and live and len(measures) >= 3:
        hit = measures[1]["cached"]
        warm = hit > 0 if hit is not None else None
        extra["warm_protocol"] = a.replies[:2] == ["ACK2", "ACK1"] and not any(e["step"] < 0 for e in a.events)
        extra["after_warm_cached"] = measures[2]["cached"]
    return dict(**a.job, task_sha=fingerprint(task), status=status, checks=checks,
                passed=strict if status == "measured" else None,
                fixture_ok=strict if status == "replayed" else None,
                stop=a.stop_reason, diagnostics=extra, warm=warm, turns_used=measures,
                schema_changes=sum(m["changed"] for m in measures), requests=len(calls),
                tokens=total, cost=cost, ms=round(1000*(monotonic()-a.start)) if live else None,
                attempts=[c["attempt"] for c in calls if c.get("attempt")],
                session=a.session.path.name)


def summarize(rows):
    groups, pairs, by_id = defaultdict(list), [], {}
    for r in rows:
        if r["status"] != "measured":
            continue
        groups[r["case"], r["arm"]].append(r)
        by_id[r["task_id"], r["repeat"], r["arm"]] = r
    for (tid, rep, arm), r in by_id.items():
        ref = r.get("reference", REF[r["point"]])
        b = by_id.get((tid, rep, ref))
        if not b or arm == ref:
            continue
        pct = 100*(1-r["cost"]/b["cost"]) if b["cost"] and r["cost"] is not None else None
        pairs.append(dict(key=r["key"], base=b["key"], reference=ref, saved_pct=pct,
                          quality_delta=int(r["passed"])-int(b["passed"]), both_pass=r["passed"] and b["passed"],
                          both_warm=all(x["warm"] and x["diagnostics"].get("warm_protocol") for x in (b, r))))
    summary = []
    for (case, arm), group in sorted(groups.items()):
        wins = sum(x["passed"] for x in group)
        c = sum(x["cost"] for x in group) if all(x["cost"] is not None for x in group) else None
        look = [v for x in group for v in x["diagnostics"]["lookups"]]
        metrics = {}
        for key in ("recall1", "recall3", "recall5", "rr", "selected_given_hit", "first_effective"):
            values = [v[key] for v in look if key in v]
            metrics[key] = dict(n=len(values), mean=statistics.mean(values) if values else None)
        summary.append(dict(case=case, arm=arm, n=len(group), passed=wins, cost=c,
                            per_success=c/wins if wins and c is not None else None,
                            checks={k: sum(x["checks"][k] for x in group) for k in CHECKS},
                            median_ms=statistics.median(x["ms"] for x in group), lookup=metrics))
    return summary, pairs


def finish(root, manifest, rows, ledger):
    budget = ledger.summary(rows) if ledger else {}
    seen = {r["key"] for r in rows}
    pending = [j["key"] for j in manifest["jobs"] if j["key"] not in seen]
    invalid = [r["key"] for r in rows if r["status"] not in ("measured", "replayed")
               or r["fixture_ok"] is False]
    clean = [r for r in rows if r["key"] not in budget.get("interrupted_jobs", [])]
    summary, pairs = summarize(clean)
    missing = [r["key"] for r in rows if ledger and r["cost"] is None]
    report = dict(pending=pending, invalid=invalid, missing_cost=missing, budget=budget,
                  counts=dict(Counter(r["status"] for r in rows)), summary=summary, pairs=pairs,
                  limits=dict(Counter(r["stop"] for r in rows)))
    atomic(root/"report.json", report)
    with (root/"trials.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        cols = ["key", "status", "passed", *CHECKS, "stop", "requests", "input", "cached", "output", "cost",
                "ms", "warm", "schema_changes", "mode", "rule_match", "first_complete", "recovery",
                "discoveries", "loaded", "unrelated", "redundant", "effective_ms", "invalid_calls"]
        writer = csv.DictWriter(stream, cols, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow({**r, **r["checks"], **r["tokens"], **r["diagnostics"]})
    pack(root)
    print(root, report["counts"], "pending", len(pending), "invalid", len(invalid),
          "missing_cost", len(missing), "limits", report["limits"], "pause", budget.get("pause"))
    return 2 if pending or invalid or missing or budget.get("interrupted_jobs") or budget.get("unknown") else 0

