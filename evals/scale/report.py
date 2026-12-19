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
    for m in messages:
        if m["role"] == "assistant":
            batch = iter(m.get("tool_calls", []))
        elif m["role"] == "tool":
            call = next(batch, None)
            if not call or call["id"] != m["tool_call_id"]:
                continue
            fn = call["function"]
            try:
                args = json.loads(fn["arguments"])
                data = json.loads(m["content"])
                if fn["name"] in ("field", "detail"):
                    deltas[args["path"], args["row"]] = data.get("details", data)["delta"]
                elif fn["name"] in ("read", "read_many"):
                    inputs = ([(args["path"], data)] if fn["name"] == "read" else
                              [(item["path"], json.loads(item["data"])) for item in data if item["status"] == "ok"])
                    for path, items in inputs:
                        for i, obj in enumerate(items):
                            rows[path, i] = obj
                            if "details" in obj:
                                deltas[path, i] = obj["details"]["delta"]
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
    result = []
    for path, i, uid, version, amount, state, delta in required:
        row = rows.get((path, i), {})
        result.append((row.get("id"), row.get("version"), row.get("amount"), row.get("state"))
                      == (uid, version, amount, state) and (delta is None or deltas.get((path, i)) == delta))
    return result


def read_receipts(messages, files):
    """核对模型已收到的读回执。同轮写入前没有回执，不能由参数或目录清单替代。"""
    seen = set()
    batch = iter(())
    for m in messages:
        if m["role"] == "assistant":
            batch = iter(m.get("tool_calls") or ())
        elif m["role"] == "tool":
            action = next(batch, None)
            if not action or m["tool_call_id"] != action["id"] or action["function"]["name"] != "read":
                continue
            args = json.loads(action["function"]["arguments"])
            path = args.get("path")
            if isinstance(path, str) and path in files and m["content"] == files[path]:
                seen.add(path)
    return seen


def accounting(model):
    """首轮可能已命中，不代称冷缓存。无缓存重算只改变输入价。"""
    calls = model.calls
    main = [c for c in calls if c["role"] == "main"]
    aux = [c for c in calls if c["role"] == "summary"]
    def total(items, key):
        return complete_sum(tokens(c["usage"])[key] for c in items) if items else None
    prices = model.profile("main").prices if model.profiles else None
    tin, tout = total(calls, "input"), total(calls, "output")
    unpriced = None
    if prices and tin is not None and tout is not None:
        unpriced = (tin*prices["input"] + tout*prices["output"])/1e6
    return dict(first_cached=total(main[:1], "cached"), first_input=total(main[:1], "input"),
                reuse_cached=total(main[1:], "cached"), reuse_input=total(main[1:], "input"),
                main_cost=complete_sum(c["cost"] for c in main),
                summary_cost=complete_sum(c["cost"] for c in aux) if aux else 0,
                no_discount_cost=unpriced)


def gap(candidate, base, key):
    a, b = candidate.get(key), base.get(key)
    return a - b if None not in (a, b) else None


def assess_run(root, job, record, trial, model):
    row = enrich(root, job, trial, model, record["tags"])
    calls = [x for x in model.calls if x["role"] == "main" and not x.get("error")]
    requested = [[t["name"] for t in c["response"]["tool_calls"]] for c in calls]
    tools = row["tool_sequence"]
    hits = row["hits"]
    out = read(root / row["outcome"])
    checks = row["checks"]
    if hits.get("invalid_source") or hits.get("blocked_item"):
        checks["scope"] = False
    task = record["task"]
    if "report.json" not in task["outputs"]:
        checks["edit_scope"] = all(p in task["outputs"] for n, p, _ in out["actions"] if n == "replace_text")
        row["edit_attempts"] = hits.get("replace_text", 0)
        row["edit_failed"] = sum(t["name"] == "replace_text" and t["status"] != "ok" for t in tools)
    first = next((i for i, names in enumerate(requested, 1)
                  if {"write", "replace_text"}.intersection(names)), None)
    if "required_reads" in record["tags"]:
        seen = read_receipts(calls[first-1]["messages"], task["files"]) if first else set()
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
    row["passed"] = row["passed"] and all(v is not False for v in checks.values())
    if row["error"] == "window_preflight":
        row.update(status="window_blocked", primary="window_preflight", passed=None)
    elif row["status"] == "error":
        row["passed"] = None
    elif not row["passed"]:
        row.update(status="fail", primary=row["primary"] or "scope")
    if job["kind"] == "script":
        row.update(status="replayed" if row["passed"] else "script_error", passed=None)

    # 排除题面、模型回显和写后才取得的信息。每次只看实际收到的快照。
    evidence, required = (record["tags"][k] for k in ("evidence", "required_fields"))
    snapshots = []
    for c in calls:
        text = "\n".join(str(m["content"]).removeprefix(task["prompt"]) if m["role"] == "user" and i == 1
                         else str(m["content"]) for i, m in enumerate(c["messages"]) if i == 1 or m["role"] == "tool")
        snapshots.append((text, [e in text for e in evidence] + visible_fields(c["messages"], required)))
    n = len(evidence) + len(required)
    row["visible_by_request"] = [sum(flags) for _, flags in snapshots]
    row["evidence_total"] = n
    row["first_evidence_turn"] = next((i for i, (_, f) in enumerate(snapshots, 1) if n and all(f)), None)
    row["visible_complete"] = row["first_evidence_turn"] is not None if snapshots and n else None
    text, seen = snapshots[(first or len(snapshots))-1] if snapshots else ("", [])
    row["evidence_seen"] = seen
    row["visible_before_write"] = all(seen) if first and n else None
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
        values = [tokens(c["usage"])["input"] for c in model.calls if c["role"] == role]
        return max(values) if values and None not in values else None

    row.update(peak_input=peak("main"), summary_peak=peak("summary"), child_peak=peak("child"),
               batch_offered=any(t["function"]["name"] == "read_many" for c in calls for t in c["tools"]),
               batch_calls=hits.get("read_many", 0), parallel_reads=sum(n.count("read") > 1 for n in requested),
               externalized=hits.get("externalized", 0), projections=hits.get("projection", 0),
               field_calls=hits.get("field", 0), detail_calls=hits.get("detail", 0),
               recovery_calls=sum(hits.get(k, 0) for k in ("search_result", "fetch", "field", "detail")),
               delivered_chars=sum(t["chars"] for t in tools),
               request_attempts=sum(bool(c.get("attempt")) for c in model.calls),
               ref_errors=hits.get("ref_error", 0), path_searches=hits.get("find_path", 0),
               mask_calls=hits.get("masked", 0), index_calls=hits.get("index", 0),
               delivery_mode=next((k[9:] for k in hits if k.startswith("delivery_")), None),
               cache_action=getattr(model, "cache_choice", {}).get("action"),
               forecast=getattr(model, "cache_choice", None),
               **accounting(model), **record["scale"])
    return {**job, **row}


