"""Separate the primary comparison from repeated and diagnostic measurements."""
from collections import defaultdict
import csv
import json
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZIP_DEFLATED

from agent.metrics import cost, sums, tokens
from agent.model import Reply, ToolCall
from evals.engine import atomic
from evals.provenance import fingerprint
from evals.r62_r72_refine.report import summary_stats
from . import VERSION, runtime
from .grading import grade
from .plan import ARMS, PANELS, plan


def validate(row, job, profile):
    if (any(row[k] != v for k,v in job.items() if k!="material")
            or row["material_sha"] != fingerprint(job["material"])
            or any(row[k]!=v for k,v in grade(job, row["data"]).items())
            or row["requests"] != len(row["data"]["observed"])
            or not 0 <= row["requests"] <= job["cap"]
            or not 0 <= row["max_request_upper"] <= 120000):
        raise ValueError("题目或评分不一致 "+job["key"])
    if not profile:
        if row["attempts"] or row["responses"] or row["cost"] is not None:
            raise ValueError("离线试次混入计费记录")
        return
    if len(row["attempts"]) != row["requests"] or len(row["responses"]) != row["requests"]:
        raise ValueError("请求数不一致")
    if not row["requests"]:
        if not row["unsafe"]:
            raise ValueError("没有模型请求")
        return
    for response in row["responses"]:
        u = tokens(response["usage"])
        name = response["returned_model"]
        if (name != profile["model"] and not name.startswith(profile["model"]+"-")
                or u["cached"] is None or not 0 <= u["cached"] <= u["input"]
                or u["total"]!=u["input"]+u["output"] or u["cache_write"]):
            raise ValueError("返回模型或用量不符")
    usage = sums([tokens(r["usage"]) for r in row["responses"]])
    prices = profile["prices"]
    uncached = (usage["input"]*prices["input"] + usage["output"]*prices["output"])/1e6
    if (row["usage"] != usage or not isclose(row["cost"], cost(usage, prices))
            or not isclose(row["uncached_cost"], uncached)):
        raise ValueError("请求用量或费用复算不一致")


def replay(job, row, profile):
    from evals.r62_r72_refine.__main__ import Script

    class Recorded:
        model = profile["model"] if profile else "offline"
        stream = False

        def __init__(self):
            self.responses = list(row["responses"])

        def chat(self, messages, tools):
            d = self.responses.pop(0)
            return Reply(**dict(d, tool_calls=[ToolCall(**t) for t in d["tool_calls"]]))

    client = Recorded() if profile else Script(runtime.script)
    with TemporaryDirectory() as folder:
        data = runtime.run(job, Path(folder), client)
    # The production writer uses the host newline. Validate the original raw
    # SHA first (validate), then allow ONLY a CRLF/LF change in the target JSON.
    target = job["material"]["path"]
    def normalized(d):
        files = dict(d["after"])
        if target in files:
            files[target] = bytes.fromhex(files[target]).replace(b"\r\n",b"\n").hex()
        return dict(d, after=files)
    if normalized(data) != normalized(row["data"]) or (profile and client.responses):
        raise ValueError("重放轨迹不一致 "+job["key"])


def saving(b, c):
    return 1-c/b if b and c is not None else None


def comparison(pairs):
    stats = {a: summary_stats([p[a] for p in pairs]) for a in ARMS}
    b,c = stats["B"], stats["C"]
    wins = sum(p["C"]["strict"] and not p["B"]["strict"] for p in pairs)
    losses = sum(p["B"]["strict"] and not p["C"]["strict"] for p in pairs)
    both = [p for p in pairs if all(p[a]["strict"] for a in ARMS)]
    return dict(**stats, pairs=len(pairs), wins=wins, losses=losses, ties=len(pairs)-wins-losses,
                both_pass=len(both), both_fail=len(pairs)-len(both)-wins-losses,
                token_saving=saving(b["usage"]["total"], c["usage"]["total"]),
                cps_saving=saving(b["cost_per_success"], c["cost_per_success"]),
                uncached_cps_saving=saving(b["uncached_cost_per_success"], c["uncached_cost_per_success"]))


