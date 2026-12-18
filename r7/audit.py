"""Read review.zip without extraction. Regrade completed batches and pool distinct seeds."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile
from evals.engine import atomic
from evals.provenance import fingerprint
from . import VERSION
from .plan import plan
from .report import summarize,validate


def load(path):
    if path.is_dir():
        if (path/".running").exists():
            raise ValueError("still running")
        path = path/"review.zip"
    with ZipFile(path) as z:
        if len(set(z.namelist()))!=len(z.namelist()):
            raise ValueError("duplicate member")
        m = json.loads(z.read("manifest.json"))
        r = json.loads(z.read("report.json"))
        if (not r["complete"] or m["version"]!=VERSION or m["mode"]!=r["mode"]
                or m["mode"]!=("live" if m["profile"] else "offline")
                or fingerprint(m)!=r["manifest_sha"]):
            raise ValueError("invalid manifest or incomplete measurement")
        jobs = plan(m["part"],m["group"],m["typed"],m["noise"])
        if jobs!=m["jobs"]:
            raise ValueError("different material")
        rows = [json.loads(z.read("rows/"+j["key"]+".json")) for j in jobs]
        if fingerprint(rows)!=r["rows_sha"] or r["n"]!=len(rows):
            raise ValueError("invalid row digest")
        for row,job in zip(rows,jobs):
            validate(row,job,m["profile"])
            if row["unsafe"] or (not (m["profile"] and job["cap"]) and not row["fixture_ok"]):
                raise ValueError("unsafe or unexpected fixture result")
        if m["profile"]:
            ids = sorted(n for row in rows for n in row["attempts"])
            budget = r["budget"]
            if (ids!=list(range(1,budget["attempts"]+1))
                    or sum(row["usage"]["total"] for row in rows if row["requests"])!=budget["charged_tokens"]
                    or any(budget[k] for k in ("pause","unknown","unassigned","missing_requests"))):
                raise ValueError("inconsistent ledger")
        if summarize(rows)!=(r["summary"],r["paired_vs_off"],[]):
            raise ValueError("summary mismatch")
    return m,rows


def merge(paths,out):
    batches = [load(p) for p in paths]
    m = batches[0][0]
    def settings(x):
        return {k:v for k,v in x.items() if k not in ("jobs","revision","part","environment")}
    if any(settings(x)!=settings(m) for x,_ in batches):
        raise ValueError("different versions, mode, group, noise or model settings")
    rows = [r for _,group in batches for r in group]
    keys = {r["key"] for r in rows}
    if len(rows)!=len(keys):
        raise ValueError("duplicate trials")
    full = keys=={j["key"] for j in plan("all",m["group"],m["typed"],m["noise"])}
    summary,pairs,invalid = summarize(rows)
    if invalid:
        raise ValueError("incomplete query pairs")
    out.mkdir(parents=True,exist_ok=False)
    atomic(out/"analysis.json",dict(settings=settings(m),full=full,n=len(rows),
                                    sources=[fingerprint(x) for x,_ in batches],
                                    summary=summary,paired_vs_off=pairs))
    print(m["mode"],len(rows),"all seeds",full,out)
    return full


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("paths",type=Path,nargs="+")
    p.add_argument("--out",type=Path,required=True)
    a = p.parse_args()
    merge(a.paths,a.out)
