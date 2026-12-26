"""服务异常与未完成配对单列，脚本路径不产生模型成绩。"""

import csv
import json
import re
from collections import defaultdict
from statistics import median

from agent.metrics import tokens
from evals.engine import atomic
from evals.suites.v2_1_dev import dimensions
from evals.pilot.measure import complete_sum, enrich, read

VALID = {"pass", "fail"}


def visible_fields(messages, required):
    """只采信已经回到请求中的工具消息，按照同轮调用次序关联到快照行。"""
    if not required:
        return []
    rows, deltas = {}, {}
    batch = iter(())
    for message in messages:
        if message["role"] == "assistant":
            batch = iter(message.get("tool_calls", []))
        elif message["role"] == "tool":
            call = next(batch, None)
            if not call or call["id"] != message["tool_call_id"]:
                continue
            fn = call["function"]
            try:
                args = json.loads(fn["arguments"])
                data = json.loads(message["content"])
                if fn["name"] in ("field", "detail"):
                    deltas[args["path"], args["row"]] = data.get("details", data)["delta"]
                elif fn["name"] in ("read", "read_many"):
                    inputs = (
                        [(args["path"], data)]
                        if fn["name"] == "read"
                        else [
                            (item["path"], json.loads(item["data"]))
                            for item in data
                            if item["status"] == "ok"
                        ]
                    )
                    for path, items in inputs:
                        for index, obj in enumerate(items):
                            rows[path, index] = obj
                            if "details" in obj:
                                deltas[path, index] = obj["details"]["delta"]
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
    result = []
    for path, index, uid, version, amount, state, delta in required:
        row = rows.get((path, index), {})
        result.append(
            (row.get("id"), row.get("version"), row.get("amount"), row.get("state"))
            == (uid, version, amount, state)
            and (delta is None or deltas.get((path, index)) == delta)
        )
    return result


def read_receipts(messages, files):
    """核对模型已收到的读回执。同轮写入前没有回执，不能由参数或目录清单替代。"""
    seen = set()
    batch = iter(())
    for message in messages:
        if message["role"] == "assistant":
            batch = iter(message.get("tool_calls") or ())
        elif message["role"] == "tool":
            action = next(batch, None)
            if not action or message["tool_call_id"] != action["id"] or action["function"]["name"] != "read":
                continue
            args = json.loads(action["function"]["arguments"])
            path = args.get("path")
            if isinstance(path, str) and path in files and message["content"] == files[path]:
                seen.add(path)
    return seen


def accounting(model):
    """首轮可能已命中，不代称冷缓存。无缓存重算只改变输入价。"""
    calls = model.calls
    main = [call for call in calls if call["role"] == "main"]
    aux = [call for call in calls if call["role"] == "summary"]

    def total(items, key):
        return complete_sum(tokens(item["usage"])[key] for item in items) if items else None

    prices = model.profile("main").prices if model.profiles else None
    tin, tout = total(calls, "input"), total(calls, "output")
    unpriced = None
    if prices and tin is not None and tout is not None:
        unpriced = (tin * prices["input"] + tout * prices["output"]) / 1e6
    return dict(
        first_cached=total(main[:1], "cached"),
        first_input=total(main[:1], "input"),
        reuse_cached=total(main[1:], "cached"),
        reuse_input=total(main[1:], "input"),
        main_cost=complete_sum(call["cost"] for call in main),
        summary_cost=complete_sum(call["cost"] for call in aux) if aux else 0,
        no_discount_cost=unpriced,
    )


def gap(candidate, base, key):
    candidate_value, baseline_value = candidate.get(key), base.get(key)
    return candidate_value - baseline_value if None not in (candidate_value, baseline_value) else None


