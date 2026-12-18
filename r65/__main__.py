"""R6.5 is offline only. No profile or network needed."""
import argparse
import csv
from collections import Counter
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED

from evals.engine import atomic
from evals.provenance import environment, fingerprint, revision, sources
from . import VERSION
from .suite import cases, experiment, grade


def run(root=None):
    rows = []
    for case in cases():
        for arm in ("control","bound"):
            data = experiment(case["group"],case["condition"],arm)
            fault = grade(case,data)
            expected = case["control_fault"] if arm == "control" else "none"
            rows.append(dict(case=case["case"],arm=arm,group=case["group"],fault=fault,
                             expected=expected,strict=fault=="none",fixture_ok=fault==expected,
                             effects=len(data["effects"]),decision=data["decision"],data=data))
    complete = all(r["fixture_ok"] for r in rows)
    summary = {a:dict(Counter(r["fault"] for r in rows if r["arm"]==a))
               for a in ("control","bound")}
    print("R6.5 offline",len(rows),"complete",complete,summary)
    if root:
        root.mkdir(parents=True,exist_ok=False)
        manifest = dict(version=VERSION,mode="offline",cases=cases(),environment=environment(),
                        revision=revision(),implementation=sources("r65/__init__.py","r65/suite.py",
                                                                  "r65/__main__.py","r65/catalog.csv"))
        atomic(root/"manifest.json",manifest)
        atomic(root/"report.json",dict(complete=complete, summary=summary, rows=rows,
                                       manifest_sha=fingerprint(manifest), rows_sha=fingerprint(rows)))
        with (root/"trials.csv").open("w",encoding="utf-8-sig",newline="") as f:
            writer = csv.DictWriter(f,[k for k in rows[0] if k!="data"],extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        with ZipFile(root/"review.zip","x",ZIP_DEFLATED) as z:
            for name in ("manifest.json","report.json","trials.csv"):
                z.write(root/name,name)
    return 0 if complete else 1


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--offline", action="store_true")
    p.add_argument("--out",type=Path)
    a = p.parse_args()
    if a.offline and not a.out:
        p.error("--offline requires a new --out directory")
    if a.offline:
        raise SystemExit(run(a.out))
    print("R6.5 preview",len(cases()),"cases",2*len(cases()),"trials, 0 API requests")
