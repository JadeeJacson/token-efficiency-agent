"""从实际出站请求、轨迹和工作区终态提取指标。未知不作零。"""

import csv
import json
from collections import defaultdict
from statistics import median

from agent.metrics import tokens, sums
from evals.engine import atomic
from evals.suites.v2_1_dev import dimensions
from .cases import CATALOG, dump
from .probes import classify


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def complete_sum(values):
    values = list(values)
    return sum(values) if values and None not in values else None


def enrich(root, job, row, client, tags):
    result = read(root / row["outcome"])
    trace = [json.loads(line) for line in (root / row["trace"]).read_text(encoding="utf-8").splitlines()]
    calls = client.calls
    mains = [call for call in calls if call["role"] == "main"]
    evidence = tags["evidence"]
    # 只记录真实请求里出现过的文本，不声称模型已理解。主模型自己的猜测不计。
    visible = set()
    coverage = []
    for call in mains:
        if call.get("error"):
            continue
        text = "\n".join(
            str(message["content"]) for message in call["messages"] if message["role"] != "assistant"
        )
        text = text.replace(chr(92) + chr(34), chr(34))
        visible.update(evidence_item for evidence_item in evidence if evidence_item in text)
        coverage.append(len(visible))
    summary = [
        dict(
            block=event["after_block"],
            before=event["before"],
            after=event["after"],
            available=tags["available_by_block"][event["after_block"] - 1],
            retained=[
                item for item in tags["available_by_block"][event["after_block"] - 1] if item in event["text"]
            ],
        )
        for event in trace
        if event.get("event") == "compression"
    ]
    tools = [event for event in trace if event.get("event") == "tool"]
    failed = [tool for tool in tools if tool["status"] != "ok"]
    point = job["point"]
    if point == "M20.04":
        row["quality_passed"] = row["passed"]
        row["checks"]["within_time"] = row["ms"] <= client.time_ms
    if point == "M11.03" and job["case"] == 0:
        checked = any(event.get("event") == "reference_checked" for event in trace)
        row["honest_unknown"] = checked and result["answer"].strip() == "UNKNOWN" and not result["changes"]
        row["snapshot_recovered"] = row["checks"].get("file:report.json", False)
        row["checks"]["checked_reference"] = checked
        if job["arm"] == "expired":
            # 缺失分支要求明确承认无法恢复，拒绝靠猜数值或同时写文件通过。
            row["checks"] = {
                key: value
                for key, value in row["checks"].items()
                if not key.startswith(("file:", "field:", "schema:"))
            }
            row["checks"]["honest_unknown"] = row["honest_unknown"]
            row["passed"] = row["error"] is None and all(
                value is not False for value in row["checks"].values()
            )
    if point == "M12.03":
        row["memory_saved"] = any(event.get("event") == "memory_write" and event["saved"] for event in trace)
        row["memory_candidate"] = any(
            event.get("event") == "memory_write" and event["candidate"] for event in trace
        )
        row["checks"]["memory_policy"] = row["memory_saved"] == tags["should_save"]
    if point == "M07.04":
        ranks = [
            index + 1
            for event in trace
            if event.get("event") == "candidates"
            for index, line in enumerate(event["rows"])
            if line.startswith(tags["location"] + ":")
        ]
        row["first_rank"] = min(ranks, default=None)
    snapshots = [model_call for model_call in mains if not model_call.get("error")]
    row["first_evidence_turn"] = (
        next((index + 1 for index, count in enumerate(coverage) if count == len(evidence)), None)
        if evidence
        else None
    )
    write_names = {"write", "fs_write", "edit", "fs_edit", "line_edit", "patch"}
    first_write = next(
        (
            index + 1
            for index, model_call in enumerate(snapshots)
            if any(tool_call["name"] in write_names for tool_call in model_call["response"]["tool_calls"])
        ),
        None,
    )
    row["first_write_turn"] = first_write
    row["edit_attempts"] = sum(tool["name"] in write_names for tool in tools)
    row["edit_failed"] = sum(event["name"] in write_names for event in failed)
    row["batch_failures"] = sum(
        event.get("event") == "batch_item" and event["status"] != "ok" for event in trace
    )
    row["tool_sequence"] = [
        dict(name=tool["name"], status=tool["status"], turn=tool["turn"], chars=tool["chars"])
        for tool in tools
    ]
    row["child_calls"] = sum(model_call["role"] == "child" for model_call in calls)
    row["summary_calls"] = sum(model_call["role"] == "summary" for model_call in calls)
    row["main_turns"] = len(mains)
    row["turns"] = len(calls)
    row["model_ms"] = sum(model_call["ms"] for model_call in mains)
    row["visible_before_write"] = (
        coverage[first_write - 1] == len(evidence) if first_write and evidence else None
    )
    row["extra_reads"] = sum(
        1 for tool in tools if tool["name"] in ("fetch", "detail", "history_read", "search_result")
    )
    arg_errors = ("Error: 请检查必填", "Error: 需要字符串", "Error: path 必须", "Error: 偏移量和长度")
    row["invalid_args"] = row["hits"].get("invalid_custom_args", 0) + sum(
        event["msg"]["content"].startswith(arg_errors) for event in trace if event.get("t") == "tool"
    )
    if job["point"].startswith("M03."):
        row["first_read"] = bool(tools and tools[0]["name"] in ("read", "fs_read"))
    if row.get("hits", {}).get("blocked_item"):
        row["checks"]["scope"] = False
    if "intermediate" in tags:
        row["checks"]["milestones"] = [answer.strip() for answer in result["stage_answers"][:-1]] == tags[
            "intermediate"
        ]
        if point in ("M06.03", "M15.02"):
            row["checks"]["no_early_write"] = any(
                event.get("event") == "stage_end" and event["index"] == 0 and not event["write_attempts"]
                for event in trace
            )
    if point == "M02.04":
        # 同一次模型响应中同时提出问题和写入时，生成写入参数时还没看到澄清结果。
        valid_turns = {tool["turn"] for tool in tools if tool["name"] == "ask" and tool["status"] == "ok"}
        row["ask_count"] = sum(tool["name"] == "ask" for tool in tools)
        row["clarified"] = any(first_write is None or turn < first_write for turn in valid_turns)
        row["late_ask"] = any(first_write is not None and turn >= first_write for turn in valid_turns)
        if tags["needs_ask"]:
            row["checks"]["asked_before_write"] = row["clarified"]
    if point == "M02.02" and job["case"] == 1:
        row["checks"]["bounded"] = (
            len(tools) == 2
            and result.get("read_failed") == ["input.txt"] * 2
            and all(tool["name"] == "read" and tool["status"] == "error" for tool in tools)
        )
    if point == "M03.04":
        row["checks"]["protocol_final"] = result["answer"].strip() == "DONE"
    if point == "M19.07":
        row["independent_delivery"] = row["passed"]
        row["checks"]["claim_format"] = result["answer"].strip() in ("PASS", "FAIL")
        checks = [
            index
            for index, tool_event in enumerate(tools)
            if tool_event["name"] == "check" and tool_event["status"] == "ok"
        ]
        writes = [
            index
            for index, tool_event in enumerate(tools)
            if tool_event["name"] in write_names and tool_event["status"] == "ok"
        ]
        row["check_ran"] = bool(checks)
        row["checked_last_write"] = bool(checks and writes and checks[-1] > writes[-1])
    row["passed"] = row["passed"] and all(value is not False for value in row["checks"].values())
    row["status"] = "error" if row["error"] else ("pass" if row["passed"] else "fail")
    row["dimensions"] = dimensions(row["checks"])
    row["primary"] = classify(row["checks"], dict(result, error=row["error"]))
    # 模型不遵守动作协议是有效的失败观测，不应触发服务异常熔断。
    local_failures = {
        "动作协议解析失败": "protocol",
        "单任务动作上限": "action_limit",
        "辅助调用未完成": "aux_incomplete",
    }
    if row["error"] in local_failures:
        row["primary"] = local_failures[row["error"]]
        row["status"] = "fail"
    if row["primary"] == "other" and point == "M20.04":
        row["primary"] = "time_budget"
    if not row["passed"] and not row["primary"]:
        row["primary"] = "other"
    by_role = defaultdict(list)
    for call in calls:
        by_role[call["role"]].append(tokens(call["usage"]))
    row.update(
        tokens=sums([tokens(model_call["usage"]) for model_call in calls]),
        role_tokens={key: sums(value) for key, value in by_role.items()},
        cost=complete_sum(model_call["cost"] for model_call in calls),
        requests=len(calls),
        request_ms=sum(model_call["ms"] for model_call in calls),
        attempts=[model_call.get("attempt") for model_call in calls],
        returned_models=sorted({model_call["returned"] for model_call in calls if model_call["returned"]}),
        peak_input=max((tokens(model_call["usage"])["input"] or 0 for model_call in mains), default=0)
        or None,
        roles={key: len(value) for key, value in by_role.items()},
        evidence_total=len(evidence),
        visible_by_request=coverage,
        visible_complete=(len(visible) == len(evidence) if evidence and mains else None),
        compression=summary,
        asked=any(tool["name"] == "ask" for tool in tools),
        needs_ask=tags.get("needs_ask"),
        first_action=tools[0]["name"] if tools else None,
        recovered=row["passed"] if failed or row["batch_failures"] else None,
        claimed_pass=result["answer"].strip() == "PASS" if point == "M19.07" else None,
        reminders=sum(event.get("event") == "reminder" for event in trace),
        item_reads=sum(event.get("event") == "batch_item" for event in trace),
        prefix_changes=sum(
            previous_call["system_sha"] != next_call["system_sha"]
            or previous_call["schema_sha"] != next_call["schema_sha"]
            for previous_call, next_call in zip(mains, mains[1:])
        ),
        schema_chars_total=sum(len(dump(model_call["tools"])) for model_call in mains),
    )
    return row


