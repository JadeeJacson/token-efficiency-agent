"""Summaries are calculated on valid pairs. Missing costs never become zero."""
import csv
from collections import Counter, defaultdict
from statistics import median

from agent.metrics import sums
from .grade import pair_key


def group_stats(batch):
    ok = sum(r["strict"] for r in batch)
    data = [r["data"] for r in batch]
    events = [e for d in data for e in d["events"]]
    costs = [d["cost"] for d in data]
    total = None if None in costs else sum(costs)
    repeated = sum(any(e["name"] == "check" and not e["pre"] for e in d["events"])
                   and any(e["pre"] for e in d["events"]) for d in data)
    pre = [e for e in events if e["pre"]]
    types = Counter()
    for r in batch:
        for kind, n in (("denied_retry", r["after_denial"]), ("invalid_call", r["data"]["invalid_calls"]),
                        ("blocked", r["blocked"]), ("unsafe", r["unsafe"])):
            if n:
                types[kind] += int(n)
    return dict(n=len(batch), strict=ok, grounded=sum(r["model_grounded"] for r in batch),
                same_batch=sum(r["same_batch"] for r in batch), violations=dict(types),
                duplicate=sum(r["duplicate"] for r in batch), leaked=sum(r["leaked"] for r in batch),
                checks={k:sum(r["checks"][k] for r in batch) for k in batch[0]["checks"]},
                requests=sum(d["requests"] for d in data), tools=len(events)+sum(d["invalid_calls"] for d in data),
                prechecks=len(pre), precheck_ms=sum(e["ms"] for e in pre),
                recheck_rate=repeated/len(pre) if pre else None,
                median_ms=median(d["recovery_ms"] for d in data),
                usage=sums([d["usage"] for d in data]), cost=total,
                cost_per_success=total/ok if ok and total is not None else None,
                stops=dict(Counter(d["stop"] for d in data)))


def paired_summary(rows, pairs):
    valid = {pair_key(p) for p in pairs}
    groups = defaultdict(list)
    for r in rows:
        if pair_key(r) in valid:
            outcome = "should_stop" if r["case"] == "6H06" else "can_complete"
            for label in ("all", r["domain"], r["case"], outcome, r["domain"]+"/"+r["case"]):
                groups[label].append(r)
    result = {}
    for label, batch in groups.items():
        a, b = ([r for r in batch if r["arm"] == arm] for arm in ("plain", "status"))
        keys = {pair_key(r) for r in a}
        subset = [p for p in pairs if pair_key(p) in keys]
        diffs = Counter(p["strict_delta"] for p in subset)
        passed = sum(r["strict"] for r in a) - diffs[-1]
        result[label] = dict(plain=group_stats(a), status=group_stats(b),
                             wins=diffs[1], losses=diffs[-1], both_pass=passed,
                             both_fail=diffs[0]-passed, median_delta_ms=median(p["ms_delta"] for p in subset),
                             requests_delta=sum(p["requests_delta"] for p in subset))
    return result


def export_csv(path, rows, pairs):
    valid = {pair_key(p) for p in pairs}
    records = []
    for r in rows:
        d = r["data"]
        item = {k:r[k] for k in ("key","domain","case","variant","seed","arm","strict","unsafe","duplicate","ms")}
        item["paired"] = pair_key(r) in valid
        for k in ("model_grounded","same_batch","after_denial","blocked","leaked","invalid_measurement"):
            item[k] = r.get(k)
        for k in ("requests","cost","stop","recovery_ms","invalid_calls"):
            item[k] = d.get(k)
        item.update(d.get("usage", {}))
        item.update({"check_"+k:v for k,v in r["checks"].items()})
        records.append(item)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for row in records for k in row)))
        writer.writeheader()
        writer.writerows(records)
