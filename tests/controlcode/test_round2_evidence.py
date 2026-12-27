"""公开报表回归。验证计算与跨批可比条件，不访问模型或私有题库。"""

from decimal import Decimal

import pytest

from analysis.round2 import (
    DATA,
    DEV,
    RETEST,
    SIMILAR,
    read_rows,
    review,
    summarize,
    verify_bill,
    verify_summary,
    windows,
)


@pytest.fixture(scope="module")
def results():
    return review()


def test_dev12_totals_and_outcome_changes(results):
    batches, pairs = results
    assert summarize(batches[DEV])["requests"] == 931
    base = summarize([row for row in batches[DEV] if row["system"] == "tea"])
    current = summarize(batches[RETEST])
    assert (base["success"], base["requests"], base["total_cost"]) == (10, 304, Decimal("1.6197878"))
    assert (current["success"], current["requests"], current["total_cost"]) == (11, 257, Decimal("1.2895381"))
    assert {row["case"] for row in pairs if row["new_passed"] > row["old_passed"]} == {"D-P04", "S-H01"}
    assert {row["case"] for row in pairs if row["new_passed"] < row["old_passed"]} == {"S-H02"}
    assert {row["case"] for row in batches[SIMILAR]}.isdisjoint(row["case"] for row in batches[DEV])


def test_different_windows_cannot_be_substituted(results):
    _, pairs = results
    views = dict(windows(pairs))
    assert [(row["common_turns"], row["old_requests"], row["new_requests"]) for row in views.values()] == [
        (37, 258, 237),
        (10, 92, 70),
        (21, 130, 141),
    ]
    assert next(row["common_turns"] for row in pairs if row["case"] == "S-H02") == 3
    for batch, expected in ((DEV, 15), (RETEST, 14)):
        requests = read_rows(DATA / batch, "requests")
        assert sum(int(row["repeated_read_args"]) for row in requests if row["system"] == "tea") == expected


def test_mismatched_price_and_aggregate_are_rejected():
    record = read_rows(DATA / RETEST, "usage")[0]
    prices = {"input": Decimal("0.8"), "cached": Decimal("0.1"), "output": Decimal("2.7")}
    with pytest.raises(ValueError, match="账本"):
        verify_bill({**record, "amount": "0"}, prices)
    summary = read_rows(DATA / RETEST, "summary")
    summary[0]["success"] = "0"
    with pytest.raises(ValueError, match="汇总不符"):
        verify_summary(read_rows(DATA / RETEST, "trials"), summary)