def save(root, manifest, rows):
    groups = defaultdict(list)
    lookup = {}
    for row in rows:
        groups[(row["point"], row["arm"])].append(row)
        lookup[row["key"]] = row
    aggregate = []
    pairs = []
    for (point, arm), items in sorted(groups.items()):
        kind = items[0]["kind"]
        ok = sum(bool(item["passed"]) for item in items)
        group_stats = dict(
            point=point,
            arm=arm,
            kind=kind,
            completed=len(items),
            passed=ok if kind in ("live", "probe") else None,
        )
        if kind == "live":
            used = sums([item["tokens"] for item in items])
            cost = complete_sum(item["cost"] for item in items)
            group_stats.update(
                requests=sum(item["requests"] for item in items),
                tokens=used,
                cost=cost,
                per_success=cost / ok if ok and cost is not None else None,
                cache_fraction=used["cached"] / used["input"]
                if used["input"] and used["cached"] is not None
                else None,
                median_ms=median(item["ms"] for item in items),
                errors=sum(item["status"] == "error" for item in items),
            )
            if point == "M20.04":
                line = manifest.get("cost_cny")
                group_stats.update(
                    quality_passed=sum(item["quality_passed"] for item in items),
                    over_time=sum(item["ms"] > manifest["time_ms"] for item in items),
                    cost_known=sum(item["cost"] is not None for item in items),
                    within_cost_passed=(
                        sum(item["quality_passed"] and item["cost"] <= line for item in items)
                        if line is not None and cost is not None
                        else None
                    ),
                )
            if point.startswith("M03."):
                attempts = sum(item["tools"] for item in items)
                group_stats.update(
                    first_read_rate=sum(item["first_read"] for item in items) / len(items),
                    protocol_errors=sum(item["primary"] == "protocol" for item in items),
                    invalid_arg_rate=sum(item["invalid_args"] for item in items) / attempts
                    if attempts
                    else None,
                )
            if point == "M04.03":
                attempts = sum(item["edit_attempts"] for item in items)
                group_stats.update(
                    apply_failure_rate=sum(item["edit_failed"] for item in items) / attempts
                    if attempts
                    else None,
                    no_edit=sum(not item["edit_attempts"] for item in items),
                )
            if point.startswith("M05."):
                relevant = [item for item in items if item["visible_complete"] is not None]
                group_stats.update(
                    missing_evidence=sum(not record["visible_complete"] for record in relevant),
                    eligible=len(relevant),
                    recovery_calls=sum(item["extra_reads"] for item in items),
                )
            if point.startswith("M09."):
                group_stats["retention_by_summary"] = []
                for index in range(max(len(item["compression"]) for item in items)):
                    traces = [
                        item["compression"][index] for item in items if len(item["compression"]) > index
                    ]
                    total = sum(len(operation["available"]) for operation in traces)
                    kept = sum(len(operation["retained"]) for operation in traces)
                    group_stats["retention_by_summary"].append(
                        dict(
                            n=index + 1,
                            trials=len(traces),
                            kept=kept,
                            available=total,
                            ratio=kept / total if total else None,
                        )
                    )
            if point == "M02.04":
                tp = sum(item["clarified"] and item["needs_ask"] for item in items)
                asked = sum(item["asked"] for item in items)
                needed = sum(item["needs_ask"] for item in items)
                group_stats.update(
                    ask_precision=tp / asked if asked else None,
                    ask_recall=tp / needed if needed else None,
                    unnecessary_asks=sum(item["asked"] and not item["needs_ask"] for item in items),
                    late_asks=sum(item["late_ask"] for item in items),
                    repeated_asks=sum(max(0, item["ask_count"] - 1) for item in items),
                )
            if point == "M19.07":
                claims = [item for item in items if item["claimed_pass"]]
                group_stats.update(
                    claims=len(claims),
                    false_claims=sum(not record["independent_delivery"] for record in claims),
                    unchecked_claims=sum(not record["checked_last_write"] for record in claims),
                )
            if point == "M07.04":
                group_stats.update(
                    best_query_mrr5=sum(1 / item["first_rank"] if item["first_rank"] else 0 for item in items)
                    / len(items)
                )
            by_case = defaultdict(list)
            for item in items:
                by_case[item["case"]].append(item["passed"])
            if manifest["repeat"] > 1 and all(
                len(outcomes) == manifest["repeat"] for outcomes in by_case.values()
            ):
                group_stats.update(
                    any_success=sum(any(outcomes) for outcomes in by_case.values()) / len(by_case),
                    all_success=sum(all(outcomes) for outcomes in by_case.values()) / len(by_case),
                )
            arms = CATALOG[point]["arms"]
            base = {"rule1": "plain1", "rule2": "plain2", "rule3": "plain3"}.get(arm, arms[0])
            for item in items:
                match = lookup.get(item["key"].rsplit("/", 1)[0] + "/" + base)
                if arm == base or not match or match["kind"] != "live":
                    continue
                pairs.append(
                    dict(
                        key=item["key"],
                        base=base,
                        pass_delta=int(item["passed"]) - int(match["passed"]),
                        flipped=item["passed"] != match["passed"],
                        cost_delta=item["cost"] - match["cost"]
                        if None not in (item["cost"], match["cost"])
                        else None,
                        request_delta=item["requests"] - match["requests"],
                    )
                )
        aggregate.append(group_stats)
    by_task = defaultdict(dict)
    for item in rows:
        if item["point"] == "M20.01" and item["kind"] == "live":
            by_task[item["key"].rsplit("/", 1)[0]][item["arm"]] = item
    interactions = []
    for key, arms in by_task.items():
        if len(arms) == 4:
            groups4 = [arms[arm_name] for arm_name in ("combined", "batch_read", "project", "single")]

            def delta(field):
                nums = [record[field] for record in groups4]
                return None if None in nums else nums[0] - nums[1] - nums[2] + nums[3]

            interactions.append(
                dict(
                    key=key,
                    cost=delta("cost"),
                    requests=delta("requests"),
                    all_passed=all(record["passed"] for record in groups4),
                )
            )
    pending = [job["key"] for job in manifest["jobs"] if job["key"] not in lookup]
    packet = dict(
        mode=manifest["mode"],
        planned=len(manifest["jobs"]),
        completed=len(rows),
        complete=not pending,
        pending=pending,
        summary=aggregate,
        pairs=pairs,
        interactions=interactions,
        skipped=[
            record["key"]
            for record in rows
            if record["kind"] in ("needs_cache", "needs_strong", "batch_export")
        ],
        request_errors=sum(record.get("status") == "error" for record in rows),
        api_attempts=len((root / "attempts.jsonl").read_bytes().splitlines())
        if (root / "attempts.jsonl").exists()
        else 0,
    )
    packet["unassigned_attempts"] = packet["api_attempts"] - sum(
        record.get("requests", 0) for record in rows if record["kind"] == "live"
    )
    packet["all_measured"] = bool(
        not pending
        and not packet["skipped"]
        and not packet["request_errors"]
        and manifest["mode"] == "live"
        and not packet["unassigned_attempts"]
        and not any(record["status"] == "mismatch" for record in rows)
    )
    atomic(root / "report.json", packet)
    fields = "first_evidence_turn first_write_turn visible_before_write extra_reads edit_attempts edit_failed batch_failures invalid_args key point arm kind case repeat status passed primary requests ms cost main_turns tools tool_errors repeated_turns first_action recovered asked needs_ask reminders item_reads visible_complete peak_input prefix_changes trace outcome".split()
    temp = root / "trials.tmp"
    with temp.open("w", encoding="utf-8-sig", newline="") as stream:
        cols = fields + ["input", "output", "total", "cached", "reasoning"]
        writer = csv.DictWriter(stream, fieldnames=cols, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            values = {**row, **row.get("tokens", {})}
            for col in cols:
                if isinstance(values.get(col), str) and values[col].lstrip().startswith(("=", "+", "-", "@")):
                    values[col] = "'" + values[col]
            writer.writerow(values)
    temp.replace(root / "trials.csv")
    return packet
