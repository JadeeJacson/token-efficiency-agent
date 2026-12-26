import unittest
from collections import Counter
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from .accounting_selfset_run import (
    build_plan,
    ready_for_case,
    settle,
    limits,
    grade_case,
    campaign,
    eligibility,
)


class SelfsetChecks(unittest.TestCase):
    def test_balanced_and_metadata_only(self):
        cases = []
        for group in ("repair", "evidence", "revision", "recovery"):
            for number in range(4):
                cases.append(
                    dict(
                        id=f"{group}-{number}",
                        group=group,
                        tier="basic",
                        initial={"a.txt": "PRIVATE"},
                        turns=[
                            dict(
                                prompt="PRIVATE",
                                allowed_paths=["a.txt"],
                                external_changes_before={},
                                expected_files={"a.txt": "PRIVATE"},
                            )
                        ],
                    )
                )
        plan = build_plan(cases, "dev")
        self.assertTrue(plan["complete"])
        self.assertEqual(plan["planned_trials"], 64)
        self.assertNotIn("PRIVATE", str(plan))
        for index in range(4):
            self.assertEqual(
                len(set(Counter(case["system_order"][index] for case in plan["cases"]).values())), 1
            )
        self.assertFalse(build_plan(cases, "holdout")["complete"])

    def test_fixed_reserve_and_settlement(self):
        local_quota = (10, 200000, Decimal("2"))
        global_quota = (40, 800000, Decimal("8"))
        self.assertTrue(ready_for_case((0, 0, Decimal(0)), local_quota, global_quota))
        self.assertFalse(ready_for_case((1, 0, Decimal(0)), local_quota, global_quota))
        report = dict(
            mode="live",
            journal_archived_verified=True,
            trusted_journal_volume_retained=True,
            meter=dict(
                audit=dict(
                    requires_audit=False,
                    unresolved=[],
                    settled=1,
                    requests=1,
                    known_tokens=99,
                    known_amount="0.01",
                )
            ),
        )
        self.assertEqual(settle(report, local_quota), (1, 99, Decimal(".01")))
        for kw in (
            dict(known_amount="NaN"),
            dict(known_tokens=200001),
            dict(requires_audit=True),
            dict(unresolved=[{}]),
            dict(settled=0),
        ):
            modified = dict(report, meter=dict(audit=dict(report["meter"]["audit"], **kw)))
            with self.assertRaises(ValueError):
                settle(modified, local_quota)

    def test_holdout_confirmation_and_unsupported(self):
        with self.assertRaises(ValueError):
            campaign(
                SimpleNamespace(live=True, confirm_live=True, split="holdout", confirm_holdout=False),
                [],
                {"complete": True},
            )
        with self.assertRaises(ValueError):
            campaign(SimpleNamespace(live=False, confirm_live=False), [], {})
        self.assertEqual(eligibility(dict(turns=[dict(expected_reply="a")])), "unsupported_final_reply")
        self.assertEqual(
            eligibility(dict(turns=[dict(external_changes_before={"a": None})])),
            "unsupported_external_deletion",
        )

    def test_grade_preserves_utf8_crlf(self):
        case = dict(turns=[{}])
        with patch("evals.control_round2.accounting_selfset_run.grade", return_value=[]) as mock:
            self.assertEqual(grade_case(case, 0, None, {"a": b"x\r\n"}, {"a": b"y\r\n"}), [])
            self.assertEqual(mock.call_count, 1)
            self.assertEqual(mock.call_args.args, ({}, {"a": "x\r\n"}, {"a": "y\r\n"}))
            self.assertEqual(mock.call_args.kwargs["reply"], "")
            callback = mock.call_args.kwargs["test_runner"]
            from .accounting_selfset_run import PINNED_IMAGES

            with patch(
                "evals.control_round2.accounting_selfset_run.isolated_tests", return_value=[]
            ) as isolated:
                self.assertEqual(callback({"a": "y\r\n"}, "assert True"), [])
                isolated.assert_called_once_with(
                    {"a": "y\r\n"}, "assert True", image=PINNED_IMAGES["tea-r2:probe"]
                )
        self.assertEqual(grade_case(case, 0, None, {}, {"a": b"\xff"}), ["non_utf8_artifact"])

    def test_live_global_limits(self):
        args = SimpleNamespace(
            live=True,
            confirm_live=True,
            endpoint="https://example.invalid/chat/completions",
            model="placeholder",
            trial_timeout=600,
            max_requests=10,
            max_total_tokens=200000,
            max_cost="2",
            price_input="1",
            price_cached="0",
            price_output="2",
            global_max_requests=40,
            global_max_total_tokens=800000,
            global_max_cost="8",
        )
        self.assertEqual(limits(args), ((10, 200000, Decimal(2)), (40, 800000, Decimal(8))))
        args.global_max_requests = 39
        with self.assertRaises(ValueError):
            limits(args)


if __name__ == "__main__":
    unittest.main()
