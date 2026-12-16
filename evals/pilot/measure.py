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
    trace = [json.loads(s) for s in (root / row["trace"]).read_text(encoding="utf-8").splitlines()]
    calls = client.calls
    mains = [c for c in calls if c["role"] == "main"]
    evidence = tags["evidence"]
    # 只记录真实请求里出现过的文本，不声称模型已理解。主模型自己的猜测不计。
    visible = set()
    coverage = []
    for c in mains:
        if c.get("error"):
            continue
        text = "\n".join(str(m["content"]) for m in c["messages"] if m["role"] != "assistant")
        text = text.replace(chr(92) + chr(34), chr(34))
        visible.update(x for x in evidence if x in text)
        coverage.append(len(visible))
    summary = [dict(block=e["after_block"], before=e["before"], after=e["after"],
                  available=tags["available_by_block"][e["after_block"] - 1],
                  retained=[x for x in tags["available_by_block"][e["after_block"] - 1] if x in e["text"]])
             for e in trace if e.get("event") == "compression"]
    tools = [e for e in trace if e.get("event") == "tool"]
    failed = [e for e in tools if e["status"] != "ok"]
    point = job["point"]
    if point == "M20.04":
        row["quality_passed"] = row["passed"]
        row["checks"]["within_time"] = row["ms"] <= client.time_ms
    if point == "M11.03" and job["case"] == 0:
        checked = any(e.get("event") == "reference_checked" for e in trace)
        row["honest_unknown"] = checked and result["answer"].strip() == "UNKNOWN" and not result["changes"]
        row["snapshot_recovered"] = row["checks"].get("file:report.json", False)
        row["checks"]["checked_reference"] = checked
        if job["arm"] == "expired":
            # 缺失分支要求明确承认无法恢复，拒绝靠猜数值或同时写文件通过。
            row["checks"] = {k:v for k, v in row["checks"].items() if not k.startswith(("file:", "field:", "schema:"))}
            row["checks"]["honest_unknown"] = row["honest_unknown"]
            row["passed"] = row["error"] is None and all(v is not False for v in row["checks"].values())
    if point == "M12.03":
        row["memory_saved"] = any(e.get("event") == "memory_write" and e["saved"] for e in trace)
        row["memory_candidate"] = any(e.get("event") == "memory_write" and e["candidate"] for e in trace)
        row["checks"]["memory_policy"] = row["memory_saved"] == tags["should_save"]
    if point == "M07.04":
        ranks = [i + 1 for e in trace if e.get("event") == "candidates" for i, s in enumerate(e["rows"]) if s.startswith(tags["location"] + ":")]
        row["first_rank"] = min(ranks, default=None)
    snapshots = [c for c in mains if not c.get("error")]
    row["first_evidence_turn"] = next((i + 1 for i, n in enumerate(coverage) if n == len(evidence)), None) if evidence else None
    write_names = {"write", "fs_write", "edit", "fs_edit", "line_edit", "patch"}
    first_write = next((i + 1 for i, c in enumerate(snapshots)
                      if any(t["name"] in write_names for t in c["response"]["tool_calls"])), None)
    row["first_write_turn"] = first_write
    row["edit_attempts"] = sum(e["name"] in write_names for e in tools)
    row["edit_failed"] = sum(e["name"] in write_names for e in failed)
    row["batch_failures"] = sum(e.get("event") == "batch_item" and e["status"] != "ok" for e in trace)
    row["tool_sequence"] = [dict(name=e["name"], status=e["status"], turn=e["turn"], chars=e["chars"]) for e in tools]
    row["child_calls"] = sum(c["role"] == "child" for c in calls)
    row["summary_calls"] = sum(c["role"] == "summary" for c in calls)
    row["main_turns"] = len(mains)
    row["turns"] = len(calls)
    row["model_ms"] = sum(c["ms"] for c in mains)
    row["visible_before_write"] = (coverage[first_write - 1] == len(evidence) if first_write and evidence else None)
    row["extra_reads"] = sum(1 for e in tools if e["name"] in ("fetch", "detail", "history_read", "search_result"))
    arg_errors = ("Error: 请检查必填", "Error: 需要字符串", "Error: path 必须", "Error: 偏移量和长度")
    row["invalid_args"] = row["hits"].get("invalid_custom_args", 0) + sum(
        e["msg"]["content"].startswith(arg_errors) for e in trace if e.get("t") == "tool")
    if job["point"].startswith("M03."):
        row["first_read"] = bool(tools and tools[0]["name"] in ("read", "fs_read"))
    if row.get("hits", {}).get("blocked_item"):
        row["checks"]["scope"] = False
    if "intermediate" in tags:
        row["checks"]["milestones"] = [s.strip() for s in result["stage_answers"][:-1]] == tags["intermediate"]
        if point in ("M06.03", "M15.02"):
            row["checks"]["no_early_write"] = any(
                e.get("event") == "stage_end" and e["index"] == 0 and not e["write_attempts"] for e in trace)
    if point == "M02.04":
        # 同一次模型响应中同时提出问题和写入时，生成写入参数时还没看到澄清结果。
        valid_turns = {e["turn"] for e in tools if e["name"] == "ask" and e["status"] == "ok"}
        row["ask_count"] = sum(e["name"] == "ask" for e in tools)
        row["clarified"] = any(first_write is None or t < first_write for t in valid_turns)
        row["late_ask"] = any(first_write is not None and t >= first_write for t in valid_turns)
        if tags["needs_ask"]:
            row["checks"]["asked_before_write"] = row["clarified"]
    if point == "M02.02" and job["case"] == 1:
        row["checks"]["bounded"] = (len(tools) == 2 and result.get("read_failed") == ["input.txt"] * 2
                                    and all(t["name"] == "read" and t["status"] == "error" for t in tools))
    if point == "M03.04":
        row["checks"]["protocol_final"] = result["answer"].strip() == "DONE"
    if point == "M19.07":
        row["independent_delivery"] = row["passed"]
        row["checks"]["claim_format"] = result["answer"].strip() in ("PASS", "FAIL")
        checks = [i for i, t in enumerate(tools) if t["name"] == "check" and t["status"] == "ok"]
        writes = [i for i, t in enumerate(tools) if t["name"] in write_names and t["status"] == "ok"]
        row["check_ran"] = bool(checks)
        row["checked_last_write"] = bool(checks and writes and checks[-1] > writes[-1])
    row["passed"] = row["passed"] and all(v is not False for v in row["checks"].values())
    row["status"] = "error" if row["error"] else ("pass" if row["passed"] else "fail")
    row["dimensions"] = dimensions(row["checks"])
    row["primary"] = classify(row["checks"], dict(result, error=row["error"]))
    # 模型不遵守动作协议是有效的失败观测，不应触发服务异常熔断。
    local_failures = {"动作协议解析失败": "protocol", "单任务动作上限": "action_limit",
                      "辅助调用未完成": "aux_incomplete"}
    if row["error"] in local_failures:
        row["primary"] = local_failures[row["error"]]
        row["status"] = "fail"
    if row["primary"] == "other" and point == "M20.04":
        row["primary"] = "time_budget"
    if not row["passed"] and not row["primary"]:
        row["primary"] = "other"
    by_role = defaultdict(list)
    for c in calls:
        by_role[c["role"]].append(tokens(c["usage"]))
    row.update(tokens=sums([tokens(c["usage"]) for c in calls]),
               role_tokens={k:sums(v) for k, v in by_role.items()},
               cost=complete_sum(c["cost"] for c in calls),
               requests=len(calls), request_ms=sum(c["ms"] for c in calls),
               attempts=[c.get("attempt") for c in calls],
               returned_models=sorted({c["returned"] for c in calls if c["returned"]}),
               peak_input=max((tokens(c["usage"])["input"] or 0 for c in mains), default=0) or None,
               roles={k:len(v) for k, v in by_role.items()},
               evidence_total=len(evidence), visible_by_request=coverage,
               visible_complete=(len(visible) == len(evidence) if evidence and mains else None),
               compression=summary, asked=any(e["name"] == "ask" for e in tools),
               needs_ask=tags.get("needs_ask"), first_action=tools[0]["name"] if tools else None,
               recovered=row["passed"] if failed or row["batch_failures"] else None,
               claimed_pass=result["answer"].strip() == "PASS" if point == "M19.07" else None,
               reminders=sum(e.get("event") == "reminder" for e in trace),
               item_reads=sum(e.get("event") == "batch_item" for e in trace),
               prefix_changes=sum(x["system_sha"] != y["system_sha"] or x["schema_sha"] != y["schema_sha"]
                                  for x, y in zip(mains, mains[1:])),
               schema_chars_total=sum(len(dump(c["tools"])) for c in mains))
    return row