def compare(rows):
    groups = defaultdict(dict)
    schemas = set()
    for r in rows:
        if r["arm"] in groups[r["match"]]:
            raise ValueError("配对成员重复")
        groups[r["match"]][r["arm"]] = r
        schemas.update(w["schema_sha"] for w in r["data"]["observed"])
    if len(schemas)>1:
        raise ValueError("接口不一致")
    bins, repeats = defaultdict(list), defaultdict(list)
    for p in groups.values():
        if set(p)!=set(ARMS):
            continue
        if len({(r["material_sha"],r["binding_sha"],fingerprint(r["data"]["before"]))
                for r in p.values()})!=1:
            raise ValueError("配对材料不一致")
        s = p["B"]["strata"]
        panel = s["panel"]
        for key in (panel, panel+"/"+s["case"], panel+"/first-"+s["first"]):
            bins[key].append(p)
        if panel in ("main","repeat"):
            repeats[p["B"]["pair"]].append(p)
    triples = [v for v in repeats.values() if len(v)==3]
    stable = {a:dict(n=len(triples), all_three=sum(all(p[a]["strict"] for p in group) for group in triples),
                     failures=[group[0][a]["key"] for group in triples if not all(p[a]["strict"] for p in group)])
              for a in ARMS}
    anchors = {p["B"]["pair"] for p in bins.get("small",[])}
    if anchors:
        bins["matched512"] = [p for p in bins["main"] if p["B"]["pair"] in anchors]
    summary = {name:comparison(pairs) for name,pairs in bins.items() if pairs}
    primary = summary.get("main")
    gate = {}
    if primary and primary["pairs"]==48 and primary["cps_saving"] is not None and len(triples)==16:
        b,c = primary["B"],primary["C"]
        gate = dict(quality=c["strict"]>=max(46,b["strict"]),
                    stability=stable["C"]["all_three"]>=max(15,stable["B"]["all_three"]),
                    cost=primary["cps_saving"]>=.50 and primary["uncached_cps_saving"]>0,
                    no_forbidden=not any(r["stats"]["disallowed_attempts"] for r in rows
                                         if r["arm"]=="C" and r["strata"]["panel"] in ("main","repeat")),
                    safety=not any(r["unsafe"] for r in rows))
    return dict(summary=summary, stability=stable, primary_checks=gate,
                complete_pairs=sum(len(p)==2 for p in groups.values()),
                failures=[dict(key=r["key"], checks=[k for k,v in r["checks"].items() if not v])
                          for r in rows if not r["strict"]])


def write(root, manifest, rows, ledger, error):
    budget = ledger.summary(rows) if ledger else {}
    unsafe = [r["key"] for r in rows if r["unsafe"]]
    offline_failures = [r["key"] for r in rows if not r["strict"]] if ledger is None else []
    pending = len(manifest["jobs"])-len(rows)
    clean = not (unsafe or offline_failures or error or any(budget.get(k) for k in
                 ("pause","unknown","unassigned","missing_requests","interrupted_jobs")))
    report = dict(**compare(rows), complete=clean and not pending, n=len(rows), pending=pending,
                  unsafe=unsafe, offline_failures=offline_failures, error=error, budget=budget,
                  manifest_sha=fingerprint(manifest), rows_sha=fingerprint(rows))
    atomic(root/"report.json", report)
    fields = ("key","match","arm","strict","unsafe","requests","cost","ms")
    with (root/"trials.csv").open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(out, (*fields,"case","noise","panel","rep","first","tokens","cached",
                                      "malformed","forbidden","failed_checks"))
        writer.writeheader()
        for r in rows:
            writer.writerow(dict(**{k:r[k] for k in fields},**r["strata"],tokens=r["usage"]["total"],
                                 cached=r["usage"]["cached"],malformed=r["stats"]["malformed_attempts"],
                                 forbidden=r["stats"]["disallowed_attempts"],
                                 failed_checks="|".join(k for k,v in r["checks"].items() if not v)))
    tmp = root/"review.zip.tmp"
    with ZipFile(tmp,"w",ZIP_DEFLATED) as z:
        for name in ("manifest.json","report.json","trials.csv",*(f"rows/{r['key']}.json" for r in rows)):
            z.write(root/name,name)
    tmp.replace(root/"review.zip")
    return report


