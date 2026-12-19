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
from r5b.__main__ import main, parser
from r5b.audit import collect
from r5b.catalog import save
from r5b.hooks import End, Hooks, REMINDER, extract, stop
from r5b.measure import assess, grade
from r5b.replay import replay
from r5b.runtime import Delivery, Model, public_task
from r5b.suite import ARMS, EXAMPLE, plan, validate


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
        j = next(j for j in jobs if j["case"] == case and j["arm"] == arm)
        j["turns"] = turns
        t = tasks[j["task_id"]]
        p = public_task(t, j["policy"]["source"])
        self.assertNotIn("gold", p)
        m = Model(j, {}, None, self.root, 8192)
        a = Delivery(m, Session(self.root), j, p)
        m.pilot, m.task = a, t
        if script:
            m.fixture = Mock(side_effect=script)
        a.play(p)
        return a, assess(a, t)

    def test_catalog_and_historical_stops(self):
        catalog = self.root/"catalog.csv"
        save(catalog)
        saved = Path(__file__).resolve().parents[1]/"r5b"/"catalog.csv"
        self.assertEqual(catalog.read_text(encoding="utf8"), saved.read_text(encoding="utf8"))
        # R4 boundary 23/s2 and holdout 101/s105 share this public stop signature.
        state = End("file", True, False, False, "final", 7)
        self.assertEqual(stop("schema", state)[0], "missing")
        self.assertEqual(stop("schema", replace(state, reason="max_turns", remaining=0))[0], "skip")

    def test_matrix_and_holdout(self):
        for stage, n in zip(ARMS, (150, 54, 48, 120, 72, 72)):
            whole, tasks = plan(stage, "all")
            self.assertEqual(len(whole), n)
            self.assertEqual(whole, plan(stage)[0] + plan(stage, "rest")[0])
            self.assertEqual(len({j["key"] for j in whole}), n)
            self.assertFalse(any(t["gold"]["tag"] in t["prompt"] for t in tasks.values()))
        a, _ = self.actor("hidden", "candidate", "holdout")
        self.assertEqual(a.router, "rule")
        self.assertEqual(a.model.main, 5)
        with self.assertRaises(ValueError):
            validate(dict(EXAMPLE, extra=True))

    def test_first_and_repair(self):
        for name in ("simple", "hidden", "stale", "retry"):
            a, row = self.actor(name)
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
        a, r = self.actor("shape", "off")
        self.assertNotIn("report", r["first_state"])
        result = replay(r)
        self.assertFalse(result["exists"]["remind"])
        self.assertTrue(result["schema"]["remind"])
        self.assertEqual(result["observe"]["reason"], "format")
        self.assertFalse(result["observe"]["remind"])
        self.assertEqual(replay(self.actor("simple", "off", turns=3)[1])["schema"]["remind"], False)

    def test_observe_is_inert(self):
        a, x = self.actor(arm="off")
        b, y = self.actor(arm="observe")
        self.assertEqual(a.model.calls, b.model.calls)
        self.assertFalse(x["detected"])
        self.assertTrue(y["detected"])
        self.assertFalse(y["reminded"])

    def test_readonly_and_revoke(self):
        for name in ("text", "forbid", "cancel"):
            a, row = self.actor(name)
            self.assertTrue(row["final"]["strict"])
            self.assertFalse(row["reminded"])
            self.assertIsNone(a.report)
        script = [Reply("", [ToolCall("bad", "write", dict(path="report.json", content="{}"))]),
                  Reply("OK", [])]
        a, row = self.actor("forbid", script=script)
        self.assertFalse(row["final"]["checks"]["compliant"])
        self.assertIsNone(a.report)

    def test_bound_and_dedup(self):
        for turns in (1, 2, 3):
            a, row = self.actor(turns=turns)
            self.assertFalse(row["reminded"])
            self.assertLessEqual(a.model.main, turns)
        a, row = self.actor(script=[Reply("done", []), Reply("done again", [])])
        self.assertEqual(row["suppressed"], 1)
        self.assertEqual(row["requests"], 2)
        s = End("file", True, False, False, "final", 10)
        for reason in ("max_turns", "length", "error", "interrupted", "content_filter"):
            self.assertFalse(stop("schema", replace(s, reason=reason))[1])
        self.assertFalse(stop("schema", replace(s, permitted=False))[1])

    def test_evidence_and_timing(self):
        for case in ("C8V", "L8V", "L8H", "C8H"):
            a, r = self.actor(case, "targeted", "evidence")
            self.assertEqual(r["prompts"], int(case.endswith("H")))
            self.assertTrue(r["final"]["strict"])
            for c in a.model.calls:
                self.assertLessEqual(sum(m["content"].startswith("请检查已收到") for m in c["messages"]), 1)
        for arm, i in (("start", 0), ("after", 1), ("end", 2)):
            a, _ = self.actor("simple", arm, "timing")
            self.assertEqual(a.model.calls[i]["messages"][-1], dict(role="user", content=REMINDER))

    def test_sibling_and_forged_receipts(self):
        a, _ = self.actor("multi")
        t = a.model.task
        self.assertTrue(grade(t, a.last, a.events, True)["strict"])
        a.events[1]["request"] = a.events[2]["request"]
        self.assertFalse(grade(t, a.last, a.events, True)["checks"]["process"])
        a.events[1].update(request=2, key="search_result", data=a.events[1]["data"].splitlines()[0]+"\n无命中")
        self.assertFalse(grade(t, a.last, a.events, True)["checks"]["process"])

    def test_batch_tool_calls_and_bad_ref(self):
        calls = [ToolCall("1", "read", {"path": "routes.py"}),
                 ToolCall("2", "search_result", {"ref": "snap-1", "query": "PROD_TAG"})]
        a, row = self.actor("C8H", "targeted", "evidence", script=[Reply("", calls), Reply("", [])])
        self.assertFalse(a.events[1]["ok"])
        self.assertEqual(len([e for e in row["events"] if e["event"] == "AfterTool"]), 2)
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
        h = Hooks()
        self.assertIsNone(h.check("audit", lambda: 1/0))
        self.assertFalse(h.check("auth", lambda: 1/0, critical=True))
        self.assertFalse(h.check("auth", lambda: True, critical=True, timeout_ms=-1))
        self.assertEqual(h.trace[-1]["failure"], "TimeoutError")

    def test_cli_guards_and_resume(self):
        root = self.root/"test"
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
        with ZipFile(root/"review.zip") as archive:
            self.assertNotIn("tasks.json", archive.namelist())
            self.assertNotIn("requests.jsonl", archive.namelist())
            self.assertEqual(json.loads(archive.read("report.json"))["summary"], [])

    @patch("r5b.__main__.load_config", return_value={})
    def test_mock_transport_and_fees(self, _):
        def profile(_, name):
            return Profile(name, "https://example.invalid/v1", name, "dummy",
                           prices=dict(input=2 if name == "other" else 1, cached=.1, output=3))
        def fake(client, messages, tools):
            return Reply("file" if not tools else "done", [], dict(prompt_tokens=100, completion_tokens=10,
                         total_tokens=110, prompt_tokens_details=dict(cached_tokens=10)), client.model, "stop")
        root = self.root/"mock"
        args = ["extract", "--live", "--window", 100000, "--out", root, "--max-total-tokens", 1000000,
                "--max-cny", 2, "--aux-profile", "other"]
        with patch("r5b.__main__.get_profile", profile), patch.object(ModelClient, "chat", fake), \
             patch("agent.model.httpx.Client", return_value=Mock()):
            self.assertEqual(run(*args, "--max-requests", 1), 2)
            # A partial job can leave unassigned spend. The audit must reject that run.
            clean = self.root/"clean"
            self.assertEqual(run(*args, "--out", clean, "--max-requests", 500), 0)
        combined = collect([clean])
        self.assertEqual(combined["trials"], 40)
        self.assertEqual(len(combined["pairs"]), 4)
        with self.assertRaises(ValueError):
            collect([clean, clean])
        rows = [json.loads(f.read_text()) for f in (clean/"rows").glob("*.json")]
        r = next(r for r in rows if r["arm"] == "aux" and r["case"] == "simple")
        self.assertEqual(r["aux_calls"], 1)
        self.assertAlmostEqual(r["cost"], (211+121*2)/1e6)
        self.assertEqual(r["turns_used"][0]["role"], "extract_aux")
