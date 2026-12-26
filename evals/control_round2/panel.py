"""Candidate public dev panel for round-2 preflight. Never loads grading data."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from .__main__ import OUT

PROJECTION_SHA256 = "66e411ded8a350658f307636c785787549b0065ec25d447e9e228accdf8144ed"
DATASET = "princeton-nlp/SWE-bench_Lite"
REVISION = "6ec7bb89b9342f664a54a6e0a6ea6501d3437cc2"
DEV_SHA256 = "8312f321838051849d2fa7c6ca071244733a3e90bb517ff6ca8186f722199b5c"
CANDIDATES = {
    "marshmallow-code__marshmallow-1359": "b40a0f4e33823e6d0f341f7e8684e359a99060d1",
    "pvlib__pvlib-python-1072": "04a523fafbd61bc2e49420963b84ed8e2bd1b3cf",
    "pydicom__pydicom-1256": "49a3da4a3d9c24d7e8427a25048a1c7d5c4f7724",
    "pylint-dev__astroid-1196": "39c2a9805970ca57093d32bbaf0e6a63e05041d8",
    "sqlfluff__sqlfluff-1625": "14e1a23a3166b9a645a16de96f694c77a5d4abb7",
}
PUBLIC_KEYS = {"instance_id", "repo", "base_commit", "problem_statement"}
FIXTURES = ("repo", "article", "slides")
SYSTEMS = ("tea", "pi", "dsh", "mcode")


def validate_projection(record: dict) -> dict[str, dict]:
    if set(record) != {"dataset", "revision", "source_sha256", "split", "cases"}:
        raise ValueError("unexpected top-level projection fields")
    if (record["dataset"], record["revision"], record["source_sha256"], record["split"]) != (
        DATASET,
        REVISION,
        DEV_SHA256,
        "dev",
    ):
        raise ValueError("unexpected development dataset identity")
    rows = record["cases"]
    if not isinstance(rows, list) or len(rows) != 23:
        raise ValueError("unexpected development case count")
    by_id = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != PUBLIC_KEYS:
            raise ValueError("unexpected case fields; only public projection is accepted")
        if any(not isinstance(row[key], str) or not row[key].strip() for key in PUBLIC_KEYS):
            raise ValueError("invalid empty case value")
        if row["instance_id"] in by_id:
            raise ValueError("duplicate case")
        by_id[row["instance_id"]] = row
    if len({current_row["repo"] for current_row in rows}) != 6:
        raise ValueError("unexpected repository count")
    selected = {}
    for instance, base in CANDIDATES.items():
        row = by_id.get(instance)
        if row is None or row["base_commit"] != base:
            raise ValueError("candidate missing or base commit changed: " + instance)
        selected[instance] = dict(row)
    if len({row["repo"] for row in selected.values()}) != len(CANDIDATES):
        raise ValueError("candidate repositories must be distinct")
    return selected


def load_projection(path: Path) -> dict[str, dict]:
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PROJECTION_SHA256:
        raise ValueError("unexpected public projection digest")
    return validate_projection(json.loads(raw))


def manifest(selected: dict[str, dict]) -> dict:
    return {
        "status": "candidate_only_environment_not_validated",
        "projection_sha256": PROJECTION_SHA256,
        "cases": [
            {
                "instance_id": key,
                "repo": row["repo"],
                "base_commit": row["base_commit"],
                "problem_sha256": hashlib.sha256(row["problem_statement"].encode("utf8")).hexdigest(),
            }
            for key, row in selected.items()
        ],
        "fixtures": list(FIXTURES),
        "systems": list(SYSTEMS),
        "planned_runs": (len(selected) + len(FIXTURES)) * len(SYSTEMS),
        "live_runs": 0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CANDIDATES, help="emit one public case, not the pool")
    args = parser.parse_args()
    selected = load_projection(OUT / "dev-public.json")
    value = selected[args.case] if args.case else manifest(selected)
    print(json.dumps(value, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
