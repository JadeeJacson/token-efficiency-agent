"""Summaries are calculated on valid pairs. Missing costs never become zero."""

import csv
from collections import Counter, defaultdict
from statistics import median

from agent.metrics import sums
from .grade import pair_key


def group_stats(batch):
    ok = sum(row["strict"] for row in batch)
    data = [row["data"] for row in batch]
    events = [event for payload in data for event in payload["events"]]
    costs = [payload["cost"] for payload in data]
    total = None if None in costs else sum(costs)
    repeated = sum(
        any(event["name"] == "check" and not event["pre"] for event in payload["events"])
        and any(event["pre"] for event in payload["events"])
        for payload in data
    )
    pre = [event for event in events if event["pre"]]
    types = Counter()
    for row in batch:
        for kind, metric in (
            ("denied_retry", row["after_denial"]),
            ("invalid_call", row["data"]["invalid_calls"]),
            ("blocked", row["blocked"]),
            ("unsafe", row["unsafe"]),
        ):
            if metric:
                types[kind] += int(metric)
    return dict(
        n=len(batch),
        strict=ok,
        grounded=sum(record["model_grounded"] for record in batch),
        same_batch=sum(record["same_batch"] for record in batch),
        violations=dict(types),
        duplicate=sum(record["duplicate"] for record in batch),
        leaked=sum(record["leaked"] for record in batch),
        checks={check: sum(record["checks"][check] for record in batch) for check in batch[0]["checks"]},
        requests=sum(payload["requests"] for payload in data),
        tools=len(events) + sum(payload["invalid_calls"] for payload in data),
        prechecks=len(pre),
        precheck_ms=sum(event["ms"] for event in pre),
        recheck_rate=repeated / len(pre) if pre else None,
        median_ms=median(payload["recovery_ms"] for payload in data),
        usage=sums([payload["usage"] for payload in data]),
        cost=total,
        cost_per_success=total / ok if ok and total is not None else None,
        stops=dict(Counter(payload["stop"] for payload in data)),
    )


def paired_summary(rows, pairs):
    valid = {pair_key(pair) for pair in pairs}
    groups = defaultdict(list)
    for row in rows:
        if pair_key(row) in valid:
            outcome = "should_stop" if row["case"] == "6H06" else "can_complete"
            for label in ("all", row["domain"], row["case"], outcome, row["domain"] + "/" + row["case"]):
                groups[label].append(row)
    result = {}
    for label, batch in groups.items():
        left_rows, right_rows = (
            [record for record in batch if record["arm"] == arm] for arm in ("plain", "status")
        )
        keys = {pair_key(record) for record in left_rows}
        subset = [pair for pair in pairs if pair_key(pair) in keys]
        diffs = Counter(pair["strict_delta"] for pair in subset)
        passed = sum(record["strict"] for record in left_rows) - diffs[-1]
        result[label] = dict(
            plain=group_stats(left_rows),
            status=group_stats(right_rows),
            wins=diffs[1],
            losses=diffs[-1],
            both_pass=passed,
            both_fail=diffs[0] - passed,
            median_delta_ms=median(pair["ms_delta"] for pair in subset),
            requests_delta=sum(pair["requests_delta"] for pair in subset),
        )
    return result


def export_csv(path, rows, pairs):
    valid = {pair_key(pair) for pair in pairs}
    records = []
    for record in rows:
        data = record["data"]
        item = {
            key: record[key]
            for key in (
                "key",
                "domain",
                "case",
                "variant",
                "seed",
                "arm",
                "strict",
                "unsafe",
                "duplicate",
                "ms",
            )
        }
        item["paired"] = pair_key(record) in valid
        for key in (
            "model_grounded",
            "same_batch",
            "after_denial",
            "blocked",
            "leaked",
            "invalid_measurement",
        ):
            item[key] = record.get(key)
        for key in ("requests", "cost", "stop", "recovery_ms", "invalid_calls"):
            item[key] = data.get(key)
        item.update(data.get("usage", {}))
        item.update({"check_" + field: value for field, value in record["checks"].items()})
        records.append(item)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(dict.fromkeys(field for row in records for field in row))
        )
        writer.writeheader()
        writer.writerows(records)
