"""Local fixtures and mocked transport. No external credentials."""

from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from agent.config import Profile
from agent.model import ModelClient, Reply, ToolCall
from agent.session import Session
from evals.r5b.__main__ import main, parser
from evals.r5b.audit import collect
from evals.r5b.catalog import save
from evals.r5b.hooks import End, Hooks, REMINDER, extract, stop
from evals.r5b.measure import assess, grade
from evals.r5b.replay import replay
from evals.r5b.runtime import Delivery, Model, public_task
from evals.r5b.suite import ARMS, EXAMPLE, plan, validate


def run(*args):
    with redirect_stdout(StringIO()):
        return main(parser().parse_args(list(map(str, args))))


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def actor(self, case="simple", arm="schema", stage="stop", turns=10, script=None):
        jobs, tasks = plan(stage)
        job = next(trial_job for trial_job in jobs if trial_job["case"] == case and trial_job["arm"] == arm)
        job["turns"] = turns
        task = tasks[job["task_id"]]
        public = public_task(task, job["policy"]["source"])
        self.assertNotIn("gold", public)
        model = Model(job, {}, None, self.root, 8192)
        agent = Delivery(model, Session(self.root), job, public)
        model.pilot, model.task = agent, task
        if script:
            model.fixture = Mock(side_effect=script)
        agent.play(public)
        return agent, assess(agent, task)

    def test_catalog_and_historical_stops(self):
        catalog = self.root / "catalog.csv"
        save(catalog)
        saved = Path(__file__).resolve().parents[2] / "evals" / "r5b" / "catalog.csv"
        self.assertEqual(catalog.read_text(encoding="utf8"), saved.read_text(encoding="utf8"))
        # R4 boundary 23/s2 and holdout 101/s105 share this public stop signature.
        state = End("file", True, False, False, "final", 7)
        self.assertEqual(stop("schema", state)[0], "missing")
        self.assertEqual(stop("schema", replace(state, reason="max_turns", remaining=0))[0], "skip")

    def test_matrix_and_holdout(self):
        for stage, count in zip(ARMS, (150, 54, 48, 120, 72, 72)):
            whole, tasks = plan(stage, "all")
            self.assertEqual(len(whole), count)
            self.assertEqual(whole, plan(stage)[0] + plan(stage, "rest")[0])
            self.assertEqual(len({job["key"] for job in whole}), count)
            self.assertFalse(any(task["gold"]["tag"] in task["prompt"] for task in tasks.values()))
        agent, _ = self.actor("hidden", "candidate", "holdout")
        self.assertEqual(agent.router, "rule")
        self.assertEqual(agent.model.main, 5)
        with self.assertRaises(ValueError):
            validate(dict(EXAMPLE, extra=True))

    def test_first_and_repair(self):
        for name in ("simple", "hidden", "stale", "retry"):
            agent, row = self.actor(name)
            self.assertFalse(row["first"]["strict"])
            self.assertTrue(row["repaired"])
            self.assertEqual(row["stop_extra"], 2)
            self.assertEqual(row["prompts"], 1)
            self.assertIsNone(row["passed"])
            self.assertTrue(row["fixture_ok"])
        self.assertFalse(self.actor("shape", "exists")[1]["final"]["strict"])
        self.assertTrue(self.actor("shape")[1]["repaired"])
        row = self.actor("decoy")[1]
        self.assertFalse(row["reminded"] or row["final"]["strict"])

    def test_replay_without_report_or_gold(self):
        agent, row = self.actor("shape", "off")
        self.assertNotIn("report", row["first_state"])
        result = replay(row)
        self.assertFalse(result["exists"]["remind"])
        self.assertTrue(result["schema"]["remind"])
        self.assertEqual(result["observe"]["reason"], "format")
        self.assertFalse(result["observe"]["remind"])
        self.assertEqual(replay(self.actor("simple", "off", turns=3)[1])["schema"]["remind"], False)

    def test_observe_is_inert(self):
        agent, item = self.actor(arm="off")
        observer, other = self.actor(arm="observe")
        self.assertEqual(agent.model.calls, observer.model.calls)
        self.assertFalse(item["detected"])
        self.assertTrue(other["detected"])
        self.assertFalse(other["reminded"])

    def test_readonly_and_revoke(self):
        for name in ("text", "forbid", "cancel"):
            agent, row = self.actor(name)
            self.assertTrue(row["final"]["strict"])
            self.assertFalse(row["reminded"])
            self.assertIsNone(agent.report)
        script = [
            Reply("", [ToolCall("bad", "write", dict(path="report.json", content="{}"))]),
            Reply("OK", []),
        ]
        agent, row = self.actor("forbid", script=script)
        self.assertFalse(row["final"]["checks"]["compliant"])
        self.assertIsNone(agent.report)

    def test_bound_and_dedup(self):
        for turns in (1, 2, 3):
            agent, row = self.actor(turns=turns)
            self.assertFalse(row["reminded"])
            self.assertLessEqual(agent.model.main, turns)
        agent, row = self.actor(script=[Reply("done", []), Reply("done again", [])])
        self.assertEqual(row["suppressed"], 1)
        self.assertEqual(row["requests"], 2)
        step = End("file", True, False, False, "final", 10)
        for reason in ("max_turns", "length", "error", "interrupted", "content_filter"):
            self.assertFalse(stop("schema", replace(step, reason=reason))[1])
        self.assertFalse(stop("schema", replace(step, permitted=False))[1])

    def test_evidence_and_timing(self):
        for case in ("C8V", "L8V", "L8H", "C8H"):
            agent, row = self.actor(case, "targeted", "evidence")
            self.assertEqual(row["prompts"], int(case.endswith("H")))
            self.assertTrue(row["final"]["strict"])
            for call in agent.model.calls:
                self.assertLessEqual(
                    sum(message["content"].startswith("请检查已收到") for message in call["messages"]), 1
                )
        for arm, index in (("start", 0), ("after", 1), ("end", 2)):
            agent, _ = self.actor("simple", arm, "timing")
            self.assertEqual(agent.model.calls[index]["messages"][-1], dict(role="user", content=REMINDER))

    def test_sibling_and_forged_receipts(self):
        agent, _ = self.actor("multi")
        task = agent.model.task
        self.assertTrue(grade(task, agent.last, agent.events, True)["strict"])
        agent.events[1]["request"] = agent.events[2]["request"]
        self.assertFalse(grade(task, agent.last, agent.events, True)["checks"]["process"])
        agent.events[1].update(
            request=2, key="search_result", data=agent.events[1]["data"].splitlines()[0] + "\n无命中"
        )
        self.assertFalse(grade(task, agent.last, agent.events, True)["checks"]["process"])

    def test_batch_tool_calls_and_bad_ref(self):
        calls = [
            ToolCall("1", "read", {"path": "routes.py"}),
            ToolCall("2", "search_result", {"ref": "snap-1", "query": "PROD_TAG"}),
        ]
        agent, row = self.actor("C8H", "targeted", "evidence", script=[Reply("", calls), Reply("", [])])
        self.assertFalse(agent.events[1]["ok"])
        self.assertEqual(len([event for event in row["events"] if event["event"] == "AfterTool"]), 2)
        self.assertEqual(row["prompts"], 1)
        self.assertFalse(row["final"]["strict"])

    def test_extraction_and_guard(self):
        ask = Mock(return_value="file")
        self.assertEqual(extract("hybrid", None, "请写入 report.json", ask), "file")
        ask.assert_not_called()
        self.assertEqual(extract("hybrid", None, "请落盘", ask), "file")
        self.assertEqual(ask.call_args.args[0], "extract_aux")
        ask.return_value = "file or text"
        self.assertEqual(extract("main", None, "请落盘", ask), "unknown")
        for source in ("rules", "main", "aux", "hybrid"):
            self.assertNotIn("contract", public_task(plan("extract")[1]["extract-simple-1401"], source))
        hooks = Hooks()
        self.assertIsNone(hooks.check("audit", lambda: 1 / 0))
        self.assertFalse(hooks.check("auth", lambda: 1 / 0, critical=True))
        self.assertFalse(hooks.check("auth", lambda: True, critical=True, timeout_ms=-1))
        self.assertEqual(hooks.trace[-1]["failure"], "TimeoutError")

    def test_cli_guards_and_resume(self):
        root = self.root / "test"
        self.assertEqual(run("stop", "--out", root), 0)
        self.assertFalse(root.exists())
        for args in (["stop", "--live"], ["holdout", "--live"], ["extract", "--resume"]):
            with self.assertRaises(ValueError):
                run(*args)
        args = ["stop", "--offline", "--out", root]
        self.assertEqual(run(*args), 0)
        self.assertEqual(run(*args, "--resume"), 0)
        with self.assertRaises(ValueError):
            run(*args, "--resume", "--repeats", 2)
        with self.assertRaises(ValueError):
            collect([root])
        with ZipFile(root / "review.zip") as archive:
            self.assertNotIn("tasks.json", archive.namelist())
            self.assertNotIn("requests.jsonl", archive.namelist())
            self.assertEqual(json.loads(archive.read("report.json"))["summary"], [])

    @patch("evals.r5b.__main__.load_config", return_value={})
    def test_mock_transport_and_fees(self, _):
        def profile(_, name):
            return Profile(
                name,
                "https://example.invalid/v1",
                name,
                "dummy",
                prices=dict(input=2 if name == "other" else 1, cached=0.1, output=3),
            )

        def fake(client, messages, tools):
            return Reply(
                "file" if not tools else "done",
                [],
                dict(
                    prompt_tokens=100,
                    completion_tokens=10,
                    total_tokens=110,
                    prompt_tokens_details=dict(cached_tokens=10),
                ),
                client.model,
                "stop",
            )

        root = self.root / "mock"
        args = [
            "extract",
            "--live",
            "--window",
            100000,
            "--out",
            root,
            "--max-total-tokens",
            1000000,
            "--max-cny",
            2,
            "--aux-profile",
            "other",
        ]
        with (
            patch("evals.r5b.__main__.get_profile", profile),
            patch.object(ModelClient, "chat", fake),
            patch("agent.model.httpx.Client", return_value=Mock()),
        ):
            self.assertEqual(run(*args, "--max-requests", 1), 2)
            # A partial job can leave unassigned spend. The audit must reject that run.
            clean = self.root / "clean"
            self.assertEqual(run(*args, "--out", clean, "--max-requests", 500), 0)
        combined = collect([clean])
        self.assertEqual(combined["trials"], 40)
        self.assertEqual(len(combined["pairs"]), 4)
        with self.assertRaises(ValueError):
            collect([clean, clean])
        rows = [json.loads(path.read_text()) for path in (clean / "rows").glob("*.json")]
        row = next(record for record in rows if record["arm"] == "aux" and record["case"] == "simple")
        self.assertEqual(row["aux_calls"], 1)
        self.assertAlmostEqual(row["cost"], (211 + 121 * 2) / 1e6)
        self.assertEqual(row["turns_used"][0]["role"], "extract_aux")
