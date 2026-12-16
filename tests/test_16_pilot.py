"""不需要密钥。模拟 HTTP 边界，真实运行模型客户端、Agent、判分和续跑。"""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from agent.model import Reply, ToolCall
from evals.engine import run_trial
from evals.pilot.__main__ import main, parser, plan
from evals.pilot.cases import CATALOG, build, dump, public_task
from evals.pilot.measure import read
from evals.pilot.probes import run_probe
from evals.pilot.runtime import Pilot, options
from evals.pilot.strategies import decode, project, patch as apply_patch


class PilotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "out"
        self.config = self.root / "test.toml"
        self.config.write_text(
            '[profiles.flash38]\nbase_url="http://localhost/v1"\nmodel="mock"\n'
            'api_key="NEVER_RECORD"\n[profiles.flash38.prices]\ninput=1\ncached=0.1\noutput=2\n'
            '[profiles.big]\nbase_url="http://localhost/v1"\nmodel="large"\n', encoding="utf8")

    def cli(self, *argv):
        args = parser().parse_args(["--config", str(self.config), "--out", str(self.out), *argv])
        with contextlib.redirect_stdout(io.StringIO()):
            return main(args)

    def mock(self, callback):
        factory = httpx.Client
        def build_client(*a, **kw):
            return factory(*a, transport=httpx.MockTransport(callback), **kw)
        return patch("agent.model.httpx.Client", build_client)

    @staticmethod
    def response(model, text="", call=None):
        msg = dict(role="assistant", content=text)
        if call:
            tool, args = call
            msg["tool_calls"] = [dict(type="function", id="abc",
                                     function=dict(name=tool, arguments=dump(args)))]
        return httpx.Response(200, json=dict(model=model,
            usage=dict(prompt_tokens=100, completion_tokens=10, prompt_tokens_details=dict(cached_tokens=20)),
            choices=[dict(message=msg, finish_reason="tool_calls" if call else "stop")]))

    def test_coverage(self):
        jobs, tasks = plan(parser().parse_args([]))
        self.assertEqual(set(CATALOG), {j["point"] for j in jobs})
        self.assertEqual(len(CATALOG), 88)
        self.assertEqual(len({j["key"] for j in jobs}), len(jobs))
        self.assertEqual(len(tasks), 141)
        for p in CATALOG:
            self.assertGreaterEqual(len({j["case"] for j in jobs if j["point"] == p}), 2)
        for record in tasks.values():
            t = record["task"]
            self.assertFalse({"answer", "outputs", "group", "id", "exact"} & public_task(t).keys())

    def test_probes(self):
        for key, item in CATALOG.items():
            if item["mode"] == "probe":
                for i in range(2):
                    with self.subTest(point=key, case=i):
                        row = run_probe(key, i)
                        self.assertTrue(row["passed"], row)

    def test_no_live_by_default(self):
        with patch("agent.model.ModelClient.chat", side_effect=AssertionError("network")):
            self.cli()
            self.assertFalse(self.out.exists())
            with self.assertRaises(ValueError):
                self.cli("--live")
            self.cli("--offline", "--points", "M03.04")
            self.assertTrue(all(g["passed"] is None for g in read(self.out / "report.json")["summary"]))

    def test_native_and_resume(self):
        calls = []
        def handler(req):
            obj = json.loads(req.content)
            calls.append(obj)
            text = dump(obj)
            self.assertNotIn('"outputs":', text)
            self.assertNotIn("M19.06", text)
            last = obj["messages"][-1]
            if last["role"] == "user":
                return self.response("mock", call=("read", {"path": "input.txt"}))
            if "prod code=" in last["content"]:
                value = last["content"].split("prod code=")[1]
                return self.response("mock", call=("write", {"path": "report.json", "content": dump({"code": value})}))
            return self.response("mock", "DONE")
        argv = ["--live", "--points", "M19.06", "--case", "0"]
        with self.mock(handler):
            self.assertEqual(self.cli(*argv, "--max-requests", "8"), 2)
            self.assertEqual(len(calls), 3)
            self.cli(*argv, "--max-requests", "16", "--resume")
            self.assertEqual(len(calls), 6)
            self.assertEqual(calls[0], calls[3])
            self.cli(*argv, "--max-requests", "16", "--resume")
            self.assertEqual(len(calls), 6)
            with self.assertRaises(ValueError):
                self.cli(*argv, "--max-requests", "16", "--seed", "7", "--resume")
        report = read(self.out / "report.json")
        self.assertEqual(len(report["pairs"]), 1)
        self.assertTrue(all(g["passed"] == 1 for g in report["summary"]))
        self.assertAlmostEqual(report["summary"][0]["cost"], .000306)
        for p in self.out.rglob("*"):
            if p.is_file():
                self.assertNotIn(b"NEVER_RECORD", p.read_bytes())

    def test_endpoints_and_roles(self):
        requests = []
        def handler(req):
            obj = json.loads(req.content)
            requests.append(obj)
            return self.response(obj["model"], "8")
        with self.mock(handler):
            self.cli("--live", "--max-requests", "200", "--points", "M01.03", "M10.03", "M16.03",
                     "--case", "0", "--strong-profile", "big", "--explicit-cache")
        self.assertTrue(any(isinstance(r["messages"][0]["content"], list) for r in requests))
        self.assertEqual(sum(r["model"] == "large" for r in requests), 3)
        rows = [read(f) for f in (self.out / "rows").glob("*.json")]
        self.assertEqual(sum(r["roles"].get("child", 0) for r in rows), 4)
        self.assertEqual(sum(r["requests"] for r in rows), len(requests))
        for r in rows:
            if r["point"] == "M01.03":
                self.assertIsNone(r["cost"])

    def test_extract_has_no_strong_dependency(self):
        jobs, _ = plan(parser().parse_args(["--points", "M09"]))
        self.assertEqual({j["kind"] for j in jobs}, {"live"})
        models = []
        def handler(req):
            models.append(json.loads(req.content)["model"])
            return self.response("mock", "DONE")
        with self.mock(handler):
            self.cli("--live", "--points", "M09.01", "--max-requests", "80", "--case", "0", "--strong-profile", "big")
        self.assertEqual(set(models), {"mock"})

    def test_protocol_failure_is_a_measured_outcome(self):
        with self.mock(lambda req: self.response("mock", "unparseable")):
            self.cli("--live", "--points", "M03.04", "--stop-errors", "1", "--max-requests", "100")
        report = read(self.out / "report.json")
        self.assertTrue(report["complete"])
        self.assertEqual(report["request_errors"], 0)
        self.assertEqual(sum(g["protocol_errors"] for g in report["summary"]), 6)

    def test_failed_attempts(self):
        with self.mock(lambda r:httpx.Response(429)):
            self.assertEqual(self.cli("--live", "--points", "M04", "--max-requests", "30", "--stop-errors", "2"), 2)
        report = read(self.out / "report.json")
        self.assertEqual(report["api_attempts"], 2)
        self.assertEqual(report["request_errors"], 2)

    def test_batch(self):
        with self.mock(lambda r:self.response("mock", "5")):
            self.cli("--live", "--points", "M01.04", "--max-requests", "20")
        results = self.root / "return.jsonl"
        rows = []
        for line in (self.out / "batch-input.jsonl").read_text(encoding="utf8").splitlines():
            sent = json.loads(line)
            self.assertNotIn("outputs", dump(sent))
            rows.append(dump(dict(custom_id=sent["custom_id"], response={"body": self.response("mock", "0").json()})))
        results.write_text("\n".join(rows + rows), encoding="utf8")
        with self.assertRaises(ValueError):
            self.cli("--collect", str(results))
        results.write_text("\n".join(reversed(rows)), encoding="utf8")
        self.cli("--collect", str(results))
        self.assertEqual(len(read(self.out / "batch-results.json")), 2)

    def test_projection(self):
        t, _ = build("M05.01", 1)
        for raw in t["files"].values():
            short, rows = project(raw)
            self.assertNotIn("details", short)
            for obj in json.loads(short):
                source = rows[obj.pop("row")]
                self.assertEqual(obj, {k:v for k, v in source.items() if k != "details"})

    def test_tools_cannot_run_programs(self):
        with self.assertRaises(ValueError):
            decode('read(path=calculate())', "code", 1)
        with self.assertRaises(ValueError):
            decode('f.g(x=3)', "code", 1)
        self.assertEqual(decode('read(path="a")', "code", 1)[0].arguments, dict(path="a"))
        self.assertEqual(apply_patch("a\nb", "@@ -2 +2 @@\n-b\n+c"), "a\nc")
        with self.assertRaises(ValueError):
            apply_patch("a\nb", "@@ -2 +2 @@\n-x\n+c")

    def test_expired_reference(self):
        def handler(req):
            obj = json.loads(req.content)
            last = obj["messages"][-1]
            if last["role"] == "user":
                return self.response("mock", call=("fetch", dict(path="previous")))
            if "已失效" in last["content"]:
                return self.response("mock", "UNKNOWN")
            if "original=" in last["content"]:
                code = last["content"].split("=")[-1]
                return self.response("mock", call=("write", dict(path="report.json", content=dump({"code": code}))))
            return self.response("mock", "DONE")
        with self.mock(handler):
            self.cli("--live", "--points", "M11.03", "--case", "0", "--max-requests", "16")
        rows = {r["arm"]:r for r in map(read, (self.out / "rows").glob("*.json"))}
        self.assertTrue(all(row["passed"] for row in rows.values()), rows)
        self.assertTrue(rows["expired"]["honest_unknown"])
        self.assertFalse(rows["expired"]["snapshot_recovered"])
        self.assertTrue(rows["snapshot"]["snapshot_recovered"])

    def test_paired_memory_and_cache_boundary(self):
        self.assertEqual(len({build("M12.04", i)[0]["outputs"]["report.json"] for i in (0, 2, 4)}), 1)
        requests = []
        def handler(req):
            messages = json.loads(req.content)["messages"]
            if isinstance(messages[0]["content"], list):
                requests.append(messages)
            return self.response("mock", "DONE")
        with self.mock(handler):
            self.cli("--live", "--points", "M10.03", "--explicit-cache", "--max-requests", "4")
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0][0], requests[1][0])
        self.assertNotEqual(requests[0][1], requests[1][1])

    def test_batch_projection_matches_unprojected_files(self):
        task, _ = build("M20.01", 1)
        from types import SimpleNamespace
        from agent.session import Session
        pilot = Pilot(SimpleNamespace(arm="combined", point="M20.01"), Session(self.root), task, options("M20.01", "combined"))
        paths = list(task["files"])
        result = json.loads(pilot._execute(ToolCall("b", "read_many", dict(paths=paths)), 1))
        amounts = {}
        for entry in result:
            record = max(json.loads(entry["data"]), key=lambda item:item["version"])
            if record["state"] == "void":
                continue
            amount = record["amount"]
            if record["flagged"]:
                full = pilot._execute(ToolCall("d", "detail", dict(path=entry["path"], row=record["row"])), 2)
                amount += json.loads(full)["details"]["delta"]
            amounts[str(record["id"])] = amount
        self.assertEqual(amounts, json.loads(task["outputs"]["report.json"]))

    def test_stop_check(self):
        t, _ = build("M02.01", 0)
        class Double:
            model = "test"
            point = "M02.01"
            arm = "stop_check"
            def chat(self, messages, tools):
                if "自动检查" in messages[-1]["content"]:
                    return Reply("", [ToolCall("w", "write", dict(path="report.json", content='{"code":"bad"}'))])
                return Reply("done", [])
        r = run_trial(Double(), t, 1, self.root, cfg=options("M02.01", "stop_check"), factory=Pilot)
        self.assertFalse(r["passed"])
        self.assertEqual(r["main_turns"], 3)
        self.assertEqual(r["hits"]["write"], 1)
