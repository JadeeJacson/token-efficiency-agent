"""R4 data contracts, schedule, metrics and local-only integration tests."""
from collections import defaultdict
from contextlib import redirect_stdout
import csv
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from agent.config import Profile
from agent.model import ModelClient
from evals.pilot.cases import public_task
from evals.scale.replay import script
from evals.tasks import assess
from r4.__main__ import main, parser, CAPS, route
from r4.audit import collect, describe, export
from r4.runtime import scan
from r4.suite import catalog, plan, CATALOG, STAGES


class Design(unittest.TestCase):
    def test_catalog_and_bounds(self):
        with CATALOG.open(encoding="utf8", newline="") as f:
            pinned = list(csv.DictReader(f))
        self.assertEqual(pinned, [{k: str(v) for k, v in r.items()} for r in catalog()])
        for stage, n in zip(STAGES, (270, 216, 144, 54, 96, 96, 144)):
            jobs, tasks = plan(stage)
            self.assertEqual(len(jobs), n)
            self.assertLessEqual(sum(j["bound"] for j in jobs), CAPS[stage][0])
            self.assertTrue(all("outputs" not in public_task(r["task"]) for r in tasks.values()))

    def test_split_and_rotation(self):
        parts = [plan("boundary", part=p)[0] for p in ("first", "rest", "all")]
        self.assertEqual([len(x) for x in parts], [90, 180, 270])
        self.assertCountEqual(parts[0] + parts[1], parts[2])
        slots = defaultdict(set)
        for j in parts[2]:
            slots[j["task_id"], j["arm"]].add(j["slot"])
        self.assertTrue(all(x == {0, 1, 2} for x in slots.values()))

    def test_controls(self):
        for stage in ("repo", "joint"):
            jobs, tasks = plan(stage)
            for j in jobs:
                if j["condition"] not in ("t8", "original"):
                    continue
                task = tasks[j["task_id"]]["task"]
                other = j["task_id"].replace("-t8-", "-t12-").replace("-original-", "-explicit-")
                changed = tasks[other]["task"]
                for key in ("outputs", "files", "history_blocks"):
                    self.assertEqual(task.get(key), changed.get(key))
                self.assertEqual(task["prompt"] == changed["prompt"], stage == "repo")

    def test_holdout_grading(self):
        with self.assertRaises(ValueError):
            route(parser().parse_args(["holdout", "--live"]))
        tasks = plan("holdout")[1]
        for rec in tasks.values():
            t = rec["task"]
            self.assertEqual(t["split"], "holdout")
            out = t["outputs"]
            def acceptance(changes):
                return all(assess(t, dict(stop="final", actions=[], changes=changes)).values())
            self.assertTrue(acceptance(out))
            self.assertFalse(acceptance({"report.json": "{}"}))
            self.assertFalse(acceptance({**out, "other": "x"}))

    def test_cache_forecast(self):
        sweep = list(scan())
        self.assertEqual(len(sweep), 50)
        self.assertEqual([x["action"] for x in sweep if x["size"] == 32768 and x["hit"] == 1
                          and x["remaining"] in (3, 16)], ["retain", "summarize"])

    def test_inference_unit_and_cost(self):
        def row(i, ok=True):
            return dict(seed=i, cost=1, ms=3, passed=ok, tokens=dict(total=1), requests=1)
        pairs = [(row(1), row(1, False)), (row(1), row(1))]
        self.assertEqual(describe(pairs)["success_cost"], 1)
        self.assertIsNone(describe(pairs * 30)["ci95"])
        x = describe([(row(i), row(i)) for i in range(12)])
        self.assertEqual(x["ci95"]["success_cost"], [0, 0])


class SimulatedAPI(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.calls = 0
        profile = Profile("mock", "http://localhost", "demo", "", prices=dict(input=.8, cached=.1, output=2.7))
        for target, value in (("load_config", {}), ("get_profile", profile)):
            mock = patch("r4.__main__." + target, return_value=value)
            mock.start()
            self.addCleanup(mock.stop)
        mock = patch.object(ModelClient, "from_profile", return_value=Mock(chat=self.respond))
        mock.start()
        self.addCleanup(mock.stop)

    def respond(self, messages, schema):
        self.calls += 1
        r = script(messages, schema, self.calls, "main" if schema else "summary")
        r.returned_model = "demo"
        r.usage = dict(prompt_tokens=32768, completion_tokens=12,
                       prompt_tokens_details={"cached_tokens": 32768})
        r.finish_reason = "tool_calls" if r.tool_calls else "stop"
        return r

    def launch(self, stage, name, *extra, window=1_000_000):
        args = parser().parse_args([stage, "--live", "--window", str(window), "--out",
                                    str(self.root / name), *extra])
        with redirect_stdout(io.StringIO()):
            return main(args)

    def test_budget_resume_and_review(self):
        opts = ("--part", "first", "--max-total-tokens", "30000000", "--max-cny", "30")
        self.assertEqual(self.launch("boundary", "b", *opts, "--max-requests", "1"), 2)
        self.assertEqual(self.calls, 1)
        self.assertEqual(self.launch("boundary", "b", *opts, "--resume"), 2)
        count = self.calls
        self.assertEqual(self.launch("boundary", "b", *opts, "--resume"), 2)
        self.assertEqual(count, self.calls)
        result = export([self.root / "b"], self.root / "analysis")
        self.assertEqual(result["excluded"], 1)
        self.assertEqual(result["totals"]["strict"], [89, 89])
        with self.assertRaises(ValueError):
            collect([self.root / "b"] * 2)
        with self.assertRaises(ValueError):
            self.launch("boundary", "b", *opts, "--resume", "--max-tokens", "9000")

    def test_window_without_transport(self):
        self.assertEqual(self.launch("boundary", "x", "--part", "first", window=10250), 2)
        self.assertEqual(self.calls, 0)
        result = json.loads((self.root / "x" / "report.json").read_text(encoding="utf8"))
        self.assertEqual(result["limits_hit"]["window"], 90)

    def test_both_cache_actions(self):
        self.assertEqual(self.launch("cache", "c", "--max-total-tokens", "50000000",
                                     "--max-cny", "50"), 0)
        _, rows, warnings = collect([self.root / "c"])
        self.assertFalse(warnings)
        self.assertEqual({(r["variant"], r["cache_action"]) for r in rows if r["arm"] == "cache_aware"},
                         {("reuse3", "retain"), ("reuse16", "summarize")})
        self.assertTrue(all(r["passed"] for r in rows))
