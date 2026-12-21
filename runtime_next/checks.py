import json
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import httpx

from agent.model import ModelClient
from benchmark_bridge import prepare, predictions, main as bridge
from runtime_bench.ledger import load, store
from runtime_bench.matrix import digest, dump
from .__main__ import jobs_for, main, summarize
from .conversations import CASES, evaluate
from .design import build, PANELS, TASKS
from .engine import Project, diagnostic, restore, SUMMARY_CHARS


class Pilot(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_matrix(self):
        for panel in PANELS:
            jobs = jobs_for(panel, TASKS)
            self.assertEqual(len(jobs), len({j["key"] for j in jobs}))
            materials = {}
            for j in jobs:
                m = digest(vars(build(j)))
                self.assertEqual(materials.setdefault(j["pair"], m), m)
                if panel != "anchor":
                    self.assertNotIn(j["arm"], ("write", "full", "all"))

    def test_bytes(self):
        self.assertEqual(restore("a\r\nb\r\n", "c\nd"), "c\r\nd\r\n")
        self.assertEqual(restore("a\nb", "c\nd"), "c\nd")
        self.assertEqual(restore("a\r\nb\n", "x\ny"), "x\ny")
        self.assertEqual(restore("a\n", ""), "")

    def test_conflict_and_matching(self):
        j = next(j for j in jobs_for("pilot","E") if j["n"]==6 and "choice" in j["arm"])
        t = build(j)
        w = Project(t, j, self.root, None)
        w.read(t.target)
        args = dict(path=t.target, version=w.versions[t.target], old="never", new="x")
        self.assertIn("STALE", w.write("edit", args, False))
        w.read(t.target)
        args["version"] = w.versions[t.target]
        self.assertIn("NO_MATCH", w.write("edit", args, False))
        self.assertIn("MULTIPLE", w.write("edit", dict(args, old="="), False))
        self.assertFalse(w.effects)

    def test_trim_does_not_delete_evidence(self):
        from .engine import trim_history
        probes = [j for j in jobs_for("pilot", "C") if j["arm"] == "trim+state"]
        lengths = []
        for job in probes:
            t = build(job)
            result = trim_history(t.files["changes.log"])
            self.assertIn(t.markers[0].split("；")[0], result)
            self.assertNotIn(" trace=000000000000 env=staging job=", result)
            lengths.append(len(result))
        self.assertLess(min(lengths), SUMMARY_CHARS)
        self.assertGreater(max(lengths), SUMMARY_CHARS)

    def test_contract(self):
        gold = {"gib":1}
        extra = diagnostic('{"gib":1,"count":1}', gold)
        self.assertTrue(extra["value_ok"])
        self.assertFalse(extra["format_ok"])
        for bad in ['{"gib":true}', '{"gib":1,"gib":1}', '[]', 'null']:
            self.assertFalse(diagnostic(bad, gold)["value_ok"])
        self.assertFalse(diagnostic('{"gib":2}', gold)["value_ok"])
        self.assertTrue(diagnostic('{"gib":2}', gold)["format_ok"])

    def test_dialogue(self):
        for n in range(1, len(CASES)+1):
            t = build(dict(group="T", n=n))
            self.assertGreater(len(t.files["history.md"]), SUMMARY_CHARS)
            self.assertTrue(evaluate(t, t.gold)["needs_review"])
            self.assertFalse(evaluate(t, "")["value_ok"])

    def test_required_and_replay(self):
        root = self.root/"run"
        with redirect_stdout(StringIO()):
            args = ["--groups","DFP","--offline","--out",str(root)]
            main(args+["--max-new","1"])
            self.assertTrue(load(root/"summary.json")["excluded"])
            main(args+["--resume"])
            main(["--audit",str(root)])
        rows = [load(p) for p in sorted((root/"rows").glob("*.json"))]
        for r in rows:
            if r["job"]["arm"].endswith("required"):
                self.assertTrue(r["data"]["activated"])
        rows[0]["entries"][0]["lost"] = True
        self.assertEqual(summarize(rows, False)["excluded"], [rows[0]["job"]["pair"]])
        store(root/"rows/00000.json",rows[0])
        with self.assertRaises(ValueError):
            main(["--audit", str(root)])

    def test_live_account_mock(self):
        cfg = self.root/"mock.toml"
        cfg.write_text('[profiles.fake]\nmodel="mock"\nbase_url="http://localhost:1"\nstream=false\n'
                       '[profiles.fake.prices]\ninput=1.0\ncached=0.2\noutput=2.0', encoding="utf-8")
        args = ["--live","--config",str(cfg),"--profile","fake","--groups","T",
                "--out",str(self.root/"run"),"--max-cny","1","--max-total-tokens","1000000"]
        sent = []
        def reply(req):
            sent.append(json.loads(req.content))
            return httpx.Response(200,json=dict(model="mock", usage=dict(prompt_tokens=100,
                completion_tokens=10,total_tokens=110,prompt_tokens_details=dict(cached_tokens=32)),
                choices=[dict(message=dict(content="草稿"), finish_reason="stop")]))
        factory = ModelClient.from_profile
        def connect(*args, **kwargs):
            with patch("agent.model.httpx.Client",return_value=httpx.Client(transport=httpx.MockTransport(reply))):
                return factory(*args, **kwargs)
        with patch.object(ModelClient, "from_profile", side_effect=connect), redirect_stdout(StringIO()):
            self.assertEqual(main(args+["--max-requests","1"]),2)
            self.assertEqual(main(args+["--max-requests","200","--resume"]),0)
            main(["--audit", str(self.root/"run")])
        self.assertEqual(len(sent), 8*(2+3*3))
        summary = load(self.root/"run/summary.json")
        self.assertEqual(sum(c["tokens"] for c in summary["panels"].values()), 110*len(sent))
        self.assertFalse(any(c["automatic"] for c in summary["panels"].values()))


    def test_unified_context(self):
        from .reuse import ROOT
        if not (ROOT/"SHA256SUMS").exists():self.skipTest("optional context bank")
        cfg = self.root/"mock.toml"
        cfg.write_text('[profiles.fake]\nmodel="mock"\nbase_url="http://localhost:1"\nstream=false\n'
                       '[profiles.fake.prices]\ninput=1.0\ncached=0.2\noutput=2.0', encoding="utf-8")
        args = ["--live","--config",str(cfg),"--profile","fake","--panel","unified","--groups","X",
                "--out",str(self.root/"run"),"--max-cny","1","--max-total-tokens","1000000"]
        sent = []
        def reply(req):
            sent.append(json.loads(req.content))
            return httpx.Response(200,json=dict(model="mock", usage=dict(prompt_tokens=100,
                completion_tokens=10,total_tokens=110,prompt_tokens_details=dict(cached_tokens=32)),
                choices=[dict(message=dict(content="草稿"), finish_reason="stop")]))
        factory = ModelClient.from_profile
        def connect(*args, **kwargs):
            with patch("agent.model.httpx.Client",return_value=httpx.Client(transport=httpx.MockTransport(reply))):
                return factory(*args, **kwargs)
        with patch.object(ModelClient, "from_profile", side_effect=connect), redirect_stdout(StringIO()):
            self.assertEqual(main(args+["--max-requests","1"]),2)
            self.assertEqual(main(args+["--max-requests","200","--resume"]),0)
            main(["--audit", str(self.root/"run")])
        self.assertEqual(len(sent), 133)
        summary = load(self.root/"run/summary.json")
        self.assertEqual(sum(c["tokens"] for c in summary["panels"].values()), 110*len(sent))
        self.assertFalse(any(c["automatic"] for c in summary["panels"].values()))
        self.assertEqual(sum(c["pending_review"] for c in summary["panels"].values()),45)
        self.assertEqual(sum(c["cached"] for c in summary["panels"].values()),32*133)
        self.assertEqual(sum(c["summary"] for c in summary["panels"].values()),33)
        self.assertTrue(all("tools" not in r for r in sent))
        self.assertTrue(all("当前任务\n" not in r["messages"][1]["content"] for r in sent
                            if "仅返回交接笔记" in r["messages"][0]["content"]))


class Bridge(TestCase):
    def test_blinding(self):
        item = dict(question_id="q", question="when?", question_date="now", answer="PRIVATE",
                    haystack_dates=["then"], haystack_sessions=[[dict(role="user", content="hello",
                    has_answer=True)]], answer_session_ids=["PRIVATE"])
        p = prepare("memory", [item], "sample", 1)
        self.assertNotIn("PRIVATE", dump(p))
        self.assertNotIn("has_answer", dump(p))
        r = dict(sha=p["sha"], id="q", model="m", agent="pi", version="v", budget="1", profile="test",
                 status="error", output="ignore")
        self.assertEqual(predictions(p, [r]), [dict(question_id="q", hypothesis="")])
        with self.assertRaises(ValueError):
            predictions(p, [r,r])
        with self.assertRaises(ValueError):
            predictions(p, [])

    def test_patch(self):
        i = dict(instance_id="i", repo="a/b", base_commit="abc", problem_statement="fix",
                 patch="PRIVATE", test_patch="PRIVATE", FAIL_TO_PASS="PRIVATE")
        p = prepare("swe", [i], "sample", 1)
        self.assertNotIn("PRIVATE", dump(p))
        r = dict(sha=p["sha"], id="i", base="abc", model="m", agent="dsh", version="v", budget="1",
                 profile="test", status="ok", output="diff --git a/x b/x\n")
        self.assertEqual(predictions(p, [r])[0]["model_patch"], r["output"])
        with self.assertRaises(ValueError):
            predictions(p, [dict(r, base="wrong")])
        with TemporaryDirectory() as d:
            a = Path(d)
            (a/"sample").write_text(dump([i]), encoding="utf-8")
            bridge(["prepare","swe",str(a/"sample"),"--revision","sample","--out",str(a/"p")])
            bridge(["handoff",str(a/"p"),"--out",str(a/"jobs")])
            self.assertNotIn("PRIVATE", (a/"jobs/00000.txt").read_text())
            (a/"r").write_text(dump(r), encoding="utf-8")
            bridge(["export",str(a/"p"),str(a/"r"),"--out",str(a/"pred")])
            self.assertEqual(load(a/"pred")["instance_id"], "i")
