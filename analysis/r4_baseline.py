"""R4.1 public snapshot. No model, credentials or network. Python 3.11+."""
import argparse
import csv
from collections import Counter, defaultdict
import hashlib
import io
import json
from pathlib import Path
import tempfile
import zipfile

from r4.audit import collect, describe

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "eval-runs" / "scale-r4-live-20261217"
CSV = ARCHIVE / "trials.csv"
# No prompts, provider responses, tool arguments, traces, environment or local paths.
TEXT = "stage task_id key condition arm point variant pos status stop primary delivery_mode cache_action".split()
INT = """case seed repeat slot k kib count depth rate raw_tokens main_turns turn_cap
requests ms recovery_calls summary_calls path_searches first_input first_cached
reuse_input reuse_cached input output cached total reasoning""".split()
FLAGS = "valid paired passed result compliant finished process".split()
PRICES = "cost main_cost summary_cost no_discount_cost".split()
FIELDS = TEXT + INT + FLAGS + PRICES
SIZES = dict(boundary=270, orders=216, state=144, cache=54, repo=96, joint=96, holdout=144)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def extract(folder):
    """Verify the private original ZIPs before reading their embedded review packages."""
    with tempfile.TemporaryDirectory() as scratch:
        packs = defaultdict(list)
        for line in (ARCHIVE / "sources.sha256").read_text(encoding="utf8").splitlines():
            digest, name = line.split()
            path = folder / Path(name).name
            require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, "原件摘要不符 " + name)
            with zipfile.ZipFile(path) as z:
                for member in z.namelist():
                    if not member.endswith("/review.zip"):
                        continue
                    manifest = json.loads(z.read(member[:-10] + "manifest.json"))
                    p = Path(scratch) / (manifest["stage"] + "-" + manifest["part"] + ".zip")
                    require(not p.exists(), "重复批次")
                    p.write_bytes(z.read(member))
                    packs[manifest["stage"]].append(p)
        require(packs.keys() == SIZES.keys(), "阶段不完整")
        for stage in SIZES:
            _, rows, _ = collect(packs[stage])
            for r in rows:
                _, result, compliant, finished, process = r["diag"]
                source = dict(r, **r["tokens"], result=result, compliant=compliant,
                              finished=finished, process=process)
                out = {k: source[k] for k in FIELDS}
                for k in FLAGS:
                    out[k] = None if out[k] is None else int(out[k])
                yield out


def encode(rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda r: r["key"]))
    return stream.getvalue()


def load(path=CSV):
    with path.open(encoding="utf8", newline="") as f:
        reader = csv.DictReader(f)
        require(reader.fieldnames == FIELDS, "列名不匹配")
        rows = list(reader)
    for r in rows:
        for k in INT + FLAGS:
            r[k] = int(r[k]) if r[k] else None
        for k in PRICES:
            r[k] = float(r[k]) if r[k] else None
        r["tokens"] = dict(total=r["total"])
    return rows


def check(rows):
    require(Counter(r["stage"] for r in rows) == SIZES, "批次计数异常")
    lookup = {r["key"]: r for r in rows}
    require(len(lookup) == len(rows), "重复键")
    for r in rows:
        key = r["key"]
        require(key == f'{r["task_id"]}/{r["repeat"]}/{r["arm"]}', key)
        require(r["total"] == r["input"] + r["output"] and 0 <= r["cached"] <= r["input"], key)
        amount = (.8*r["input"] - .7*r["cached"] + 2.7*r["output"])/1e6
        require(abs(amount - r["cost"]) < 1e-10, "计价不符 " + key)
        require(r["status"] in ("pass", "fail") and r["passed"] == (r["status"] == "pass"), key)
        if r["valid"]:
            require(r["passed"] == all(r[k] for k in ("result", "compliant", "finished", "process")
                                       if r[k] is not None), key)
        base = lookup[key.rsplit("/", 1)[0] + "/full"]
        require(bool(r["paired"]) == bool(r["valid"] and base["valid"] and r["arm"] != "full"), key)
    holdout = defaultdict(dict)
    for r in rows:
        if r["stage"] == "holdout":
            arm = r["arm"] if r["arm"] in ("full", "adaptive") else "fixed"
            holdout[r["task_id"]][arm] = r
    require(len(holdout) == 48 and all(set(g) == {"full", "fixed", "adaptive"}
                                       for g in holdout.values()), "留验配对不全")
    for g in holdout.values():
        r = g["adaptive"]
        expected = "full" if r["raw_tokens"] <= 3584 else {"log": "indexed", "code": "preview"}[r["point"]]
        require(r["delivery_mode"] == expected, r["key"])
    return holdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--originals", type=Path, help="可选，仅在本地逐包核验私有原件")
    args = parser.parse_args()
    if args.originals:
        require(encode(extract(args.originals)) == CSV.read_text(encoding="utf8"), "公开指标与原件不符")
    rows = load()
    groups = check(rows)
    for stage in SIZES:
        valid = [r for r in rows if r["stage"] == stage and r["valid"]]
        print(stage, f'{sum(x["passed"] for x in valid)}/{len(valid)}',
              "pairs", sum(x["paired"] for x in valid), "CNY", round(sum(x["cost"] for x in valid), 6))
    for size in (2, 8, None):
        for base in ("full", "fixed"):
            pairs = [(g[base], g["adaptive"]) for g in groups.values()
                     if size is None or g["adaptive"]["k"] == size]
            s = describe(pairs)
            print(size or "all", base, "→ adaptive", f'{s["cheaper"]}/{s["both"]}',
                  f'cost/success {s["success_cost"]:+.2%}, median time {s["median_time"]:+.2%}',
                  "95% CI", [f"{v:+.2%}" for v in s["ci95"]["success_cost"]])


if __name__ == "__main__":
    main()