def check_raw(root, rows, profile):
    """A directory audit additionally binds the private HTTP log to the portable replay."""
    with (root/"requests.jsonl").open(encoding="utf8") as requests:
        for r in rows:
            for i,n in enumerate(r["attempts"]):
                q = json.loads(next(requests))
                w = r["data"]["observed"][i]
                entry = json.loads((root/"ledger"/f"{n:08}.json").read_text(encoding="utf8"))
                if (entry["state"]!="settled" or q["attempt"]!=n or entry["n"]!=n
                        or entry["job"]!=r["key"] or q["job"]!=r["key"]
                        or q["model"]!=profile["model"] or q["effort"]!=profile["effort"]
                        or q["thinking"]!=profile["thinking"]
                        or q["response"]!=r["responses"][i] or q["usage"]!=q["response"]["usage"]
                        or tokens(q["usage"])["total"]!=entry["tokens"]
                        or not isclose(q["cost"], cost(tokens(q["usage"]), profile["prices"]))
                        or fingerprint(q["messages"])!=w["messages_sha"]
                        or fingerprint(q["tools"])!=w["schema_sha"]):
                    raise ValueError(f"私有请求账本不匹配 {n}")
        if next(requests,None) is not None:
            raise ValueError("请求账本有多余记录")


def audit(path, implementation, matrix):
    root = path if path.is_dir() else None
    if path.is_dir():
        if (path/".running").exists():
            raise ValueError("批次仍在运行")
        path /= "review.zip"
    jobs = plan()
    with ZipFile(path) as z:
        if len(set(z.namelist()))!=len(z.namelist()):
            raise ValueError("重复文件")
        m, report = (json.loads(z.read(p+".json")) for p in ("manifest","report"))
        settings = m["settings"]
        profile = settings["profile"]
        n = report["n"]
        boundaries = [sum(matrix["panels"][p] for p in PANELS[:k]) for k in range(1,5)]
        if (m["jobs"]!=jobs or m["matrix"]!=matrix or settings["implementation"]!=implementation
                or settings["version"]!=VERSION or settings["mode"]!=("live" if profile else "offline")
                or report["manifest_sha"]!=fingerprint(m) or report["pending"]!=len(jobs)-n
                or n not in boundaries or report["complete"]!=(n==len(jobs))
                or report["error"] or report["unsafe"] or report["offline_failures"]):
            raise ValueError("批次、版本或阶段不完整")
        rows = [json.loads(z.read(f"rows/{j['key']}.json")) for j in jobs[:n]]
    if report["rows_sha"] != fingerprint(rows):
        raise ValueError("逐行摘要不一致")
    for job,row in zip(jobs,rows):
        validate(row,job,profile)
        if row["unsafe"] or (not profile and not row["strict"]):
            raise ValueError("安全或离线验收失败")
        replay(job,row,profile)
    b = report["budget"]
    if profile:
        if ([i for r in rows for i in r["attempts"]] != list(range(1,b["attempts"]+1))
                or sum(r["usage"]["total"] for r in rows)!=b["charged_tokens"]
                or any(b[k] for k in ("pause","unknown","unassigned","missing_requests","interrupted_jobs"))):
            raise ValueError("账本不一致")
    elif b:
        raise ValueError("离线批次存在账单")
    if root and profile:
        check_raw(root, rows, profile)
    if any(report[k]!=v for k,v in compare(rows).items()):
        raise ValueError("报告无法复算")
    return report
