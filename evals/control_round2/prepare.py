"""Prepare the public dev pool and restore the three pinned fixture scripts. No trials."""

from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
from urllib.request import urlopen

from .__main__ import ROOT, OUT

REVISION = "6ec7bb89b9342f664a54a6e0a6ea6501d3437cc2"
DEV_HASH = "8312f321838051849d2fa7c6ca071244733a3e90bb517ff6ca8186f722199b5c"
DATA = "princeton-nlp/SWE-bench_Lite"
V2 = "ff79237e9f4542e96deaf676623a6932f281d3d8"


def prepare():
    import duckdb

    fixtures = OUT / "fixtures"
    fixtures.mkdir(parents=True, exist_ok=True)
    for name in ("field_artifacts.py", "field_artifacts_checks.py", "benchmark_bridge.py"):
        content = subprocess.check_output(["git", "show", V2 + ":" + name], cwd=ROOT)
        path = fixtures / name
        if path.exists() and path.read_bytes() != content:
            raise ValueError("fixture differs from pinned source: " + name)
        if not path.exists():
            path.write_bytes(content)

    path = OUT / "dev.parquet"
    if not path.exists():
        url = f"https://huggingface.co/datasets/{DATA}/resolve/{REVISION}/data/dev-00000-of-00001.parquet"
        with urlopen(url, timeout=60) as res:
            content = res.read(120000)
        if sha256(content).hexdigest() != DEV_HASH:
            raise ValueError("unexpected dev download")
        path.write_bytes(content)
    if sha256(path.read_bytes()).hexdigest() != DEV_HASH:
        raise ValueError("unexpected dev file")
    with duckdb.connect() as db:
        result = db.execute(
            "SELECT instance_id, repo, base_commit, problem_statement "
            "FROM read_parquet(?) ORDER BY instance_id",
            [str(path)],
        )
        keys = [column[0] for column in result.description]
        cases = [dict(zip(keys, row)) for row in result.fetchall()]
    if len(cases) != 23 or len({case["instance_id"] for case in cases}) != len(cases):
        raise ValueError("unexpected dev inventory")
    if any(
        not re.fullmatch("[a-f0-9]{40}", case["base_commit"]) or not case["problem_statement"].strip()
        for case in cases
    ):
        raise ValueError("invalid base or empty task")
    output = OUT / "dev-public.json"
    record = dict(dataset=DATA, split="dev", revision=REVISION, source_sha256=DEV_HASH, cases=cases)
    encoded = (json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode()
    if output.exists() and output.read_bytes() != encoded:
        raise ValueError("existing projection differs")
    if not output.exists():
        output.write_bytes(encoded)
    print(
        len(cases),
        "dev cases,",
        len({case["repo"] for case in cases}),
        "repositories",
        "sha256",
        sha256(encoded).hexdigest(),
    )


if __name__ == "__main__":
    prepare()
