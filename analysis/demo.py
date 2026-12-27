"""Run a self-contained offline tour with fresh reports and audited historical data."""

import json
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from lab.results import export
from .round2 import ROOT, DEV, RETEST, SIMILAR, check, review, summarize, total, windows


def run(output, *arguments):
    subprocess.run(
        [sys.executable, "-m", "evals.run", *arguments, "--offline", "--out", str(output)],
        cwd=ROOT,
        stdout=subprocess.DEVNULL,
        check=True,
    )


def main():
    directory = Path("eval-runs/local") / ("demo-" + uuid4().hex[:10])
    base = ROOT / directory
    base.mkdir(parents=True)
    print(f"Reports / 本次输出  {directory}", flush=True)

    print("\n1  Scripted file tasks / 脚本模型操作临时文件")
    run(base / "smoke")
    report = json.loads((base / "smoke/report.json").read_bytes())
    check(report["complete"] and report["summary"]["passed"] == report["summary"]["trials"] == 3, "文件冒烟")
    for trial in report["trials"]:
        print(f"  {trial['id']:<14} {trial['status']}   {trial['execution_path']}")

    print("\n2  Scripted recall / 同一组输入，改变历史保留方式")
    matrix = base / "recall"
    run(
        matrix,
        "matrix",
        "--matrix",
        "lab/first.toml",
        "--only",
        "control",
        "drop",
        "extract",
        "--group",
        "recall",
    )
    rows = export(matrix)
    for arm, expected in (("control", 8), ("drop", 0), ("extract", 8)):
        subset = [r for r in rows if r["arm"] == arm]
        passed = sum(r["status"] == "pass" for r in subset)
        check(
            len(subset) == 8 and passed == expected and all(r["status"] in {"pass", "fail"} for r in subset),
            arm,
        )
        sample = next(r for r in subset if r["id"] == "recall-000")
        answer = json.loads((matrix / sample["outcome"]).read_bytes())["answer"]
        print(f"  {arm:<14} {passed}/8    recall-000  {answer}")

    print("\n3  Archived evidence / 核对历史账本，未调用在线模型")
    batches, pairs = review()
    for label, batch in (("TEA original", DEV), ("TEA retest", RETEST), ("Similar4", SIMILAR)):
        rows = [r for r in batches[batch] if r["system"] == "tea"]
        stats = summarize(rows)
        hit = total(rows, "cached") / total(rows, "input")
        print(
            f"  {label:<14} {stats['success']}/{stats['n']}   {stats['requests']} requests   {stats['tokens']:,} tokens   {hit:.2%} cached input"
        )
    for p in pairs:
        if p["old_passed"] != p["new_passed"]:
            print(f"  {p['case']}   passed turns / 通过轮数   {p['old_turns']} → {p['new_turns']}")
    for name, w in windows(pairs):
        print(f"  {name} ({w['common_turns']})   {w['old_requests']} → {w['new_requests']} requests")


if __name__ == "__main__":
    main()
