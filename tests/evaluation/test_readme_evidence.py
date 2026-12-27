"""Keep the historical figure inputs tied to published per-trial evidence after directory moves."""

import csv
from decimal import Decimal
import json
from pathlib import Path

from analysis.rm512_closeout import aggregate


ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "eval-runs"
SUMMARY = json.loads((ROOT / "docs/assets/readme-evidence.json").read_bytes())


def records(relative):
    with (ARCHIVE / relative).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def check_arms(study, rows, tokens, fee):
    arms = SUMMARY[study]["arms"]
    for name, expected in arms.items():
        group = [r for r in rows if r["arm"] == name]
        assert expected == dict(
            trials=len(group),
            passed=sum(int(r["passed"]) for r in group),
            tokens=sum(int(r[tokens]) for r in group),
            requests=sum(int(r["requests"]) for r in group),
            model_fee_cny=str(sum(Decimal(r[fee]) for r in group)),
        )


def test_readme_routing_and_delivery():
    rows = records("scale-r4-live-20261217/trials.csv")
    holdout = [r for r in rows if r["stage"] == "holdout" and r["valid"] == "1"]
    check_arms("r4", holdout, "total", "cost")
    check_arms("rc1", records("controlcode/round1-release-live.csv"), "tokens", "cny")


def test_readme_memory():
    metadata = json.loads((ARCHIVE / "recovery-memory/rm512.json").read_bytes())
    prices = {k: Decimal(str(v)) for k, v in metadata["prices_cny_per_million"].items()}
    main = [r for r in records("recovery-memory/rm512.csv") if r["panel"] == "main"]
    results = aggregate(main, prices)
    for name, expected in SUMMARY["rm512"]["arms"].items():
        arm = results[name]
        assert expected == dict(
            trials=arm["n"],
            passed=arm["strict"],
            tokens=arm["tokens"],
            requests=arm["requests"],
            model_fee_cny=str(arm["cost"]),
        )


def test_paired_holdouts_and_dev12_denominators():
    from docs.assets.build_readme_figures import runtime, systems

    groups = list(runtime())
    assert len(groups) == 8
    assert sum(pair[0].n for *_, pair in groups) == 406
    assert all(a.n == b.n for *_, (a, b) in groups)
    systems_by_name = {name: score for name, _, score in systems()}
    assert systems_by_name["TEA"].calls == 257
    assert systems_by_name["TEA · original"].calls == 304
    assert f"{systems_by_name['TEA'].hit:.2%}" == "92.76%"
    assert sum(s.calls for label, s in systems_by_name.items() if label != "TEA") == 931


def test_readme_system_tables_match_trials_and_figures_are_local():
    from xml.etree import ElementTree
    from docs.assets.build_readme_figures import GROUPS, systems, total

    for lang, suffix in [("", ".zh"), (".en", "")]:
        body = (ROOT / f"README{lang}.md").read_text(encoding="utf-8")
        for name, rows, score in systems():
            if name == "TEA · original":
                continue
            engineering = [r for r in rows if r["group"] in GROUPS[:4]]
            expected = (
                f"{score.result} | {total(engineering, 'passed')}/{len(engineering)} | "
                f"{score.calls} | {score.tokens:,} | {score.hit:.2%} | {score.tokens / score.passed:,.0f}"
            )
            assert expected in body.replace("**", "")
        positions = []
        for figure in ("architecture", "efficiency", "runtime", "rc1", "dev12"):
            path = f"docs/assets/{figure}{suffix}.svg"
            positions.append(body.index(path))
            svg = ElementTree.parse(ROOT / path).getroot()
            assert svg.findtext("{*}title") and svg.findtext("{*}desc")
            assert "¥" not in "".join(svg.itertext())
        assert positions == sorted(positions)
