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

from evals.r4.audit import collect, describe

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "eval-runs" / "scale-r4-live-20261217"
CSV = ARCHIVE / "trials.csv"
# No prompts, provider responses, tool arguments, traces, environment or local paths.
TEXT = (
    "stage task_id key condition arm point variant pos status stop primary delivery_mode cache_action".split()
)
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
            with zipfile.ZipFile(path) as archive:
                for member in archive.namelist():
                    if not member.endswith("/review.zip"):
                        continue
                    manifest = json.loads(archive.read(member[:-10] + "manifest.json"))
                    review_path = Path(scratch) / (manifest["stage"] + "-" + manifest["part"] + ".zip")
                    require(not review_path.exists(), "重复批次")
                    review_path.write_bytes(archive.read(member))
                    packs[manifest["stage"]].append(review_path)
        require(packs.keys() == SIZES.keys(), "阶段不完整")
        for stage in SIZES:
            _, rows, _ = collect(packs[stage])
            for row in rows:
                _, result, compliant, finished, process = row["diag"]
                source = dict(
                    row,
                    **row["tokens"],
                    result=result,
                    compliant=compliant,
                    finished=finished,
                    process=process,
                )
                out = {field: source[field] for field in FIELDS}
                for key in FLAGS:
                    out[key] = None if out[key] is None else int(out[key])
                yield out


def encode(rows):
    stream = io.StringIO()
    writer = csv.DictWriter(stream, FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(sorted(rows, key=lambda row: row["key"]))
    return stream.getvalue()


def load(path=CSV):
    with path.open(encoding="utf8", newline="") as stream:
        reader = csv.DictReader(stream)
        require(reader.fieldnames == FIELDS, "列名不匹配")
        rows = list(reader)
    for row in rows:
        for key in INT + FLAGS:
            row[key] = int(row[key]) if row[key] else None
        for key in PRICES:
            row[key] = float(row[key]) if row[key] else None
        row["tokens"] = dict(total=row["total"])
    return rows


def check(rows):
    require(Counter(row["stage"] for row in rows) == SIZES, "批次计数异常")
    lookup = {row["key"]: row for row in rows}
    require(len(lookup) == len(rows), "重复键")
    for row in rows:
        key = row["key"]
        require(key == f"{row['task_id']}/{row['repeat']}/{row['arm']}", key)
        require(row["total"] == row["input"] + row["output"] and 0 <= row["cached"] <= row["input"], key)
        amount = (0.8 * row["input"] - 0.7 * row["cached"] + 2.7 * row["output"]) / 1e6
        require(abs(amount - row["cost"]) < 1e-10, "计价不符 " + key)
        require(row["status"] in ("pass", "fail") and row["passed"] == (row["status"] == "pass"), key)
        if row["valid"]:
            require(
                row["passed"]
                == all(
                    row[field]
                    for field in ("result", "compliant", "finished", "process")
                    if row[field] is not None
                ),
                key,
            )
        base = lookup[key.rsplit("/", 1)[0] + "/full"]
        require(bool(row["paired"]) == bool(row["valid"] and base["valid"] and row["arm"] != "full"), key)
    holdout = defaultdict(dict)
    for row in rows:
        if row["stage"] == "holdout":
            arm = row["arm"] if row["arm"] in ("full", "adaptive") else "fixed"
            holdout[row["task_id"]][arm] = row
    require(
        len(holdout) == 48
        and all(set(arm_rows) == {"full", "fixed", "adaptive"} for arm_rows in holdout.values()),
        "留验配对不全",
    )
    for arm_rows in holdout.values():
        row = arm_rows["adaptive"]
        expected = (
            "full" if row["raw_tokens"] <= 3584 else {"log": "indexed", "code": "preview"}[row["point"]]
        )
        require(row["delivery_mode"] == expected, row["key"])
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
        valid = [row for row in rows if row["stage"] == stage and row["valid"]]
        print(
            stage,
            f"{sum(trial['passed'] for trial in valid)}/{len(valid)}",
            "pairs",
            sum(trial["paired"] for trial in valid),
            "CNY",
            round(sum(trial["cost"] for trial in valid), 6),
        )
    for size in (2, 8, None):
        for base in ("full", "fixed"):
            pairs = [
                (arm_rows[base], arm_rows["adaptive"])
                for arm_rows in groups.values()
                if size is None or arm_rows["adaptive"]["k"] == size
            ]
            summary = describe(pairs)
            print(
                size or "all",
                base,
                "→ adaptive",
                f"{summary['cheaper']}/{summary['both']}",
                f"cost/success {summary['success_cost']:+.2%}, median time {summary['median_time']:+.2%}",
                "95% CI",
                [f"{value:+.2%}" for value in summary["ci95"]["success_cost"]],
            )


if __name__ == "__main__":
    main()
