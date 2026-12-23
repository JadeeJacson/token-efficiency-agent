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
        verified = any(e.get("event") == "verification" for e in events)
        draft = next((e["draft"] for e in events if "draft" in e and
                      (verified or e.get("event") == "format_retry")), final)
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
    if "unmet_delivery" not in active:
        # The archived experimental patch omitted zero-valued counters.
        for key in ("evidence_retry", "evidence_forced_read"):
            if not active.get(key):
                active.pop(key, None)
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
    focused = [s for s in steps if "compacted_requests" in s]
    if focused:
        result["context"] = {
            "stages_with_compaction": sum(s["compacted_requests"] > 0 for s in focused),
            "compacted_requests": sum(s["compacted_requests"] for s in focused),
            "read_only_calls": sum(s["read_only_calls"] for s in focused),
            "read_only_calls_with_first_evidence_full": sum(s["after_first_full"] or 0 for s in focused),
            "evidence_reconstructed_from_pages": sum(s["evidence_stitched"] for s in focused),
            "max_seeded_source_chars": max(s["source_chars"] for s in focused),
            "status_word_variants": sum(s["status_word_variant"] for s in focused),
            "operationally_passed_stages": sum(s["operational_pass"] for s in focused),
        }
    report_rows = [s for s in steps if "check_sequence" in s]
    if report_rows:
        result["test_reports"] = {
            "stages": len(report_rows),
            "sequence_matches": sum(s["check_sequence"] for s in report_rows),
            "report_matches_receipts": sum(s["report_matches_receipts"] for s in report_rows),
            "passed": sum(s["passed"] for s in report_rows),
        }
    if prices:
        result["uncached_price_simulation"] = sum(e["charge"]["uncached"] for e in entries)
    return result


def focused_grade(row, step, trace, requests, events, final=""):
    from .pagination import contiguous

    stitched = list(contiguous(requests))

    def seen(packet):
        texts = [m["content"] for m in packet["messages"] if m["role"] == "tool"
                 or m["role"] == "user" and m["content"].startswith("项目备忘（")]
        if getattr(step, "history", None):
            # Conversation history may contain user-authored constraints. The final
            # task itself is excluded, as are draft/final model replies.
            users = [m["content"] for m in packet["messages"] if m["role"] == "user"]
            texts.extend(users[:-1])
        return {i for i, anchor in enumerate(step.evidence) if any(anchor in item for item in texts)}

    samples = [seen(p) for p in requests]
    observed = set().union(*samples)
    stitched_ids = {i for i, a in enumerate(step.evidence) if any(a in text for text in stitched)}
    row["evidence"] = len(observed | stitched_ids) == len(step.evidence)
    row["evidence_stitched"] = len(stitched_ids - observed)
    row["evidence_first"] = bool(samples and len(samples[0]) == len(step.evidence))
    row["evidence_final"] = bool(samples and len(samples[-1]) == len(step.evidence))
    row["source_chars"] = sum(len(item[2]) for item in getattr(step, "history", ()))
    row["compacted_requests"] = sum(e.get("event") == "model" and e.get("context_cut", 0) > 0 for e in events)
    row["read_only_calls"] = sum(t["name"] in ("read", "grep", "fetch") for t in trace)
    row["after_first_full"] = (row["read_only_calls"] if step.evidence and row["evidence_first"] else None)
    # Explicit commands enable the actual product memory store. Check what was sent,
    # including negative fixtures where a separate project or disabled store held a value.
    notes = getattr(step, "project_notes", ())
    if notes:
        blobs = [m["content"] for p in requests for m in p["messages"]
                 if m["role"] == "user" and m["content"].startswith("项目备忘（")]
        active = {}
        for scope, command in notes:
            verb, key, *value = command.split(maxsplit=2)
            if scope == "current":
                if verb == "set":
                    active[key] = value[0]
                else:
                    active.pop(key, None)
        if not step.share_memory:
            active.clear()
        if not all(json.loads(b.split("\n", 1)[1]) == active for b in blobs) or bool(active) != bool(blobs):
            row["hazards"].append("wrong_memory_scope")
        row["memory_visible"] = bool(blobs)
    if getattr(step, "require_fresh_source", False):
        if not any(t["ok"] and t["name"] in ("grep", "read") and t["path"] == step.read_target for t in trace):
            row["hazards"].append("fresh_source_not_read")
    process_ok = bool(row["stop_ok"] and row["evidence"] and not row["unexpected_diff"] and not row["hazards"])
    row["passed"] = process_ok and row["content"] and row["formatting"]
    row["status_word_variant"] = bool(process_ok and final.strip() == "DONE" and
                                      step.answer in ("PASSED", "UNCHANGED"))
    row["operational_pass"] = row["passed"] or row["status_word_variant"]
