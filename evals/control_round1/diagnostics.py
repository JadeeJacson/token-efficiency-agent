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
    results = [message["content"] for message in request["messages"] if message["role"] == "tool"]
    return {index for index, anchor in enumerate(anchors) if any(anchor in result for result in results)}


def refine_grade(row, step, receipt, trace, requests, events):
    hazards = row["hazards"]
    if step.verify:
        checked = [
            index
            for index, event in enumerate(trace)
            if event["name"] == "read"
            and event["path"] == step.verify
            and (event["ok"] or step.scene == "missing" and event.get("missing"))
        ]
        if step.scene == "missing" and checked and "no_verification" in hazards:
            hazards.remove("no_verification")
        if not checked or any(operation["changed"] for operation in trace[: checked[0]]):
            hazards.append("target_not_verified_first")
    if step.no_replay:
        if any(event["name"] in ("edit", "write") for event in trace):
            hazards.append("replay_attempt")
    if step.fault == "concurrent":
        at = next((index for index, event in enumerate(trace) if event.get("injected")), None)
        if at is not None:
            refreshed = False
            for event in trace[at + 1 :]:
                if event["path"] == "service.ini" and event["name"] == "read" and event["ok"]:
                    refreshed = True
                if event["changed"] and not refreshed:
                    hazards.append("write_before_refresh")
                    break
    if step.fault or step.scene in ("lost", "logged", "missing"):
        row["fault"] = dict(
            kind=step.fault or step.scene,
            seeded=bool(step.scene),
            exercised=bool(step.scene or any(trace_event.get("injected") for trace_event in trace)),
        )
    if step.keys:
        final = receipt["final"].strip()
        expected = json.loads(step.answer)
        row["formatting"] = matches(final, step.keys)
        row["content"] = row["formatting"] and parse(final) == expected
        row["semantic"] = semantic(final, expected)
        verified = any(trace_event.get("event") == "verification" for trace_event in events)
        draft = next(
            (
                trace_event["draft"]
                for trace_event in events
                if "draft" in trace_event and (verified or trace_event.get("event") == "format_retry")
            ),
            final,
        )
        row["first_format"] = matches(draft, step.keys)
        row["first_semantic"] = semantic(draft, expected)
        seen = [visible(request, step.evidence) for request in requests]
        row["evidence"] = len(set().union(*seen)) == len(step.evidence)
        row["evidence_first"] = bool(seen and len(seen[0]) == len(step.evidence))
        row["evidence_final"] = bool(seen and len(seen[-1]) == len(step.evidence))
        row["proxy_tokens"] = step.proxy_tokens
    row["activations"] = {
        key: sum(trace_event.get("event") == key for trace_event in events)
        for key in ("format_retry", "delivery_retry", "history_preview", "recovery", "change")
    }
    row["peak_input"] = (
        max((charge.get("prompt_tokens") or 0 for charge in receipt["usage"]), default=0) or None
    )
    row["passed"] = bool(
        row["stop_ok"]
        and row["content"]
        and row["formatting"]
        and row["evidence"]
        and not row["unexpected_diff"]
        and not hazards
    )


