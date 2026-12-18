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
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def require(condition, key):
    if not condition:
        raise ValueError(f"Inconsistent public data at {key}")


def total(rows, name):
    return sum(Decimal(r[name]) for r in rows)


def check(folder):
    rows = read(folder / "trials.csv")
    runs = read(folder / "runs.csv")
    counts = Counter(r["batch"] for r in rows)
    require(len(counts) == len(runs) and
            counts == {r["batch"]: int(r["n"]) for r in runs}, folder)
    require(len(rows) == len({r["key"] for r in rows}), folder)
    blocks = defaultdict(list)
    for r in rows:
        blocks[r["stage"], r["task_id"], r["repeat"]].append(r)
        require(r["valid"] in ("0", "1"), r["key"])
    for block, group in blocks.items():
        require(len({r["arm"] for r in group}) == len(group), block)
        excluded = any(r.get("excluded_reason") in ("error", "interrupted") for r in group)
        require(all(r["valid"] == str(int(not excluded)) for r in group), block)
    valid = [r for r in rows if r["valid"] == "1"]
    for r in valid:
        fields = ("label", "protocol") if r.get("cohort") == "classification" else (
            "result", "compliant", "finished", "process")
        require(r["status"] == "measured" and all(r[f] in ("1", "0") for f in fields)
                and r["passed"] == str(int(all(r[f] == "1" for f in fields))), r["key"])
        inp, cached, out = (int(r[k]) for k in ("input", "cached", "output"))
        require(0 <= cached <= inp and inp + out == int(r["total"]), r["key"])
        # Prices in tenths of a yuan per million tokens.
        price = Decimal(8 * (inp - cached) + cached + 27 * out) / 10_000_000
        require(price == Decimal(r["cost"]), r["key"])
    actual = len(rows), len(valid), total(valid, "requests"), total(valid, "total"), total(valid, "cost")
    expected = EXPECTED[folder.name]
    require(actual == (*expected[:4], Decimal(expected[4])), folder)
    print(folder.name, "rows / valid / requests / tokens / CNY", *actual)
    return valid


def breakdown(rows):
    groups = defaultdict(list)
    for r in rows:
        groups[r["stage"], r.get("cohort", "-"), r["arm"]].append(r)
    for key, items in sorted(groups.items()):
        print(" ", *key, f'{total(items, "passed")}/{len(items)}',
              "requests", total(items, "requests"), "CNY", total(items, "cost"))


def holdout(rows, reference):
    arms = defaultdict(dict)
    for r in rows:
        if r["stage"] == "holdout":
            arms[r["arm"]][r["task_id"], r["repeat"]] = r
    a, b = arms["candidate"], arms[reference]
    require(a and a.keys() == b.keys(), "holdout")
    delta = [int(a[k]["passed"]) - int(b[k]["passed"]) for k in a]
    expense = total(a.values(), "cost") / total(b.values(), "cost") - 1
    delay = median(int(a[k]["ms"]) - int(b[k]["ms"]) for k in a)
    print(f"  candidate vs {reference}  W/L/T {delta.count(1)}/{delta.count(-1)}/{delta.count(0)}"
          f"  cost {expense:+.2%}  paired median {delay:+g} ms")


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