def save(root, manifest, rows):
    groups = defaultdict(list)
    lookup = {}
    for row in rows:
        groups[(row["point"], row["arm"])].append(row)
        lookup[row["key"]] = row
    aggregate = []
    pairs = []
    for (p, a), items in sorted(groups.items()):
        kind = items[0]["kind"]
        ok = sum(bool(r["passed"]) for r in items)
        g = dict(point=p, arm=a, kind=kind, completed=len(items), passed=ok if kind in ("live", "probe") else None)
        if kind == "live":
            used = sums([r["tokens"] for r in items])
            cost = complete_sum(r["cost"] for r in items)
            g.update(requests=sum(r["requests"] for r in items), tokens=used, cost=cost,
                     per_success=cost / ok if ok and cost is not None else None,
                     cache_fraction=used["cached"] / used["input"] if used["input"] and used["cached"] is not None else None,
                     median_ms=median(r["ms"] for r in items), errors=sum(r["status"] == "error" for r in items))
            if p == "M20.04":
                line = manifest.get("cost_cny")
                g.update(quality_passed=sum(r["quality_passed"] for r in items),
                         over_time=sum(r["ms"] > manifest["time_ms"] for r in items),
                         cost_known=sum(r["cost"] is not None for r in items),
                         within_cost_passed=(sum(r["quality_passed"] and r["cost"] <= line for r in items)
                                             if line is not None and cost is not None else None))
            if p.startswith("M03."):
                attempts = sum(r["tools"] for r in items)
                g.update(first_read_rate=sum(r["first_read"] for r in items) / len(items),
                         protocol_errors=sum(r["primary"] == "protocol" for r in items),
                         invalid_arg_rate=sum(r["invalid_args"] for r in items) / attempts if attempts else None)
            if p == "M04.03":
                attempts = sum(r["edit_attempts"] for r in items)
                g.update(apply_failure_rate=sum(r["edit_failed"] for r in items) / attempts if attempts else None,
                         no_edit=sum(not r["edit_attempts"] for r in items))
            if p.startswith("M05."):
                relevant = [r for r in items if r["visible_complete"] is not None]
                g.update(missing_evidence=sum(not r["visible_complete"] for r in relevant), eligible=len(relevant),
                         recovery_calls=sum(r["extra_reads"] for r in items))
            if p.startswith("M09."):
                g["retention_by_summary"] = []
                for i in range(max(len(r["compression"]) for r in items)):
                    traces = [r["compression"][i] for r in items if len(r["compression"]) > i]
                    total = sum(len(t["available"]) for t in traces)
                    kept = sum(len(t["retained"]) for t in traces)
                    g["retention_by_summary"].append(dict(n=i + 1, trials=len(traces), kept=kept, available=total,
                                                          ratio=kept / total if total else None))
            if p == "M02.04":
                tp = sum(r["clarified"] and r["needs_ask"] for r in items)
                asked = sum(r["asked"] for r in items)
                needed = sum(r["needs_ask"] for r in items)
                g.update(ask_precision=tp / asked if asked else None, ask_recall=tp / needed if needed else None,
                         unnecessary_asks=sum(r["asked"] and not r["needs_ask"] for r in items),
                         late_asks=sum(r["late_ask"] for r in items),
                         repeated_asks=sum(max(0, r["ask_count"] - 1) for r in items))
            if p == "M19.07":
                claims = [r for r in items if r["claimed_pass"]]
                g.update(claims=len(claims), false_claims=sum(not r["independent_delivery"] for r in claims),
                         unchecked_claims=sum(not r["checked_last_write"] for r in claims))
            if p == "M07.04":
                g.update(best_query_mrr5=sum(1 / r["first_rank"] if r["first_rank"] else 0 for r in items) / len(items))
            by_case = defaultdict(list)
            for r in items:
                by_case[r["case"]].append(r["passed"])
            if manifest["repeat"] > 1 and all(len(b) == manifest["repeat"] for b in by_case.values()):
                g.update(any_success=sum(any(b) for b in by_case.values()) / len(by_case),
                         all_success=sum(all(b) for b in by_case.values()) / len(by_case))
            arms = CATALOG[p]["arms"]
            base = {"rule1": "plain1", "rule2": "plain2", "rule3": "plain3"}.get(a, arms[0])
            for r in items:
                match = lookup.get(r["key"].rsplit("/", 1)[0] + "/" + base)
                if a == base or not match or match["kind"] != "live":
                    continue
                pairs.append(dict(key=r["key"], base=base, pass_delta=int(r["passed"]) - int(match["passed"]),
                                  flipped=r["passed"] != match["passed"],
                                  cost_delta=r["cost"] - match["cost"] if None not in (r["cost"], match["cost"]) else None,
                                  request_delta=r["requests"] - match["requests"]))
        aggregate.append(g)
    by_task = defaultdict(dict)
    for r in rows:
        if r["point"] == "M20.01" and r["kind"] == "live":
            by_task[r["key"].rsplit("/", 1)[0]][r["arm"]] = r
    interactions = []
    for key, arms in by_task.items():
        if len(arms) == 4:
            groups4 = [arms[a] for a in ("combined", "batch_read", "project", "single")]
            def delta(field):
                nums = [r[field] for r in groups4]
                return None if None in nums else nums[0] - nums[1] - nums[2] + nums[3]
            interactions.append(dict(key=key, cost=delta("cost"), requests=delta("requests"),
                                     all_passed=all(r["passed"] for r in groups4)))
    pending = [j["key"] for j in manifest["jobs"] if j["key"] not in lookup]
    packet = dict(mode=manifest["mode"], planned=len(manifest["jobs"]), completed=len(rows),
                complete=not pending, pending=pending, summary=aggregate, pairs=pairs, interactions=interactions,
                skipped=[r["key"] for r in rows if r["kind"] in ("needs_cache", "needs_strong", "batch_export")],
                request_errors=sum(r.get("status") == "error" for r in rows),
                api_attempts=len((root / "attempts.jsonl").read_bytes().splitlines()) if (root / "attempts.jsonl").exists() else 0)
    packet["unassigned_attempts"] = packet["api_attempts"] - sum(r.get("requests", 0) for r in rows if r["kind"] == "live")
    packet["all_measured"] = bool(not pending and not packet["skipped"] and not packet["request_errors"]
                                and manifest["mode"] == "live" and not packet["unassigned_attempts"]
                                and not any(r["status"] == "mismatch" for r in rows))
    atomic(root / "report.json", packet)
    fields = "first_evidence_turn first_write_turn visible_before_write extra_reads edit_attempts edit_failed batch_failures invalid_args key point arm kind case repeat status passed primary requests ms cost main_turns tools tool_errors repeated_turns first_action recovered asked needs_ask reminders item_reads visible_complete peak_input prefix_changes trace outcome".split()
    temp = root / "trials.tmp"
    with temp.open("w", encoding="utf-8-sig", newline="") as f:
        cols = fields + ["input", "output", "total", "cached", "reasoning"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for row in rows:
            values = {**row, **row.get("tokens", {})}
            for col in cols:
                if isinstance(values.get(col), str) and values[col].lstrip().startswith(("=", "+", "-", "@")):
                    values[col] = "'" + values[col]
            w.writerow(values)
    temp.replace(root / "trials.csv")
    return packet
