"""Combine selected R6 dev.2 reviews and one R6.5 review. Never traverse a run directory."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from evals.provenance import fingerprint
from r6.audit import load_batch,settings
from . import VERSION
from .suite import cases,grade


def bundle(paths,out):
    parts = {}
    spec = None
    keys = set()
    for path in paths:
        if path.is_dir():
            if (path/".running").exists():
                raise ValueError("still running")
            path = path/"review.zip"
        with ZipFile(path) as z:
            m = json.loads(z.read("manifest.json"))
            allowed = {"manifest.json","report.json","trials.csv"}
            if m["version"]==VERSION:
                title = "r65"
                r = json.loads(z.read("report.json"))
                if (m["cases"]!=cases() or not r["complete"] or r["manifest_sha"]!=fingerprint(m)
                        or r["rows_sha"]!=fingerprint(r["rows"])
                        or [(x["case"],x["arm"]) for x in r["rows"]]!=
                           [(c["case"],a) for c in cases() for a in ("control","bound")]):
                    raise ValueError("invalid R6.5 review")
                for row,c in zip(r["rows"],[c for c in cases() for _ in range(2)]):
                    want = "none" if row["arm"]=="bound" else c["control_fault"]
                    if grade(c,row["data"])!=want or row["fault"]!=want:
                        raise ValueError("R6.5 grading mismatch")
            else:
                m,rows = load_batch(path)
                if spec is not None and settings(m)!=spec:
                    raise ValueError("incompatible R6 batches")
                spec = settings(m)
                title = "r6-"+m["group"]+"-"+m["part"]
                for row in rows:
                    if row["key"] in keys:
                        raise ValueError("duplicate trial")
                    keys.add(row["key"])
                    allowed.add("rows/"+row["key"]+".json")
            if title in parts or sorted(z.namelist())!=sorted(allowed):
                raise ValueError("unexpected archive contents or duplicate batch")
            parts[title] = path
    if "r65" not in parts:
        raise ValueError("missing R6.5 review")
    out.parent.mkdir(parents=True,exist_ok=True)
    with ZipFile(out,"x",ZIP_DEFLATED) as target:
        for name,path in parts.items():
            target.write(path,name+".zip")
    print(out,sorted(parts))


if __name__=="__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("paths",type=Path,nargs="+")
    p.add_argument("--out",type=Path,required=True)
    a = p.parse_args()
    bundle(a.paths,a.out)
