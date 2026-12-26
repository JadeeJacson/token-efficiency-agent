"""Exercise only synthetic Dev metadata. No private task identifiers or prompts."""

import contextlib
from decimal import Decimal
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from evals.control_round2.pilot import campaign as runner, runtime


class SelectionTests(unittest.TestCase):
    def test_private_selection_binds_metadata_and_case(self):
        case = dict(id="example", split="dev", group="repository", family="routes", turns=[{}])
        row = dict(
            id="example",
            group="repository",
            family="routes",
            rounds=1,
            source=None,
            sha256=runtime.digest(case),
            public_sha256="test",
        )
        release = dict(pack_sha256="pack", grading_core_sha256="core")
        selection = dict(version="dev-selection-v1", pack="pack", core="core", cases=[row])
        check = lambda **kw: runtime.selection_cases({**selection, **kw}, [case], release)
        self.assertEqual(check(), {"example": "test"})
        for bad in (
            dict(pack="other"),
            dict(core="other"),
            dict(cases=[]),
            dict(cases=[row, row]),
            dict(cases=[dict(row, id="unknown")]),
            dict(cases=[dict(row, rounds=2)]),
            dict(cases=[dict(row, sha256="bad")]),
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                check(**bad)

    def test_rotation_reservation_pause_and_resume(self):
        systems = ["tea", "pi", "dsh", "mcode"]
        rows = runtime.build_schedule(
            [
                dict(id=f"fake-{index}", rounds=2, group="context_pressure" if index < 2 else "repository")
                for index in range(12)
            ],
            systems,
        )
        self.assertEqual([row["system_order"][0] for row in rows], systems * 3)
        plan = dict(cases=rows, planned_trials=48, selection_sha256="a" * 64)
        conf = runner.config(48, plan)
        self.assertEqual((conf.global_max_requests, conf.global_max_total_tokens), (3840, 76800000))
        starts = []

        def trial(system, case, trial_started, **kwargs):
            starts.append((case["id"], system))
            trial_started(Path(f"tea-r2-trial-{len(starts):032x}"))

        def journal(path, event):
            with path.open("a") as stream:
                print(json.dumps(event), file=stream)

        def account(rt, started, quota):
            return dict(started, event="settled", usage=["1", "1", "1"]), {"rounds": []}, []

        rt = SimpleNamespace(
            plan=plan,
            cases={row["id"]: row for row in rows},
            native=SimpleNamespace(trial=trial, grade=None),
            host=SimpleNamespace(
                journal_write=journal,
                for_group=lambda cfg, group: cfg,
                trial_config=lambda cfg, system: system,
                limits=lambda config: ((80, 1200000, Decimal(1)), None),
            ),
        )
        header = dict(event="header", plan=plan)
        with (
            TemporaryDirectory() as temp,
            patch.object(runner, "BATCH", Path(temp) / "pilot"),
            patch.object(runner, "account", side_effect=account),
            patch.object(runner, "export"),
            patch.object(runner, "key_input", return_value="stub"),
            contextlib.redirect_stdout(StringIO()),
        ):
            self.assertNotEqual(runner.receipt_path(rt), runner.RECEIPT)
            runner.campaign(rt, header, Decimal(48), stop_after="fake-3")
            self.assertEqual(len(starts), 16)
            runner.campaign(rt, header, Decimal(19))
            self.assertEqual(len(starts), 16)
            runner.campaign(rt, header, Decimal(48))
            runner.campaign(rt, header, Decimal(48), report_only=True)
            self.assertEqual(starts, runner.schedule(plan))
            self.assertFalse(runner.BATCH.exists())


class SingleCandidateTests(unittest.TestCase):
    def test_tea_only_schedule_and_journals(self):
        cases = [
            dict(id=str(index), rounds=2, group="context_pressure" if index < 2 else "long_horizon")
            for index in range(12)
        ]
        plan = dict(
            cases=runtime.build_schedule(cases, ("tea",)), planned_trials=12, selection_sha256="a" * 64
        )
        self.assertEqual(runner.schedule(plan), [(str(index), "tea") for index in range(12)])
        solo = SimpleNamespace(plan=plan, tea_only=True)
        full = SimpleNamespace(plan=plan, tea_only=False)
        self.assertNotEqual(runner.batch_path(solo), runner.batch_path(full))
        self.assertNotEqual(runner.receipt_path(solo), runner.receipt_path(full))
        cfg = runner.config(12, plan)
        self.assertEqual((cfg.global_max_requests, cfg.global_max_total_tokens), (960, 19200000))

    def test_diagnostics_are_counts_only(self):
        from evals.control_round2.pilot.native import OPERATION_FIELDS, operation_counts

        counts = dict.fromkeys(OPERATION_FIELDS, 0)
        self.assertEqual(operation_counts({"operations": counts}), counts)
        for bad in (
            None,
            {},
            dict(counts, raw="private"),
            dict(counts, read_batches=True),
            dict(counts, verified_writes=-1),
        ):
            with self.assertRaises(ValueError):
                operation_counts({"operations": bad})

    def test_comparison_hides_savings_when_progress_regresses(self):
        from evals.control_round2.pilot.compare import render

        old = dict(
            case="example",
            group="long_horizon",
            planned_turns="2",
            passed_turns="2",
            passed="1",
            cost="0.2",
            total="200",
            requests="4",
            reason="pass",
        )
        new = dict(old, passed_turns="1", passed="0", reason="budget", requests="2")
        version = dict(environment=dict(backend="offline", code="stub"))
        output = StringIO()
        with contextlib.redirect_stdout(output):
            render(dict(versions=version, trials=[old]), dict(versions=version, trials=[new], turns={}))
        self.assertIn("原通过题回退 example", output.getvalue())
        self.assertIn("未达到历史进度", output.getvalue())
        self.assertNotIn("-50.0%", output.getvalue())