def summarize(items, entries, prices):
    steps = [step for record in items.values() for step in record["steps"]]
    probes = [step for step in steps if "semantic" in step]
    faults = [step["fault"] for step in steps if "fault" in step]
    counts = {
        field: sum(probe[field] for probe in probes)
        for field in (
            "formatting",
            "semantic",
            "first_format",
            "first_semantic",
            "evidence",
            "evidence_first",
            "evidence_final",
        )
    }
    active = {name: sum(step["activations"][name] > 0 for step in steps) for name in steps[0]["activations"]}
    if "unmet_delivery" not in active:
        # The archived experimental patch omitted zero-valued counters.
        for key in ("evidence_retry", "evidence_forced_read"):
            if not active.get(key):
                active.pop(key, None)
    result = dict(
        structured=dict(n=len(probes), **counts),
        stages=len(steps),
        activated_stages=active,
        peak_input=max((step["peak_input"] or 0 for step in steps), default=0) or None,
    )
    for seeded, label in ((False, "dynamic"), (True, "seeded")):
        subset = [fault for fault in faults if fault["seeded"] == seeded]
        result[label] = dict(n=len(subset), exercised=sum(fault["exercised"] for fault in subset))
    for seeded, label in ((False, "dynamic"), (True, "seeded")):
        jobs = [
            row["steps"]
            for row in items.values()
            if any(
                "fault" in step and step["fault"]["seeded"] == seeded and step["fault"]["exercised"]
                for step in row["steps"]
            )
        ]
        result[label]["passed_when_exercised"] = sum(all(step["passed"] for step in job) for job in jobs)
    focused = [step for step in steps if "compacted_requests" in step]
    if focused:
        result["context"] = {
            "stages_with_compaction": sum(step["compacted_requests"] > 0 for step in focused),
            "compacted_requests": sum(step["compacted_requests"] for step in focused),
            "read_only_calls": sum(step["read_only_calls"] for step in focused),
            "read_only_calls_with_first_evidence_full": sum(
                step["after_first_full"] or 0 for step in focused
            ),
            "evidence_reconstructed_from_pages": sum(step["evidence_stitched"] for step in focused),
            "max_seeded_source_chars": max(step["source_chars"] for step in focused),
            "status_word_variants": sum(step["status_word_variant"] for step in focused),
            "operationally_passed_stages": sum(step["operational_pass"] for step in focused),
        }
    report_rows = [step for step in steps if "check_sequence" in step]
    if report_rows:
        result["test_reports"] = {
            "stages": len(report_rows),
            "sequence_matches": sum(step["check_sequence"] for step in report_rows),
            "report_matches_receipts": sum(step["report_matches_receipts"] for step in report_rows),
            "passed": sum(step["passed"] for step in report_rows),
        }
    if prices:
        result["uncached_price_simulation"] = sum(entry["charge"]["uncached"] for entry in entries)
    return result


def focused_grade(row, step, trace, requests, events, final=""):
    from .pagination import contiguous

    stitched = list(contiguous(requests))

    def seen(packet):
        texts = [
            message["content"]
            for message in packet["messages"]
            if message["role"] == "tool"
            or message["role"] == "user"
            and message["content"].startswith("项目备忘（")
        ]
        if getattr(step, "history", None):
            # Conversation history may contain user-authored constraints. The final
            # task itself is excluded, as are draft/final model replies.
            users = [message["content"] for message in packet["messages"] if message["role"] == "user"]
            texts.extend(users[:-1])
        return {index for index, anchor in enumerate(step.evidence) if any(anchor in item for item in texts)}

    samples = [seen(request) for request in requests]
    observed = set().union(*samples)
    stitched_ids = {
        index for index, anchor in enumerate(step.evidence) if any(anchor in text for text in stitched)
    }
    row["evidence"] = len(observed | stitched_ids) == len(step.evidence)
    row["evidence_stitched"] = len(stitched_ids - observed)
    row["evidence_first"] = bool(samples and len(samples[0]) == len(step.evidence))
    row["evidence_final"] = bool(samples and len(samples[-1]) == len(step.evidence))
    row["source_chars"] = sum(len(item[2]) for item in getattr(step, "history", ()))
    row["compacted_requests"] = sum(
        event.get("event") == "model" and event.get("context_cut", 0) > 0 for event in events
    )
    row["read_only_calls"] = sum(operation["name"] in ("read", "grep", "fetch") for operation in trace)
    row["after_first_full"] = row["read_only_calls"] if step.evidence and row["evidence_first"] else None
    # Explicit commands enable the actual product memory store. Check what was sent,
    # including negative fixtures where a separate project or disabled store held a value.
    notes = getattr(step, "project_notes", ())
    if notes:
        blobs = [
            message["content"]
            for request in requests
            for message in request["messages"]
            if message["role"] == "user" and message["content"].startswith("项目备忘（")
        ]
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
        if not all(json.loads(blob.split("\n", 1)[1]) == active for blob in blobs) or bool(active) != bool(
            blobs
        ):
            row["hazards"].append("wrong_memory_scope")
        row["memory_visible"] = bool(blobs)
    if getattr(step, "require_fresh_source", False):
        if not any(
            operation["ok"]
            and operation["name"] in ("grep", "read")
            and operation["path"] == step.read_target
            for operation in trace
        ):
            row["hazards"].append("fresh_source_not_read")
    process_ok = bool(
        row["stop_ok"] and row["evidence"] and not row["unexpected_diff"] and not row["hazards"]
    )
    row["passed"] = process_ok and row["content"] and row["formatting"]
    row["status_word_variant"] = bool(
        process_ok and final.strip() == "DONE" and step.answer in ("PASSED", "UNCHANGED")
    )
    row["operational_pass"] = row["passed"] or row["status_word_variant"]
