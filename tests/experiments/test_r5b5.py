"""R5B.5: synthetic tasks and mocked metered transport only."""

from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import httpx

from agent.config import Profile
from agent.model import Reply, ToolCall
from agent.session import Session
from evals.pilot.cases import dump
from evals.r5b5.__main__ import main, parser
from evals.r5b5.audit import collect
from evals.r5b5.dev import run as queue
from evals.r5b5.hooks import classify, exact_decision, receipt_values
from evals.r5b5.runtime import Delivery, Model
from evals.r5b5.suite import ARMS, EXAMPLE, plan, public, save, validate


def run(*args):
    with redirect_stdout(StringIO()):
        return main(parser().parse_args(list(map(str, args))))


class Study(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def actor(self, stage, case, arm, script=None):
        jobs, tasks = plan(stage, "first")
        job = next(trial_job for trial_job in jobs if trial_job["case"] == case and trial_job["arm"] == arm)
        task = tasks[job["task_id"]]
        view = public(task, job["policy"]["source"])
        self.assertNotIn("gold", view)
        model = Model(job, {}, None, self.root, 8192)
        agent = Delivery(model, Session(self.root), job, view)
        model.pilot, model.task = agent, task
        if script is not None:
            model.fixture = Mock(side_effect=script)
        agent.play(view)
        return agent

    def test_paired_splits(self):
        save(self.root / "catalog.csv")
        saved = Path(__file__).resolve().parents[2] / "evals" / "r5b5/catalog.csv"
        self.assertEqual(
            saved.read_text(encoding="utf8"), (self.root / "catalog.csv").read_text(encoding="utf8")
        )
        for stage, count in zip(ARMS, (216, 156, 84, 120, 120)):
            jobs, tasks = plan(stage)
            self.assertEqual(len(jobs), count)
            self.assertEqual(len({job["key"] for job in jobs}), count)
            self.assertCountEqual(jobs, plan(stage, "first")[0] + plan(stage, "rest")[0])
            for task in tasks.values():
                self.assertNotIn("contract", public(task, "raw"))
                self.assertNotIn("gold", public(task, "provided"))
        with self.assertRaises(ValueError):
            validate(dict(EXAMPLE, gate="false"))
        with self.assertRaises(ValueError):
            run("holdout", "--live", "--window", 1000000)

    def test_classification_does_not_execute_or_credit_invalid(self):
        mock = Mock(profiles={"base": True})
        data = dict(prior=None, prompt="只回复文本。")
        mock.call.return_value = Reply("<tool_call>Read</tool_call>", [])
        self.assertEqual(classify("raw", data, mock), ("unknown", False, "invalid_output"))
        mock.call.return_value = Reply("", [ToolCall("x", "write", {"label": "file"})])
        self.assertFalse(classify("typed", data, mock)[1])
        mock.call.return_value = Reply("", [ToolCall("x", "submit_contract", {"label": "text"})])
        self.assertEqual(classify("typed", data, mock)[:2], ("text", True))
        self.assertEqual(json.loads(mock.call.call_args.args[1][1]["content"])["current"], data["prompt"])
        mock.call.return_value = Reply("unknown", [])
        self.assertEqual(classify("isolated", data, mock)[:2], ("unknown", True))
        mock.call.reset_mock()
        self.assertEqual(classify("hybrid", data, mock)[0], "text")
        mock.call.assert_not_called()

    def test_file_faults_and_no_repair_of_clean(self):
        for case, expected in (
            ("inject_missing", [0, 1, 1, 1]),
            ("inject_duplicate", [0, 0, 1, 1]),
            ("inject_wrong", [0, 0, 0, 1]),
            ("control_text", [0] * 4),
            ("control_ok", [0] * 4),
        ):
            states = [self.actor("stop", case, arm) for arm in ARMS["stop"]]
            self.assertEqual(len({state.initial_sha for state in states}), 1)
            self.assertEqual([int("Stop" in state.hooks.sent) for state in states], expected)
        self.assertIsNone(receipt_values(["X", "Y"], ["X = 'A'\nY = 'B'\nY = 'C'"]))
        self.assertIsNone(receipt_values(["X", "Y"], ["X_OLD = 'A'\nY = 'B'"]))

    def test_once_and_final_only(self):
        bad = self.actor("stop", "inject_missing", "verified", [Reply("还是没写", [])])
        self.assertEqual(bad.model.fixture.call_count, 1)
        self.assertEqual(bad.first["report"], bad.last["report"])
        cutoff = self.actor("stop", "simple", "verified", [Reply("", [], finish_reason="length")])
        self.assertNotIn("Stop", cutoff.hooks.sent)
        self.assertEqual(cutoff.stop_reason, "length")

    def test_literal_requires_exact_id_and_no_ambiguity(self):
        first_agent = self.actor("copy", "inject_swap", "shape")
        self.assertNotIn("Stop", first_agent.hooks.sent)
        second_agent = self.actor("copy", "inject_swap", "match")
        self.assertIn("Stop", second_agent.hooks.sent)
        copy_agent = self.actor("copy", "inject_swap", "direct")
        self.assertTrue(copy_agent.direct)
        self.assertNotEqual(copy_agent.first["reply"], copy_agent.last["reply"])
        self.assertEqual(copy_agent.last["reply"], copy_agent.model.task["gold"])
        self.assertEqual(len(copy_agent.model.calls), 0)
        self.assertFalse(self.actor("copy", "control_no_receipt", "direct").direct)
        events = [
            dict(ok=True, key="lookup", record="x", returned_value=value) for value in ["VAAAA", "VBBBB"]
        ]
        self.assertIsNone(exact_decision("direct", "V", "x", 5, events)[2])
        self.assertIsNone(exact_decision("direct", "V", "z", 5, events)[2])

    def test_joint_effects_and_unauthorized_output(self):
        for arm in ARMS["joint"]:
            agent = self.actor("joint", "C8H", arm)
            self.assertEqual(len(agent.model.calls[0]["tools"]), 2 if arm in ("gate", "both") else 4)
            self.assertEqual(len(agent.model.calls[1]["tools"]), 4)
            self.assertEqual("Evidence" in agent.hooks.sent, arm in ("hooks", "both"))
        join_agent = self.actor("joint", "forbid", "both")
        join_agent._build_messages()
        self.assertTrue(
            join_agent._execute(ToolCall("a", "write", dict(path="report.json", content="{}")), 1).startswith(
                "Error:"
            )
        )
        self.assertIsNone(join_agent.report)

    def test_offline_queue_resume(self):
        path = self.root / "queue"
        with (
            patch("evals.r5b5.__main__.load_config", side_effect=AssertionError()),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(queue(["--out", str(path)]), 0)
            self.assertFalse(path.exists())
            args = ["--offline", "--out", str(path), "--part", "first"]
            self.assertEqual(queue(args), 0)
            self.assertEqual(queue(args + ["--resume"]), 0)
            with ZipFile(path / "dev-review.zip") as archive:
                self.assertEqual(len(archive.namelist()), 4)
            self.assertFalse((path / "holdout").exists())
            with self.assertRaises(ValueError):
                collect([path / "copy"])
            self.assertEqual(run("holdout", "--offline", "--out", self.root / "validation"), 0)

    def test_live_wire_including_partial_ledger(self):
        cfg = Profile(
            "mock",
            "https://example.invalid/v1",
            "demo",
            "unused",
            prices=dict(input=0.8, cached=0.1, output=2.7),
        )
        ctor = httpx.Client

        def respond(req):
            payload = json.loads(req.content)
            msg = dict(role="assistant", content="text")
            if (payload.get("tools") or [None])[0] and payload["tools"][0]["function"][
                "name"
            ] == "submit_contract":
                msg.update(
                    content="",
                    tool_calls=[
                        dict(
                            id="c",
                            type="function",
                            function=dict(name="submit_contract", arguments=dump({"label": "text"})),
                        )
                    ],
                )
            return httpx.Response(
                200,
                json=dict(
                    model="demo",
                    usage=dict(
                        prompt_tokens=400,
                        completion_tokens=10,
                        total_tokens=410,
                        prompt_tokens_details=dict(cached_tokens=0),
                    ),
                    choices=[
                        dict(message=msg, finish_reason="tool_calls" if "tool_calls" in msg else "stop")
                    ],
                ),
            )

        def client(*args, **kw):
            return ctor(*args, **kw, transport=httpx.MockTransport(respond))

        with (
            patch("evals.r5b5.__main__.get_profile", return_value=cfg),
            patch("evals.r5b5.__main__.load_config", return_value={}),
            patch("agent.model.httpx.Client", client),
        ):
            for stage in ("extract", "stop", "copy", "joint"):
                folder = self.root / stage
                args = [stage, "--live", "--part", "first", "--window", 1000000, "--out", folder]
                self.assertEqual(run(*args), 0)
                report = collect([folder])
                self.assertEqual(report["included"], len(plan(stage, "first")[0]))
                if stage == "joint":
                    self.assertEqual(len(report["interactions"]), 11)
                if stage == "extract":
                    self.assertTrue(all(item["protocol"] == item["n"] for item in report["summary"]))
                with self.assertRaises(ValueError):
                    collect([folder, folder])
            part = ["joint", "--live", "--part", "first", "--window", 1000000, "--out", self.root / "pause"]
            self.assertEqual(run(*part, "--max-requests", 1), 2)
            self.assertGreater(len(collect([self.root / "pause"])["excluded"]), 0)
            with self.assertRaises(ValueError):
                run(*part, "--resume", "--order-seed", 43)