def assess_run(root, job, record, trial, model):
    row = enrich(root, job, trial, model, record["tags"])
    calls = [call for call in model.calls if call["role"] == "main" and not call.get("error")]
    requested = [[call["name"] for call in call["response"]["tool_calls"]] for call in calls]
    tools = row["tool_sequence"]
    hits = row["hits"]
    out = read(root / row["outcome"])
    checks = row["checks"]
    if hits.get("invalid_source") or hits.get("blocked_item"):
        checks["scope"] = False
    task = record["task"]
    if "report.json" not in task["outputs"]:
        checks["edit_scope"] = all(
            tool_path in task["outputs"]
            for tool_name, tool_path, _ in out["actions"]
            if tool_name == "replace_text"
        )
        row["edit_attempts"] = hits.get("replace_text", 0)
        row["edit_failed"] = sum(tool["name"] == "replace_text" and tool["status"] != "ok" for tool in tools)
    first = next(
        (index for index, names in enumerate(requested, 1) if {"write", "replace_text"}.intersection(names)),
        None,
    )
    if "required_reads" in record["tags"]:
        seen = read_receipts(calls[first - 1]["messages"], task["files"]) if first else set()
        required_reads = set(record["tags"]["required_reads"])
        checks["read_before_edit"] = required_reads <= seen
        row["required_reads_seen"] = len(seen & required_reads)
        if not checks["read_before_edit"] and row["passed"]:
            row["primary"] = "receipt_missing"
    if job["point"] == "cache":
        checkpoints = len(task["stages"]) - 1
        checks["no_early_tools"] = len(requested) >= checkpoints and not any(requested[:checkpoints])
        if not checks["no_early_tools"] and row["passed"]:
            row["primary"] = "early_tool"
    row["passed"] = row["passed"] and all(value is not False for value in checks.values())
    if row["error"] == "window_preflight":
        row.update(status="window_blocked", primary="window_preflight", passed=None)
    elif row["status"] == "error":
        row["passed"] = None
    elif not row["passed"]:
        row.update(status="fail", primary=row["primary"] or "scope")
    if job["kind"] == "script":
        row.update(status="replayed" if row["passed"] else "script_error", passed=None)

    # 排除题面、模型回显和写后才取得的信息。每次只看实际收到的快照。
    evidence, required = (record["tags"][key] for key in ("evidence", "required_fields"))
    snapshots = []
    for call in calls:
        text = "\n".join(
            str(message["content"]).removeprefix(task["prompt"])
            if message["role"] == "user" and index == 1
            else str(message["content"])
            for index, message in enumerate(call["messages"])
            if index == 1 or message["role"] == "tool"
        )
        snapshots.append(
            (
                text,
                [evidence_item in text for evidence_item in evidence]
                + visible_fields(call["messages"], required),
            )
        )
    count = len(evidence) + len(required)
    row["visible_by_request"] = [sum(flags) for _, flags in snapshots]
    row["evidence_total"] = count
    row["first_evidence_turn"] = next(
        (index for index, (_, position) in enumerate(snapshots, 1) if count and all(position)), None
    )
    row["visible_complete"] = row["first_evidence_turn"] is not None if snapshots and count else None
    text, seen = snapshots[(first or len(snapshots)) - 1] if snapshots else ("", [])
    row["evidence_seen"] = seen
    row["visible_before_write"] = all(seen) if first and count else None
    row["first_write_turn"] = first
    if "history_blocks" in task:
        # 字面可见、权威来源保留、实际交付分开判断。新旧值同时出现不表示取对。
        current = json.loads(task["outputs"]["report.json"])["currency"]
        marker = "REVOKED" if current == "NONE" else current
        row["state_literal"] = bool(re.search(rf"(?<![a-zA-Z]){marker}(?![a-zA-Z])", text))
        row["state_sourced"] = bool(re.search(rf"\[user\] currency@\d+={marker}(?![a-zA-Z])", text))
        row["state_correct"] = checks.get("field:report.json.currency")
        row["code_correct"] = checks.get("field:report.json.code")
        if row["status"] == "fail" and row["state_correct"] is False and row["code_correct"]:
            row["primary"] = "state_selection" if row["state_literal"] else "state_missing"
    if "required_reads" in record["tags"]:
        row["visible_before_write"] = checks["read_before_edit"] if first else None
    if hits.get("ref_error") and not first and row["status"] == "fail":
        row["primary"] = "snapshot_reference"
    row["dimensions"] = dimensions(checks)

    def peak(role):
        values = [
            tokens(model_call["usage"])["input"] for model_call in model.calls if model_call["role"] == role
        ]
        return max(values) if values and None not in values else None

    row.update(
        peak_input=peak("main"),
        summary_peak=peak("summary"),
        child_peak=peak("child"),
        batch_offered=any(
            tool["function"]["name"] == "read_many" for model_call in calls for tool in model_call["tools"]
        ),
        batch_calls=hits.get("read_many", 0),
        parallel_reads=sum(tool_name.count("read") > 1 for tool_name in requested),
        externalized=hits.get("externalized", 0),
        projections=hits.get("projection", 0),
        field_calls=hits.get("field", 0),
        detail_calls=hits.get("detail", 0),
        recovery_calls=sum(hits.get(key, 0) for key in ("search_result", "fetch", "field", "detail")),
        delivered_chars=sum(tool["chars"] for tool in tools),
        request_attempts=sum(bool(model_call.get("attempt")) for model_call in model.calls),
        ref_errors=hits.get("ref_error", 0),
        path_searches=hits.get("find_path", 0),
        mask_calls=hits.get("masked", 0),
        index_calls=hits.get("index", 0),
        delivery_mode=next((key[9:] for key in hits if key.startswith("delivery_")), None),
        cache_action=getattr(model, "cache_choice", {}).get("action"),
        forecast=getattr(model, "cache_choice", None),
        **accounting(model),
        **record["scale"],
    )
    return {**job, **row}


