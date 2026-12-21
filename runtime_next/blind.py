"""Keep the key away from reviewers. Input comes from a verified run."""
import argparse
import secrets
from pathlib import Path
from .__main__ import main as audit
from .design import build
from runtime_bench.ledger import load, store
from runtime_bench.matrix import digest, dump


def export(root, out):
    audit(["--audit", str(root)])
    excluded = set(load(root/"summary.json")["excluded"])
    cases, key = [], {}
    for p in sorted((root/"rows").glob("*.json")):
        r = load(p)
        j, data = r["job"], r["data"]
        if j["group"]=="X" and j["pair"] not in excluded and data["needs_review"]:
            from .reuse import get
            m,qs,history=get(j)
            q,rule=qs["review"]
            code=secrets.token_hex(12)
            key[code]=dict(job=j["key"],arm=j["arm"],sha=digest(r))
            cases.append(dict(code=code,history=[line for _,line in history],
                 request=q["prompt"],final=data["outputs"]["review"],rubric=rule["review"],
                 checks=[None]*3,notes=""))
        if j["group"] != "T" or j["pair"] in excluded:
            continue
        t = build(j)
        code = secrets.token_hex(12)
        key[code] = dict(job=j["key"], arm=j["arm"], sha=digest(r))
        cases.append(dict(code=code, history=t.meta["turns"], request=t.prompt, draft=data["draft"],
                          revision=t.meta["follow"], final=data["final"], focus=t.meta["focus"],
                          correct=None, follows_revision=None, useful=None, notes=""))
    if not cases:
        raise ValueError("no complete dialogue blocks")
    secrets.SystemRandom().shuffle(cases)
    out.mkdir(parents=True, exist_ok=False)
    store(out/"private-key.json", key)
    (out/"review.jsonl").write_text("".join(dump(c)+"\n" for c in cases), encoding="utf-8")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("root", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    export(args.root, args.out)
