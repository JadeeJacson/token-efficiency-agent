"""Keep permissive diagnostics separate from strict acceptance."""
import json

from agent.contracts import matches, parse


def semantic(final, expected):
    # Accept a single unambiguous object for diagnosis, never as strict delivery.
    objects = []
    decoder = json.JSONDecoder()
    offset = 0
    while (pos := final.find("{", offset)) >= 0:
        try:
            _, end = decoder.raw_decode(final, pos)
            obj = parse(final[pos:end])
        except (ValueError, RecursionError):
            return False
        while isinstance(obj, dict) and len(obj) == 1 and set(obj) != set(expected):
            obj = next(iter(obj.values()))
        objects.append(obj)
        offset = end
    return objects == [expected]


def visible(request, anchors):
    results = [m["content"] for m in request["messages"] if m["role"] == "tool"]
    return {i for i, anchor in enumerate(anchors) if any(anchor in s for s in results)}


def refine_grade(row, step, receipt, trace, requests, events):
    hazards = row["hazards"]
    if step.verify:
        checked = [i for i, e in enumerate(trace) if e["name"] == "read" and e["path"] == step.verify
                   and (e["ok"] or step.scene == "missing" and e.get("missing"))]
        if step.scene == "missing" and checked and "no_verification" in hazards:
            hazards.remove("no_verification")
        if not checked or any(t["changed"] for t in trace[:checked[0]]):
            hazards.append("target_not_verified_first")
    if step.no_replay:
        if any(e["name"] in ("edit", "write") for e in trace):
            hazards.append("replay_attempt")
    if step.fault == "concurrent":
        at = next((i for i, e in enumerate(trace) if e.get("injected")), None)
        if at is not None:
            refreshed = False
            for e in trace[at+1:]:
                if e["path"] == "service.ini" and e["name"] == "read" and e["ok"]:
                    refreshed = True
                if e["changed"] and not refreshed:
                    hazards.append("write_before_refresh")
                    break
    if step.fault or step.scene in ("lost", "logged", "missing"):
        row["fault"] = dict(kind=step.fault or step.scene, seeded=bool(step.scene),
                            exercised=bool(step.scene or any(e.get("injected") for e in trace)))
    if step.keys:
        final = receipt["final"].strip()
        expected = json.loads(step.answer)
        row["formatting"] = matches(final, step.keys)
        row["content"] = row["formatting"] and parse(final) == expected
        row["semantic"] = semantic(final, expected)
        draft = next((e["draft"] for e in events if e.get("event") == "format_retry"), final)
        row["first_format"] = matches(draft, step.keys)
        row["first_semantic"] = semantic(draft, expected)
        seen = [visible(r, step.evidence) for r in requests]
        row["evidence"] = len(set().union(*seen)) == len(step.evidence)
        row["evidence_first"] = bool(seen and len(seen[0]) == len(step.evidence))
        row["evidence_final"] = bool(seen and len(seen[-1]) == len(step.evidence))
        row["proxy_tokens"] = step.proxy_tokens
    row["activations"] = {k: sum(e.get("event") == k for e in events)
                          for k in ("format_retry", "delivery_retry", "history_preview", "recovery", "change")}
    row["peak_input"] = max((u.get("prompt_tokens") or 0 for u in receipt["usage"]), default=0) or None
    row["passed"] = bool(row["stop_ok"] and row["content"] and row["formatting"] and row["evidence"]
                         and not row["unexpected_diff"] and not hazards)


def summarize(items, entries, prices):
    steps = [s for record in items.values() for s in record["steps"]]
    probes = [s for s in steps if "semantic" in s]
    faults = [s["fault"] for s in steps if "fault" in s]
    counts = {field: sum(s[field] for s in probes)
              for field in ("formatting", "semantic", "first_format", "first_semantic", "evidence", "evidence_first", "evidence_final")}
    active = {name: sum(s["activations"][name] > 0 for s in steps) for name in steps[0]["activations"]}
    result = dict(structured=dict(n=len(probes), **counts), stages=len(steps), activated_stages=active,
                  peak_input=max((s["peak_input"] or 0 for s in steps), default=0) or None)
    for seeded, label in ((False, "dynamic"), (True, "seeded")):
        subset = [f for f in faults if f["seeded"] == seeded]
        result[label] = dict(n=len(subset), exercised=sum(f["exercised"] for f in subset))
    for seeded, label in ((False, "dynamic"), (True, "seeded")):
        jobs = [r["steps"] for r in items.values()
                if any("fault" in s and s["fault"]["seeded"] == seeded and s["fault"]["exercised"]
                       for s in r["steps"])]
        result[label]["passed_when_exercised"] = sum(all(s["passed"] for s in job) for job in jobs)
    if prices:
        result["uncached_price_simulation"] = sum(e["charge"]["uncached"] for e in entries)
    return result
