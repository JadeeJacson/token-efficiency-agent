"""Validate and pool matching first/rest runs or review a separate holdout."""
import argparse
import json
import math
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from agent.metrics import cost
from evals.engine import atomic
from evals.provenance import ROOT, fingerprint, sources
from . import VERSION
from .grade import compare, grade
from .reporting import export_csv, paired_summary
from .suite import plan


def implementation():
    return sources(*[p.relative_to(ROOT).as_posix() for d in ("r6","agent","evals","lab")
                     for p in sorted((ROOT/d).rglob("*.py"))], "r6/catalog.csv", "evals/pilot/catalog.json")


def settings(manifest):
    fields = ("version","mode","profile","implementation","window","max_tokens","headroom")
    return {k:manifest[k] for k in fields}


def validate_freeze(path, manifest):
    frozen = json.loads(path.read_text(encoding="utf-8"))
    digest = frozen.pop("sha")
    if (digest != fingerprint(frozen) or frozen["settings"] != settings(manifest)
            or frozen["holdout_sha"] != fingerprint(manifest["jobs"])
            or frozen["arms"] != ["plain","status"] or frozen["dev_pairs"] != 12):
        raise ValueError("冻结文件、实现、模型或材料不一致")
    return digest


def load_batch(path):
    archive = None
    if path.is_file():
        archive = ZipFile(path)
        if len(set(archive.namelist())) != len(archive.namelist()):
            archive.close()
            raise ValueError("重复归档成员")
    elif (path/".running").exists():
        raise ValueError("运行仍在进行")

    def read(name):
        return json.loads(archive.read(name) if archive else (path/name).read_bytes())

    try:
        m, report = read("manifest.json"), read("report.json")
        if m["version"] != VERSION or m["group"] not in ("continue","holdout"):
            raise ValueError("仅接收本版 continue 或 holdout 批次")
        jobs = plan(m["part"],m["group"])
        if m["jobs"] != jobs or report["mode"] != m["mode"] or not report["complete"]:
            raise ValueError("题集、模式不一致或批次未完成，先核对当前批次")
        rows = [read("rows/"+j["key"]+".json") for j in jobs]
        if report["rows_sha"] != fingerprint(rows) or report["manifest_sha"] != fingerprint(m):
            raise ValueError("报告与逐项行或清单指纹不一致")
        for row, job in zip(rows, jobs):
            if any(row[k] != v for k,v in job.items()) or any(
                    row[k] != v for k,v in grade(job,row["data"]).items()):
                raise ValueError("逐项记录或原判不一致")
            d = row["data"]
            if m["mode"] == "live":
                expected = cost(d["usage"],m["profile"]["prices"])
                actual = d["cost"]
                if ((expected is None) != (actual is None) or
                        (expected is not None and not math.isclose(actual, expected, abs_tol=1e-10))
                        or len(row["attempts"]) != d["requests"] or row["attempts"] != d["attempts"]):
                    raise ValueError("费用或请求明细不一致")
        if m["mode"] == "live":
            ledger = report["budget"]
            attempts = sorted(n for r in rows for n in r["attempts"])
            if (attempts != list(range(1,ledger["attempts"]+1))
                    or any(ledger[k] for k in ("unknown","unassigned","missing_requests","pause"))):
                raise ValueError("账本存在缺口")
        return m, rows
    finally:
        if archive:
            archive.close()


def assess(summary, holdout):
    full = summary["all"]
    a,b = full["plain"],full["status"]
    cheaper = (None not in (a["cost_per_success"], b["cost_per_success"])
               and b["cost_per_success"] < a["cost_per_success"])
    if not holdout:
        if b["strict"] < a["strict"]:
            return "quality_regression"
        if cheaper or b["strict"] > a["strict"] or b["requests"] < a["requests"]:
            return "signal_review_required"
        return "no_signal"
    for domain in ("equipment","handoff"):
        p,s = summary[domain]["plain"],summary[domain]["status"]
        if s["strict"] < p["strict"] or set(s["violations"]) - set(p["violations"]):
            return "retain_plain"
        if None in (p["cost_per_success"],s["cost_per_success"]):
            return "insufficient_cost_data"
        if s["cost_per_success"] >= p["cost_per_success"]:
            return "mixed_or_no_savings"
    return "status_candidate_review" if cheaper else "retain_plain"


def merge(paths, out, freeze=False):
    batches = [load_batch(p) for p in paths]
    m = batches[0][0]
    if any(settings(other) != settings(m) or other["group"] != m["group"]
           or other.get("freeze_sha") != m.get("freeze_sha") for other,_ in batches):
        raise ValueError("开发、留验、模型或版本不一致，不能混合")
    rows = [r for _,group in batches for r in group]
    keys = {r["key"] for r in rows}
    if len(keys) != len(rows):
        raise ValueError("重复试次，不能同时计入 first/rest 和 all")
    complete = keys == {j["key"] for j in plan("all",m["group"])}
    holdout = m["group"] == "holdout"
    pairs, invalid = compare(rows)
    if invalid or any(r["unsafe"] for r in rows):
        raise ValueError("存在无效配对或安全事件，保留原报告")
    summary = paired_summary(rows,pairs)
    decision = assess(summary,holdout) if complete else "partial"
    if m["mode"] == "offline":
        decision = "offline_only"
    if freeze and (holdout or not complete or m["implementation"] != implementation()
                   or decision not in ("signal_review_required","offline_only")):
        raise ValueError("冻结要求完整同版本的开发数据且有可解释收益，请先检查合并结果")
    out.mkdir(parents=True,exist_ok=False)
    hashes = [fingerprint(batch) for _,batch in batches]
    atomic(out/"analysis.json", dict(group=m["group"], settings=settings(m), sources=hashes,
                                    complete=complete, decision=decision, pairs=pairs, summary=summary))
    export_csv(out/"trials.csv", rows, pairs)
    files = ["analysis.json","trials.csv"]
    if freeze:
        frozen = dict(settings=settings(m), dev_pairs=len(pairs), sources=hashes,
                      arms=["plain","status"], holdout_sha=fingerprint(plan("all","holdout")))
        atomic(out/"frozen.json",dict(**frozen, sha=fingerprint(frozen)))
        files.append("frozen.json")
    with ZipFile(out/"analysis.zip","w", ZIP_DEFLATED) as bundle:
        for name in files:
            bundle.write(out/name,name)
    full = summary["all"]
    print(m["group"], m["mode"], len(pairs), "pairs", decision, out)
    for arm in ("plain", "status"):
        s = full[arm]
        print(arm, s["strict"], "/", s["n"], "requests", s["requests"], "CNY", s["cost"])
    return decision


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--freeze",action="store_true")
    args = parser.parse_args()
    merge(args.runs, args.out, args.freeze)
