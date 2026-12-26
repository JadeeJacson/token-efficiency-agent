"""Local R5A.5 contracts. The metered path uses an HTTP mock, never a remote endpoint."""

import csv
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from agent.config import Profile
from agent.model import ToolCall
from agent.session import Session
from evals.r5a.catalog import search
from evals.r5a.client import Client
from evals.r5a5.__main__ import parser, main
from evals.r5a5.audit import collect
from evals.r5a5.runtime import Pilot, join_query
from evals.r5a5.suite import STAGES, plan


def run(*args):
    with redirect_stdout(io.StringIO()):
        return main(parser().parse_args(list(map(str, args))))


class Study(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def pilot(self, stage, case, arm):
        jobs, tasks = plan(stage, "first")
        job = next(trial_job for trial_job in jobs if trial_job["case"] == case and trial_job["arm"] == arm)
        model = Client(job, {}, None, self.root, 8192)
        model.task = tasks[job["task_id"]]
        model.pilot = Pilot(model, Session(self.root), job, model.task)
        return model.pilot

    def test_design_and_parts(self):
        path = Path(__file__).resolve().parents[2] / "evals" / "r5a5/catalog.csv"
        with path.open(encoding="utf8") as stream:
            index = {row["id"]: int(row["trials"]) for row in csv.DictReader(stream)}
        self.assertEqual(len(index), 222)
        for stage, count in zip(STAGES, (72, 120, 48, 360, 72)):
            jobs, tasks = plan(stage)
            self.assertEqual(len(jobs), count)
            self.assertEqual(len({job["key"] for job in jobs}), count)
            self.assertCountEqual(jobs, plan(stage, "first")[0] + plan(stage, "rest")[0])
            for tid, task in tasks.items():
                self.assertEqual(index.pop(tid), sum(job["task_id"] == tid for job in jobs))
                self.assertEqual(len(set(task["names"])), len(task["names"]))
                for step in task["steps"]:
                    if step["name"]:
                        self.assertIn(step["name"], task["names"])
                        self.assertNotIn(step["answer"], step["prompt"])
        self.assertFalse(index)
        self.assertEqual(sum(job["bound"] for job in plan("query")[0]), 720)
        with self.assertRaises(ValueError):
            plan("query", sizes=[16])

    def test_same_schema_and_current_turn_only(self):
        left, right = [self.pilot("query", "128-chain", arm) for arm in ("model", "joined")]
        for agent in (left, right):
            agent.play(agent.model.task)
        for key in ("tools", "messages"):
            self.assertEqual(left.model.calls[0][key], right.model.calls[0][key])
        queries = [event for event in right.events if event["key"] == "discover"]
        self.assertEqual(len(queries), 2)
        for index, event in enumerate(queries):
            expected = right.model.task["prompts"][index] + " " + event["query"]
            self.assertEqual(event["effective_query"], expected)
            self.assertEqual(event["ranking"], search(right.names, expected, "hybrid"))
            self.assertNotIn(right.model.task["prompts"][1 - index], event["effective_query"])
        self.assertTrue(
            all(
                trace_event["query"] == trace_event["effective_query"]
                for trace_event in left.events
                if trace_event["key"] == "discover"
            )
        )
        self.assertEqual(len(join_query("当前题面", "x" * 256)), 256)
        with self.assertRaises(ValueError):
            join_query("当前题面", "")

    def test_gate_does_not_grant_early_use(self):
        agent = self.pilot("snapshot", "C3585", "gate_hint")
        agent._build_messages()
        self.assertEqual(set(agent.tools), {"read", "write"})
        self.assertIn("ref=snap-1", agent._execute(ToolCall("r", "read", dict(path="routes.py")), 1))
        tc = ToolCall("s", "search_result", dict(ref="snap-1", query="PROD_TAG"))
        self.assertTrue(agent._execute(tc, 1).startswith("Error:"))
        agent._build_messages()
        self.assertIn("PROD_TAG", agent._execute(tc, 2))
        other_agent = self.pilot("snapshot", "L3584", "gate_hint")
        other_agent.play(other_agent.model.task)
        self.assertFalse(other_agent.snapshots)
        self.assertEqual(set(other_agent.tools), {"read", "write"})
        self.assertIn("未生成快照", other_agent.events[0]["data"])

    def test_append_and_negatives(self):
        for arm in ("append", "guided"):
            agent = self.pilot("availability", "128-reuse", arm)
            agent.play(agent.model.task)
            self.assertEqual(len({call["schema_sha"] for call in agent.model.calls}), 1)
            self.assertEqual([event["key"] for event in agent.events], ["discover", "invoke", "invoke"])
            self.assertIn("invoke", agent.tools)
            self.assertTrue(
                agent._execute(ToolCall("x", "invoke", dict(tool_name="nonexistent", id="A")), 1).startswith(
                    "Error:"
                )
            )

    def test_offline_and_drift(self):
        with patch("evals.r5a5.__main__.load_config", side_effect=AssertionError):
            for stage in STAGES:
                folder = self.root / stage
                self.assertEqual(run(stage, "--part", "first", "--offline", "--out", folder), 0)
                with self.assertRaises(ValueError):
                    run(
                        stage,
                        "--part",
                        "first",
                        "--offline",
                        "--out",
                        folder,
                        "--resume",
                        "--order-seed",
                        "80",
                    )
                with self.assertRaises(ValueError):
                    collect([folder])
            with self.assertRaises(ValueError):
                run("query", "--live")

    def test_mock_wire_resume_and_partial_blocks(self):
        cfg = Profile(
            "mock",
            "https://example.invalid/v1",
            "demo",
            "unused",
            prices=dict(input=0.8, cached=0.1, output=2.7),
        )
        ctor = httpx.Client

        def respond(req):
            body = json.loads(req.content)
            self.assertEqual(body["model"], "demo")
            self.assertEqual(body["tools"][0]["function"]["name"], "discover")
            msg = dict(role="assistant", content="未完成")
            if body["messages"][-1]["role"] == "user":
                msg.update(
                    content="",
                    tool_calls=[
                        dict(
                            id="c1",
                            type="function",
                            function=dict(name="discover", arguments='{"query":"lookup by id"}'),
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

        def mock_client(*args, **kwargs):
            return ctor(*args, **kwargs, transport=httpx.MockTransport(respond))

        base = ["query", "--live", "--window", 1000000, "--out", self.root / "live"]
        with (
            patch("evals.r5a5.__main__.get_profile", return_value=cfg),
            patch("evals.r5a5.__main__.load_config", return_value={}),
            patch("agent.model.httpx.Client", mock_client),
        ):
            self.assertEqual(run(*base, "--max-requests", 1), 2)
            pending = collect([self.root / "live"])
            self.assertEqual(pending["included"], 0)
            self.assertEqual(run(*base, "--resume"), 2)
            self.assertEqual(run(*base[:-1], self.root / "clean"), 0)
        partial = collect([self.root / "live"])
        self.assertEqual((partial["included"], len(partial["excluded"])), (70, 1))
        clean = collect([self.root / "clean" / "review.zip"])
        self.assertEqual((clean["included"], len(clean["pairs"])), (72, 36))
        aggregate = next(item for item in clean["contrasts"] if item["scope"] == "all")
        self.assertEqual(aggregate["candidate"]["searches"], 45)
        self.assertEqual(aggregate["baseline"]["passed"], 0)
        with self.assertRaises(ValueError):
            collect([self.root / "clean"] * 2)
