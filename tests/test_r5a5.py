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
from r5a.catalog import search
from r5a.client import Client
from r5a5.__main__ import parser, main
from r5a5.audit import collect
from r5a5.runtime import Pilot, join_query
from r5a5.suite import STAGES, plan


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
        job = next(j for j in jobs if j["case"] == case and j["arm"] == arm)
        model = Client(job, {}, None, self.root, 8192)
        model.task = tasks[job["task_id"]]
        model.pilot = Pilot(model, Session(self.root), job, model.task)
        return model.pilot

    def test_design_and_parts(self):
        path = Path(__file__).resolve().parents[1]/"r5a5/catalog.csv"
        with path.open(encoding="utf8") as f:
            index = {r["id"]: int(r["trials"]) for r in csv.DictReader(f)}
        self.assertEqual(len(index), 222)
        for stage, count in zip(STAGES, (72, 120, 48, 360, 72)):
            jobs, tasks = plan(stage)
            self.assertEqual(len(jobs), count)
            self.assertEqual(len({j["key"] for j in jobs}), count)
            self.assertCountEqual(jobs, plan(stage, "first")[0] + plan(stage, "rest")[0])
            for tid, t in tasks.items():
                self.assertEqual(index.pop(tid), sum(j["task_id"] == tid for j in jobs))
                self.assertEqual(len(set(t["names"])), len(t["names"]))
                for s in t["steps"]:
                    if s["name"]:
                        self.assertIn(s["name"], t["names"])
                        self.assertNotIn(s["answer"], s["prompt"])
        self.assertFalse(index)
        self.assertEqual(sum(j["bound"] for j in plan("query")[0]), 720)
        with self.assertRaises(ValueError):
            plan("query", sizes=[16])

    def test_same_schema_and_current_turn_only(self):
        left, right = [self.pilot("query", "128-chain", a) for a in ("model", "joined")]
        for a in (left, right):
            a.play(a.model.task)
        for k in ("tools", "messages"):
            self.assertEqual(left.model.calls[0][k], right.model.calls[0][k])
        queries = [e for e in right.events if e["key"] == "discover"]
        self.assertEqual(len(queries), 2)
        for i, e in enumerate(queries):
            expected = right.model.task["prompts"][i] + " " + e["query"]
            self.assertEqual(e["effective_query"], expected)
            self.assertEqual(e["ranking"], search(right.names, expected, "hybrid"))
            self.assertNotIn(right.model.task["prompts"][1-i], e["effective_query"])
        self.assertTrue(all(e["query"] == e["effective_query"] for e in left.events if e["key"] == "discover"))
        self.assertEqual(len(join_query("当前题面", "x"*256)), 256)
        with self.assertRaises(ValueError):
            join_query("当前题面", "")

    def test_gate_does_not_grant_early_use(self):
        a = self.pilot("snapshot", "C3585", "gate_hint")
        a._build_messages()
        self.assertEqual(set(a.tools), {"read", "write"})
        self.assertIn("ref=snap-1", a._execute(ToolCall("r", "read", dict(path="routes.py")), 1))
        tc = ToolCall("s", "search_result", dict(ref="snap-1", query="PROD_TAG"))
        self.assertTrue(a._execute(tc, 1).startswith("Error:"))
        a._build_messages()
        self.assertIn("PROD_TAG", a._execute(tc, 2))
        b = self.pilot("snapshot", "L3584", "gate_hint")
        b.play(b.model.task)
        self.assertFalse(b.snapshots)
        self.assertEqual(set(b.tools), {"read", "write"})
        self.assertIn("未生成快照", b.events[0]["data"])

    def test_append_and_negatives(self):
        for arm in ("append", "guided"):
            a = self.pilot("availability", "128-reuse", arm)
            a.play(a.model.task)
            self.assertEqual(len({c["schema_sha"] for c in a.model.calls}), 1)
            self.assertEqual([e["key"] for e in a.events], ["discover", "invoke", "invoke"])
            self.assertIn("invoke", a.tools)
            self.assertTrue(a._execute(ToolCall("x", "invoke", dict(tool_name="nonexistent", id="A")), 1).startswith("Error:"))

    def test_offline_and_drift(self):
        with patch("r5a5.__main__.load_config", side_effect=AssertionError):
            for stage in STAGES:
                folder = self.root/stage
                self.assertEqual(run(stage, "--part", "first", "--offline", "--out", folder), 0)
                with self.assertRaises(ValueError):
                    run(stage, "--part", "first", "--offline", "--out", folder, "--resume", "--order-seed", "80")
                with self.assertRaises(ValueError):
                    collect([folder])
            with self.assertRaises(ValueError):
                run("query", "--live")

    def test_mock_wire_resume_and_partial_blocks(self):
        cfg = Profile("mock", "https://example.invalid/v1", "demo", "unused", prices=dict(input=.8, cached=.1, output=2.7))
        ctor = httpx.Client

        def respond(req):
            body = json.loads(req.content)
            self.assertEqual(body["model"], "demo")
            self.assertEqual(body["tools"][0]["function"]["name"], "discover")
            msg = dict(role="assistant", content="未完成")
            if body["messages"][-1]["role"] == "user":
                msg.update(content="", tool_calls=[dict(id="c1", type="function",
                           function=dict(name="discover", arguments='{"query":"lookup by id"}'))])
            return httpx.Response(200, json=dict(model="demo", usage=dict(prompt_tokens=400, completion_tokens=10,
                      total_tokens=410, prompt_tokens_details=dict(cached_tokens=0)),
                      choices=[dict(message=msg, finish_reason="tool_calls" if "tool_calls" in msg else "stop")]))

        def mock_client(*args, **kwargs):
            return ctor(*args, **kwargs, transport=httpx.MockTransport(respond))

        base = ["query", "--live", "--window", 1000000, "--out", self.root/"live"]
        with patch("r5a5.__main__.get_profile", return_value=cfg), patch("r5a5.__main__.load_config", return_value={}), \
                patch("agent.model.httpx.Client", mock_client):
            self.assertEqual(run(*base, "--max-requests", 1), 2)
            pending = collect([self.root/"live"])
            self.assertEqual(pending["included"], 0)
            self.assertEqual(run(*base, "--resume"), 2)
            self.assertEqual(run(*base[:-1], self.root/"clean"), 0)
        partial = collect([self.root/"live"])
        self.assertEqual((partial["included"], len(partial["excluded"])), (70, 1))
        clean = collect([self.root/"clean"/"review.zip"])
        self.assertEqual((clean["included"], len(clean["pairs"])), (72, 36))
        aggregate = next(x for x in clean["contrasts"] if x["scope"] == "all")
        self.assertEqual(aggregate["candidate"]["searches"], 45)
        self.assertEqual(aggregate["baseline"]["passed"], 0)
        with self.assertRaises(ValueError):
            collect([self.root/"clean"]*2)