def summarize(rows, jobs, interrupted=()):
    valid = {r["key"]: r for r in rows if r["kind"] == "live" and r["status"] in VALID and r["key"] not in interrupted}
    pairs, skipped, effects = [], [], []
    by_task, groups = defaultdict(dict), defaultdict(list)
    for job in jobs:
        key = job["key"]
        arm = job["arm"]
        case = key.rsplit("/", 1)[0]
        r = valid.get(key)
        if r:
            by_task[case][arm] = r
            groups[job["point"], job["variant"], job["k"], job["kib"], job["pos"],
                   job["count"], job["depth"], job["rate"], arm].append(r)
        if arm == "full" or job["kind"] != "live":
            continue
        b = valid.get(case + "/full")
        if not r or not b:
            skipped.append(key)
            continue
        pairs.append(dict(key=key, pass_delta=int(r["passed"]) - int(b["passed"]),
                          both_pass=r["passed"] and b["passed"], token_delta=r["tokens"]["total"]-b["tokens"]["total"],
                          request_delta=r["requests"] - b["requests"], ms_delta=r["ms"]-b["ms"],
                          cost_delta=gap(r, b, "cost"), no_discount_delta=gap(r, b, "no_discount_cost"),
                          main_saving=gap(b, r, "main_cost"), summary_overhead=gap(r, b, "summary_cost")))
    for case, arms in by_task.items():
        if set(arms) == {"full", "state", "field", "state_field"}:
            def interaction(field):
                a, b, c, d = [arms[k][field] for k in ("state_field", "state", "field", "full")]
                return None if None in (a, b, c, d) else a - b - c + d
            effects.append(dict(case=case, cost=interaction("cost"), requests=interaction("requests"),
                                all_pass=all(r["passed"] for r in arms.values())))
    groups_out = []
    for k, items in groups.items():
        passed = sum(r["passed"] for r in items)
        cost = complete_sum(r["cost"] for r in items)
        groups_out.append(dict(zip("point variant k kib pos count depth rate arm".split(), k),
                               n=len(items), passed=passed, cost=cost, median_ms=median(r["ms"] for r in items),
                               per_success=cost/passed if cost is not None and passed else None,
                               requests=sum(r["requests"] for r in items),
                               tokens=sum(r["tokens"]["total"] for r in items)))
    # 仅报告实际观测点。不假设节约随轮数单调，也不把单次样本拟合为固定转折点。
    curves = []
    for pair in pairs:
        r = valid[pair["key"]]
        if r["point"] == "cache":
            curves.append(dict(k=r["k"], checkpoints=int(r["variant"][5:]), arm=r["arm"],
                               repeat=r["repeat"], action=r["cache_action"], **pair))
    return dict(pairs=pairs, excluded_pairs=skipped, interactions=effects, summary=groups_out,
                reuse_curve=curves)


def save(root, manifest, rows, ledger):
    jobs = manifest["jobs"]
    seen = {r["key"] for r in rows}
    budget = ledger.summary(rows) if ledger else {}
    pending = [j["key"] for j in jobs if j["key"] not in seen]
    invalid = [r["key"] for r in rows if r["status"] not in VALID | {"replayed"}]
    interrupted = budget.get("interrupted_jobs", [])
    report = dict(mode=manifest["mode"], planned=len(jobs), completed=len(rows), complete=not pending,
                  pending=pending, invalid=invalid, budget=budget, **summarize(rows, jobs, interrupted))
    report["all_measured"] = bool(ledger and not (pending or invalid or budget["unknown"] or budget["unassigned"] or budget["missing_requests"]))
    atomic(root / "report.json", report)
    fields = ("key point variant arm k kib pos rate count depth repeat status passed primary ms requests "
              "request_attempts cost raw_tokens raw_bytes max_file_tokens history_tokens files counter "
              "peak_input summary_peak child_peak input output total cached reasoning main_turns summary_calls "
              "child_calls delivered_chars visible_before_write state_literal state_sourced state_correct code_correct "
              "batch_offered batch_calls parallel_reads item_reads projections externalized recovery_calls "
              "ref_errors path_searches mask_calls index_calls delivery_mode cache_action required_reads_seen "
              "first_input first_cached reuse_input reuse_cached main_cost summary_cost no_discount_cost "
              "field_calls detail_calls edit_attempts edit_failed tool_errors trace outcome").split()
    tmp = root / "trials.tmp"
    with tmp.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fields, extrasaction="ignore")
        writer.writeheader()
        for r in rows:
            writer.writerow({**r, **r["tokens"]})
    tmp.replace(root / "trials.csv")
    return report
