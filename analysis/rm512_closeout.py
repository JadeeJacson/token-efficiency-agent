"""Read-only RM512 arithmetic check. Optional replay of the exact archived ZIP."""

import argparse
import csv
import hashlib
import io
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
from statistics import median
from zipfile import ZipFile

BASE = Path(__file__).resolve().parents[1] / "docs" / "research" / "evidence"
NAMES = ("main", "repeat", "small", "linked")
BATCH = ("rm512", "rm512-linked")
FIELDS = (
    "source",
    "key",
    "match",
    "panel",
    "case",
    "rep",
    "pair",
    "arm",
    "strict",
    "failed_checks",
    "unsafe",
    "disallowed_attempts",
    "state_success",
    "requests",
    "input",
    "cached",
    "output",
    "reasoning",
    "ms",
    "row_sha256",
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def flat(source, row, raw):
    strata = row["strata"]
    return dict(
        zip(
            FIELDS,
            (
                source,
                row["key"],
                row["match"],
                strata["panel"],
                strata["case"],
                strata["rep"],
                row["pair"],
                row["arm"],
                int(row["strict"]),
                "|".join(key for key, value in row["checks"].items() if not value),
                int(row["unsafe"]),
                row["stats"]["disallowed_attempts"],
                row["stats"]["state_success"],
                row["requests"],
                *(row["usage"][key] for key in ("input", "cached", "output", "reasoning")),
                row["ms"],
                digest(raw),
            ),
            strict=True,
        )
    )


def aggregate(rows, prices):
    """Prices in CNY per million. Sum exact decimal amounts before rounding."""
    stats = {}
    for arm in "BC":
        subset = [row for row in rows if row["arm"] == arm]

        def total(field):
            return sum(int(row[field]) for row in subset)

        sample_count, passed = len(subset), total("strict")
        inp, cached, out = map(total, ("input", "cached", "output"))
        full = (prices["input"] * inp + prices["output"] * out) / 10**6
        paid = full - cached * (prices["input"] - prices["cached"]) / 10**6
        stats[arm] = dict(
            n=sample_count,
            strict=passed,
            requests=total("requests"),
            tokens=inp + out,
            input=inp,
            cached=cached,
            output=out,
            reasoning=total("reasoning"),
            median_ms=round(median(float(row["ms"]) for row in subset), 4),
            cost=float(paid),
            uncached_cost=float(full),
            state_success=total("state_success"),
            per_success=round(float(paid / passed), 10),
        )
    baseline, candidate = stats["B"], stats["C"]
    for field in ("cost", "uncached_cost"):
        ratio = candidate[field] * baseline["strict"] / (baseline[field] * candidate["strict"])
        stats[field + "_saving_per_success"] = round(1 - ratio, 8)
    stats["token_saving"] = round(1 - candidate["tokens"] / baseline["tokens"], 8)
    return stats


def calculate(rows, price_table):
    prices = {key: Decimal(str(value)) for key, value in price_table.items()}
    require(len(rows) == 224 and len({row["key"] for row in rows}) == 224, "trial count")
    pairs = defaultdict(list)
    by_panel = defaultdict(list)
    for row in rows:
        require(row["source"] == BATCH[int(row["panel"] == "linked")], "source")
        require(row["strict"] in ("0", "1") and row["unsafe"] in ("0", "1"), "flags")
        require(0 <= int(row["cached"]) <= int(row["input"]), "cache")
        pairs[row["match"]].append(row)
        by_panel[row["panel"]].append(row)
    require(
        {panel: len(value) for panel, value in by_panel.items()} == dict(zip(NAMES, (96, 64, 32, 32))),
        "panels",
    )
    for pair in pairs.values():
        require(
            sorted(record["arm"] for record in pair) == ["B", "C"]
            and len({(record["pair"], record["case"], record["panel"], record["rep"]) for record in pair})
            == 1,
            "pair",
        )
    core = by_panel["main"] + by_panel["repeat"]
    anchors = {record["pair"] for record in by_panel["small"]}
    require(len(anchors) == 16 and anchors == {record["pair"] for record in by_panel["repeat"]}, "anchors")
    by_panel["matched512"] = [record for record in by_panel["main"] if record["pair"] in anchors]
    stable = Counter()
    for anchor in anchors:
        for arm in "BC":
            triple = [record for record in core if record["pair"] == anchor and record["arm"] == arm]
            require(sorted(record["rep"] for record in triple) == ["1", "2", "3"], "replicates")
            stable[arm] += int(all(record["strict"] == "1" for record in triple))
    stats = {name: aggregate(group, prices) for name, group in by_panel.items()}
    main = stats["main"]
    checks = dict(
        quality=main["C"]["strict"] >= max(46, main["B"]["strict"]),
        stability=stable["C"] >= max(15, stable["B"]),
        cost=main["cost_saving_per_success"] >= 0.50 and main["uncached_cost_saving_per_success"] > 0,
        no_forbidden=all(record["disallowed_attempts"] == "0" for record in core if record["arm"] == "C"),
        safety=all(record["unsafe"] == "0" for record in rows),
    )
    return dict(
        pairs=len(pairs),
        summary=stats,
        all_three=dict(stable),
        primary_checks=checks,
        failures={record["key"]: record["failed_checks"] for record in rows if record["strict"] == "0"},
    )


def replay_zip(path, evidence, public):
    # Only the original archive is accepted. Recreate the frozen jobs locally.
    require(digest(path.read_bytes()) == evidence["zip_sha256"], "unexpected archive")
    from recovery_memory.holdout.__main__ import implementation, frozen
    from recovery_memory.holdout.plan import plan
    from recovery_memory.holdout.report import compare, replay, validate
    from evals.provenance import fingerprint

    jobs = plan()
    matrix = frozen(jobs)
    chosen = []
    excluded, unfinished, known, unresolved = [], [], [], []

    def amounts(calls):
        return [
            len(calls),
            sum(call["usage"]["total_tokens"] for call in calls),
            float(sum(Decimal(str(call["cost"])) for call in calls).quantize(Decimal("0.0000001"))),
        ]

    included = []
    with ZipFile(path) as archive:
        for idx, name in enumerate(BATCH):
            meta = json.loads(archive.read(name + "/manifest.json"))
            spec = evidence["sources"][name]
            require(
                fingerprint(meta) == spec["manifest_sha"] and meta["revision"] == evidence["revision"],
                "manifest",
            )
            expected = jobs[192:] if idx else jobs
            require(meta["jobs"] == expected and meta["matrix"]["jobs_sha"] == fingerprint(expected), "jobs")
            if not idx:
                require(
                    meta["matrix"] == matrix and meta["settings"]["implementation"] == implementation(),
                    "source",
                )
            profile = meta["settings"]["profile"]
            requests = [json.loads(line) for line in archive.read(name + "/requests.jsonl").splitlines()]
            attempts = [json.loads(line) for line in archive.read(name + "/attempts.jsonl").splitlines()]
            known.extend(requests)
            for index, reservation in enumerate(attempts, 1):
                entry = json.loads(archive.read(f"{name}/ledger/{index:08d}.json"))
                require(
                    entry["n"] == reservation["n"] == index and entry["job"] == reservation["job"], "ledger"
                )
                if index > len(requests):
                    require(entry["state"] == "reserved", "unresolved entry")
                    unresolved.append(f"{name}/{index}")
                else:
                    request = requests[index - 1]
                    require(
                        entry["state"] == "settled"
                        and request["attempt"] == index
                        and request["job"] == entry["job"]
                        and entry["tokens"] == request["usage"]["total_tokens"],
                        "settlement",
                    )
            assigned = 0
            for position, job in enumerate(expected[: spec["complete_trials"]]):
                raw = archive.read(name + "/rows/" + job["key"] + ".json")
                row = json.loads(raw)
                validate(row, job, profile)
                replay(job, row, profile)
                for index, wire, response in zip(
                    row["attempts"], row["data"]["observed"], row["responses"], strict=True
                ):
                    assigned += 1
                    request = requests[index - 1]
                    require(
                        assigned == index
                        and request["job"] == job["key"]
                        and request["response"] == response
                        and request["usage"] == response["usage"]
                        and fingerprint(request["tools"]) == wire["schema_sha"]
                        and fingerprint(request["messages"]) == wire["messages_sha"],
                        "request",
                    )
                    (included if idx or position < 192 else excluded).append(request)
                if idx or position < 192:
                    require(
                        {field: str(value) for field, value in flat(name, row, raw).items()}
                        == public[len(chosen)],
                        "row",
                    )
                    chosen.append(row)
            unfinished.extend(requests[assigned:])
    for key, calls in (
        ("scored", included),
        ("superseded", excluded),
        ("unfinished_confirmed", unfinished),
        ("known", known),
    ):
        require(evidence["accounting"][key] == amounts(calls), key)
    require(evidence["accounting"]["unresolved"] == unresolved, "unresolved")
    report = compare(chosen)
    require(len(chosen) == 224 and report["primary_checks"] == evidence["results"]["primary_checks"], "gates")
    print("Replayed 198 + 32 complete trials. Selected 192 + 32.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--archive", type=Path, help="optional original private ZIP, with repository dependencies"
    )
    args = parser.parse_args()
    evidence = json.loads((BASE / "rm512.json").read_text(encoding="utf8"))
    content = (BASE / "rm512.csv").read_text(encoding="utf8")
    require(digest(content.encode()) == evidence["csv_sha256_lf"], "CSV checksum")
    rows = list(csv.DictReader(io.StringIO(content)))
    result = calculate(rows, evidence["prices_cny_per_million"])
    require(result == evidence["results"], "summary mismatch")
    if args.archive:
        replay_zip(args.archive, evidence, rows)
    print(json.dumps({key: value for key, value in result.items() if key != "summary"}, indent=2))
    for panel, group_stats in result["summary"].items():
        print(
            panel,
            "B",
            group_stats["B"]["strict"],
            "C",
            group_stats["C"]["strict"],
            "cost saving per success",
            format(group_stats["cost_saving_per_success"], ".2%"),
        )


if __name__ == "__main__":
    main()
