"""Verify the four public R5 snapshots and print results. No API or private files."""

import argparse
import csv
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[1] / "eval-runs"
# Recorded rows, comparable rows, requests, tokens, CNY on comparable rows
EXPECTED = {
    "r5a-live-20261217": (918, 910, 3490, 32233994, "11.2907639"),
    "r5a5-live-20261218": (672, 672, 2156, 3094473, "2.0667995"),
    "r5b-dev-20261218": (444, 444, 1418, 3843492, "2.6691366"),
    "r5b5-live-20261218": (696, 696, 1326, 3037241, "2.1672758"),
}


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def require(condition, key):
    if not condition:
        raise ValueError(f"Inconsistent public data at {key}")


def total(rows, name):
    return sum(Decimal(row[name]) for row in rows)


def check(folder):
    rows = read(folder / "trials.csv")
    runs = read(folder / "runs.csv")
    counts = Counter(row["batch"] for row in rows)
    require(len(counts) == len(runs) and counts == {row["batch"]: int(row["n"]) for row in runs}, folder)
    require(len(rows) == len({row["key"] for row in rows}), folder)
    blocks = defaultdict(list)
    for row in rows:
        blocks[row["stage"], row["task_id"], row["repeat"]].append(row)
        require(row["valid"] in ("0", "1"), row["key"])
    for block, group in blocks.items():
        require(len({record["arm"] for record in group}) == len(group), block)
        excluded = any(record.get("excluded_reason") in ("error", "interrupted") for record in group)
        require(all(record["valid"] == str(int(not excluded)) for record in group), block)
    valid = [record for record in rows if record["valid"] == "1"]
    for row in valid:
        fields = (
            ("label", "protocol")
            if row.get("cohort") == "classification"
            else ("result", "compliant", "finished", "process")
        )
        require(
            row["status"] == "measured"
            and all(row[field] in ("1", "0") for field in fields)
            and row["passed"] == str(int(all(row[field] == "1" for field in fields))),
            row["key"],
        )
        inp, cached, out = (int(row[key]) for key in ("input", "cached", "output"))
        require(0 <= cached <= inp and inp + out == int(row["total"]), row["key"])
        # Prices in tenths of a yuan per million tokens.
        price = Decimal(8 * (inp - cached) + cached + 27 * out) / 10_000_000
        require(price == Decimal(row["cost"]), row["key"])
    actual = len(rows), len(valid), total(valid, "requests"), total(valid, "total"), total(valid, "cost")
    expected = EXPECTED[folder.name]
    require(actual == (*expected[:4], Decimal(expected[4])), folder)
    print(folder.name, "rows / valid / requests / tokens / CNY", *actual)
    return valid


def breakdown(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["stage"], row.get("cohort", "-"), row["arm"]].append(row)
    for key, items in sorted(groups.items()):
        print(
            " ",
            *key,
            f"{total(items, 'passed')}/{len(items)}",
            "requests",
            total(items, "requests"),
            "CNY",
            total(items, "cost"),
        )


def holdout(rows, reference):
    arms = defaultdict(dict)
    for row in rows:
        if row["stage"] == "holdout":
            arms[row["arm"]][row["task_id"], row["repeat"]] = row
    candidate, control = arms["candidate"], arms[reference]
    require(candidate and candidate.keys() == control.keys(), "holdout")
    delta = [int(candidate[key]["passed"]) - int(control[key]["passed"]) for key in candidate]
    expense = total(candidate.values(), "cost") / total(control.values(), "cost") - 1
    delay = median(int(candidate[key]["ms"]) - int(control[key]["ms"]) for key in candidate)
    print(
        f"  candidate vs {reference}  W/L/T {delta.count(1)}/{delta.count(-1)}/{delta.count(0)}"
        f"  cost {expense:+.2%}  paired median {delay:+g} ms"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--details", action="store_true", help="show stage, cohort and arm totals")
    args = parser.parse_args()
    for name in EXPECTED:
        data = check(ROOT / name)
        if args.details:
            breakdown(data)
        if name.startswith("r5a-"):
            holdout(data, "baseline")
        elif name.startswith("r5b5-"):
            holdout(data, "off")
