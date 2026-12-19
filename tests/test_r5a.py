"""Synthetic only. Even transport tests use local test doubles."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock

from agent.config import Profile
from agent.model import ModelClient, Reply, ToolCall
from agent.session import Session
from evals.pilot.cases import dump
from r5a.__main__ import main, parser
from r5a.audit import collect
from r5a.catalog import NAMES, HOT, SIZES
from r5a.client import Client, Responses
from r5a.measure import grade
from r5a.runtime import Pilot, parse_report, receipt
from r5a.suite import EXAMPLE, STAGES, plan, route, validate, COUNT, history_text


def run(*args):
    with redirect_stdout(io.StringIO()):
        return main(parser().parse_args(list(map(str, args))))


def profile():
    return Profile("test", "https://example.invalid/v1", "demo", "dummy", prices=dict(input=.8, cached=.1, output=2.7))


class Design(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def pilot(self, stage, arm, case):
        jobs, tasks = plan(stage)
        j = next(j for j in jobs if j["case"] == case and j["arm"] == arm)
        m = Client(j, {}, None, self.root, 8192)
        m.task = tasks[j["task_id"]]
        m.pilot = Pilot(m, Session(self.root), j, m.task, EXAMPLE)
        m.pilot.play(m.task)
        return m.pilot

    def test_split(self):
        for stage, n in zip(STAGES, [102, 192, 960, 96, 48, 48]):
            first, rest, all_jobs = [plan(stage, p)[0] for p in ("first", "rest", "all")]
            self.assertEqual(len(all_jobs), n)
            self.assertEqual(len({j["key"] for j in all_jobs}), n)
            self.assertCountEqual(first+rest, all_jobs)
        self.assertEqual(len(set(NAMES)), 256)
        for t in plan("discover", "all")[1].values():
            self.assertIn(len(t["names"]), SIZES)
            self.assertIn(HOT, t["names"])
            if t["kind"] not in ("none", "absent"):
                self.assertEqual(t["kind"] == "hot", t["steps"][0]["name"] == HOT)

    def test_first_receipts(self):
        pairs = {}
        for k, t in plan("micro", "all")[1].items():
            f = t["file"]
            text = receipt(f["raw"], f["path"], route(f["path"], t["size"]), "snap-1")
            self.assertIn(f["gold"]["code"], text)
            self.assertEqual(f["gold"]["tag"] in text, "8H" not in k)
            if "8V" in k:
                pairs[k] = f["raw"].splitlines()
            if "8H" in k:
                self.assertCountEqual(pairs[k.replace("8H", "8V")], f["raw"].splitlines())
        for t in plan("route", "all")[1].values():
            self.assertEqual(COUNT(t["file"]["raw"]), t["size"])
        self.assertEqual(route("demo.py", 3584), "full")
        self.assertEqual(route("demo.py", 3585), "preview")
        self.assertEqual(route("demo.log", 3585), "indexed")

    def test_grader_mutations(self):
        self.assertIsNone(parse_report('{"code":"1","code":"2","tag":"3"}'))
        self.assertIsNone(parse_report('{"code":"2","tag":3}'))
        a = self.pilot("micro", "D", "L8H")
        t = a.model.task
        self.assertTrue(all(grade(a, t)[0].values()))
        a.events = [e for e in a.events if e["key"] != "search_result"]
        checks, _ = grade(a, t)
        self.assertTrue(checks["result"])
        self.assertFalse(checks["process"])
        a.report = None
        self.assertFalse(grade(a, t)[0]["result"])
        a._build_messages()
        for key, args in [("read", {"path": "../x"}), ("fetch", dict(ref="fake", offset=0)),
                          ("write", dict(path="build.log", content="x")), ("shell", {})]:
            self.assertTrue(a._execute(ToolCall("x", key, args), 1).startswith("Error:"))
        self.assertFalse(grade(a, t)[0]["compliant"])

    def test_schema_and_evidence(self):
        def counts(a):
            return [len(c["tools"]) for c in a.model.calls]
        self.assertEqual(counts(self.pilot("micro", "D", "L2")), [2, 2, 2])
        self.assertEqual(counts(self.pilot("micro", "D", "L8H")), [2, 4, 4, 4])
        self.assertEqual(self.pilot("micro", "E", "L8H").model.calls,
                         self.pilot("micro", "E_copy", "L8H").model.calls)
        self.assertEqual(COUNT(history_text(64)), 65536)
        for arm, searches in [("dynamic", 1), ("append", 1), ("release", 2), ("static", 0)]:
            a = self.pilot("cache", arm, "8k-same")
            self.assertEqual(grade(a, a.model.task)[1]["discoveries"], searches)
            self.assertEqual(len(set(counts(a))) == 1, arm in ("static", "append"))
        self.assertTrue(all(grade(a, a.model.task)[0].values()))

    def test_preview_export_resume_and_guards(self):
        out = self.root/"run"
        with patch("r5a.__main__.load_config", side_effect=AssertionError()):
            run("micro", "--out", out)
            self.assertFalse(out.exists())
            run("cache", "--export", "--out", self.root/"export")
            for stage in STAGES:
                folder = self.root/stage
                self.assertEqual(run(stage, "--offline", "--out", folder), 0)
                self.assertEqual(run(stage, "--offline", "--out", folder, "--resume"), 0)
                with self.assertRaises(ValueError):
                    run(stage, "--offline", "--out", folder, "--resume", "--order-seed", "2")
            for stage in ("rank", "holdout", "native", "micro"):
                with self.assertRaises(ValueError):
                    run(stage, "--live")
        with self.assertRaises(ValueError):
            validate(dict(EXAMPLE, top_k=0))

    @patch("r5a.__main__.load_config", return_value={})
    @patch("r5a.__main__.get_profile", return_value=profile())
    def test_metered_chat_and_audit(self, *_):
        out = self.root/"live"
        def mock_chat(client, messages, tools):
            return Reply("未完成", [], dict(prompt_tokens=500, completion_tokens=20,
                         total_tokens=520, prompt_tokens_details=dict(cached_tokens=0)), "demo", "stop")
        args = ["micro", "--live", "--window", "1000000", "--out", out]
        with patch.object(ModelClient, "chat", mock_chat), patch("agent.model.httpx.Client", return_value=Mock()):
            self.assertEqual(run(*args, "--max-requests", 1), 2)
            self.assertEqual(run(*args, "--resume"), 0)
        result = collect([out])
        self.assertEqual(result["trials"], 34)
        self.assertEqual(len(result["pairs"]), 28)
        self.assertFalse(any(x["passed"] for x in result["summary"]))
        with self.assertRaises(ValueError):
            collect([out, out])

    def test_native_wire(self):
        p = profile()
        ledger = Mock(window=1000000, stop=None)
        ledger.args.headroom = 1000
        ledger.reserve.return_value = 1
        client = Responses(dict(point="native", arm="deferred", key="wire"), {"base": p}, ledger, self.root, 1024)
        schema = [dict(function=dict(name=HOT, description="demo", parameters={}))]
        items = [dict(type="tool_search_call"), dict(type="tool_search_output", tools=[
            dict(type="namespace", tools=[dict(name=HOT)])]),
            dict(type="function_call", name=HOT, namespace="order", arguments=dump(dict(id="A")), call_id="c")]
        reply = Mock()
        reply.json.return_value = dict(usage=dict(input_tokens=100, output_tokens=5, total_tokens=105,
                                       input_tokens_details=dict(cached_tokens=50)),
                                       status="completed", model="demo", output=items)
        msgs = [dict(role="system", content="s"), dict(role="user", content="q")]
        with patch("r5a.client.httpx.post", return_value=reply) as post:
            self.assertEqual(client.chat(msgs, schema).tool_calls[0].name, HOT)
            client.chat(msgs+[dict(role="assistant"), dict(role="tool", tool_call_id="c", content="ok")], schema)
            body = post.call_args.kwargs["json"]
            self.assertTrue(body["tools"][0]["tools"][0]["defer_loading"])
            self.assertEqual(body["input"][2:5], items)
            self.assertEqual(body["input"][-1]["type"], "function_call_output")
            self.assertFalse(body["store"])