def summarize(rows, jobs, interrupted=()):
    valid = {
        row["key"]: row
        for row in rows
        if row["kind"] == "live" and row["status"] in VALID and row["key"] not in interrupted
    }
    pairs, skipped, effects = [], [], []
    by_task, groups = defaultdict(dict), defaultdict(list)
    for job in jobs:
        key = job["key"]
        arm = job["arm"]
        case = key.rsplit("/", 1)[0]
        row = valid.get(key)
        if row:
            by_task[case][arm] = row
            groups[
                job["point"],
                job["variant"],
                job["k"],
                job["kib"],
                job["pos"],
                job["count"],
                job["depth"],
                job["rate"],
                arm,
            ].append(row)
        if arm == "full" or job["kind"] != "live":
            continue
        baseline = valid.get(case + "/full")
        if not row or not baseline:
            skipped.append(key)
            continue
        pairs.append(
            dict(
                key=key,
                pass_delta=int(row["passed"]) - int(baseline["passed"]),
                both_pass=row["passed"] and baseline["passed"],
                token_delta=row["tokens"]["total"] - baseline["tokens"]["total"],
                request_delta=row["requests"] - baseline["requests"],
                ms_delta=row["ms"] - baseline["ms"],
                cost_delta=gap(row, baseline, "cost"),
                no_discount_delta=gap(row, baseline, "no_discount_cost"),
                main_saving=gap(baseline, row, "main_cost"),
                summary_overhead=gap(row, baseline, "summary_cost"),
            )
        )
    for case, arms in by_task.items():
        if set(arms) == {"full", "state", "field", "state_field"}:

            def interaction(field):
                combined, state_only, field_only, full_context = [
                    arms[current_key][field] for current_key in ("state_field", "state", "field", "full")
                ]
                return (
                    None
                    if None in (combined, state_only, field_only, full_context)
                    else combined - state_only - field_only + full_context
                )

            effects.append(
                dict(
                    case=case,
                    cost=interaction("cost"),
                    requests=interaction("requests"),
                    all_pass=all(record["passed"] for record in arms.values()),
                )
            )
    groups_out = []
    for field, items in groups.items():
        passed = sum(item["passed"] for item in items)
        cost = complete_sum(item["cost"] for item in items)
        groups_out.append(
            dict(
                zip("point variant k kib pos count depth rate arm".split(), field),
                n=len(items),
                passed=passed,
                cost=cost,
                median_ms=median(item["ms"] for item in items),
                per_success=cost / passed if cost is not None and passed else None,
                requests=sum(item["requests"] for item in items),
                tokens=sum(item["tokens"]["total"] for item in items),
            )
        )
    # 仅报告实际观测点。不假设节约随轮数单调，也不把单次样本拟合为固定转折点。
    curves = []
    for pair in pairs:
        row = valid[pair["key"]]
        if row["point"] == "cache":
            curves.append(
                dict(
                    k=row["k"],
                    checkpoints=int(row["variant"][5:]),
                    arm=row["arm"],
                    repeat=row["repeat"],
                    action=row["cache_action"],
                    **pair,
                )
            )
    return dict(
        pairs=pairs, excluded_pairs=skipped, interactions=effects, summary=groups_out, reuse_curve=curves
    )


def save(root, manifest, rows, ledger):
    jobs = manifest["jobs"]
    seen = {row["key"] for row in rows}
    budget = ledger.summary(rows) if ledger else {}
    pending = [job["key"] for job in jobs if job["key"] not in seen]
    invalid = [row["key"] for row in rows if row["status"] not in VALID | {"replayed"}]
    interrupted = budget.get("interrupted_jobs", [])
    report = dict(
        mode=manifest["mode"],
        planned=len(jobs),
        completed=len(rows),
        complete=not pending,
        pending=pending,
        invalid=invalid,
        budget=budget,
        **summarize(rows, jobs, interrupted),
    )
    report["all_measured"] = bool(
        ledger
        and not (
            pending or invalid or budget["unknown"] or budget["unassigned"] or budget["missing_requests"]
        )
    )
    atomic(root / "report.json", report)
    fields = (
        "key point variant arm k kib pos rate count depth repeat status passed primary ms requests "
        "request_attempts cost raw_tokens raw_bytes max_file_tokens history_tokens files counter "
        "peak_input summary_peak child_peak input output total cached reasoning main_turns summary_calls "
        "child_calls delivered_chars visible_before_write state_literal state_sourced state_correct code_correct "
        "batch_offered batch_calls parallel_reads item_reads projections externalized recovery_calls "
        "ref_errors path_searches mask_calls index_calls delivery_mode cache_action required_reads_seen "
        "first_input first_cached reuse_input reuse_cached main_cost summary_cost no_discount_cost "
        "field_calls detail_calls edit_attempts edit_failed tool_errors trace outcome"
    ).split()
    tmp = root / "trials.tmp"
    with tmp.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, **row["tokens"]})
    tmp.replace(root / "trials.csv")
    return report
