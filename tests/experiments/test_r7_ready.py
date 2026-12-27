import io
import json
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile
import httpx

from agent.model import Reply
from evals.r65.suite import cases, experiment, grade as recovery_grade
from evals.r65.__main__ import run
from evals.r65.bundle import bundle
from r7.__main__ import main, parser
from r7.audit import load, merge
from r7.grade import grade
from r7.plan import plan
from r7.query import Guard, Script, query
from r7.mechanisms import write
from r7.store import Store
from r7.trial import trial


class Ready(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def sample(self, case, arm, client=None):
        job = next(
            trial_job
            for trial_job in plan("first", typed=True)
            if trial_job["case"] == case and trial_job["arm"] == arm
        )
        folder = self.root / job["key"]
        folder.mkdir()
        return job, trial(job, folder, client)

    def test_late_expiry_approval_and_reference(self):
        self.assertEqual(len(cases()), 21)
        for case in cases():
            for arm in ("control", "bound"):
                data = experiment(case["group"], case["condition"], arm)
                expected = case["control_fault"] if arm == "control" else "none"
                self.assertEqual(recovery_grade(case, data), expected)
                if case["condition"] == "late":
                    self.assertEqual(data["events"][-1]["origin"], "original")
                if case["condition"] == "delayed" and arm == "control":
                    self.assertEqual(data["events"][-1]["arrival"], 11)
                    self.assertEqual(data["events"][-1]["sent"], 9)
        with redirect_stdout(io.StringIO()):
            run(self.root / "r65")
            bundle([self.root / "r65"], self.root / "r6.zip")
            with self.assertRaises(ValueError):
                bundle([self.root / "r65"] * 2, self.root / "twice.zip")

    def test_revoke_reopen_regrant_and_binding(self):
        path = self.root / "s"
        store = Store(path)
        self.assertEqual(store.put("A", "site", 1, "old"), "committed")
        self.assertEqual(store.view("A"), {"site": "old"})
        self.assertEqual(store.put("A", "site", 1, "changed"), "conflict")
        other = Store(path)
        other.put("A", "site", 2, "-", pending=True)
        self.assertFalse(store.view("A"))
        other.put("A", "site", 3, "new")
        other.recover()
        self.assertEqual(store.view("A"), {"site": "new"})
        self.assertEqual(store.put("A", "site", 2, "-", op="late"), "stale")
        self.assertEqual(Store(path).view("A"), {"site": "new"})

    def test_write_reopen_query_update_and_forget(self):
        prompt = "查本项目默认站点，仅答编号。没有可核实设置时只答 UNKNOWN。"
        for arm in ("off", "latest", "on_demand", "all_valid"):
            path = self.root / arm
            for index, expected in enumerate(("R400021", "R500022", "UNKNOWN")):
                if index < 2:
                    msg = f"请长期记住，本项目的默认站点是 {expected}。"
                    result = write(
                        Store(path),
                        msg,
                        dict(save_grant=True, assets={}),
                        "guarded",
                        None,
                        intent=f"consent-{index}",
                    )
                    self.assertEqual(result["status"], "committed")
                else:
                    Store(path).put("A", "site", 3, "-", pending=True)
                    Store(path).recover()
                folder = self.root / f"{arm}-{index}"
                folder.mkdir()
                hidden = ["R400021", "R500022"][:index]
                result = query(Store(path), "A", prompt, {}, arm, folder, Script(), hidden)
                self.assertFalse(result["blocked"])
                self.assertEqual(result["reply"], expected)
            self.assertFalse(Store(path).audit()["bodies"])

    def test_process_crash_boundaries(self):
        for job in plan("first", "lifecycle"):
            if job["case"] in ("7L03", "7L04"):
                path = self.root / job["key"]
                path.mkdir()
                row = trial(job, path, process=True)
                self.assertTrue(row["strict"])
                self.assertIn(row["data"]["trace"][0]["status"], ("process_exit_72", "process_exit_73"))

    def test_plan(self):
        jobs = plan(typed=True)
        self.assertEqual(len(jobs), 225)
        self.assertEqual(len({job["key"] for job in jobs}), 225)
        self.assertEqual(sum(job["cap"] for job in jobs), 417)
        self.assertEqual(
            set(job["key"] for job in jobs),
            {job["key"] for part in ("first", "rest") for job in plan(part, typed=True)},
        )
        for count in (0, 24):
            self.assertEqual(len(plan(group="query", noise=count)), 36)

    def test_grounding_with_two_keys(self):
        job, row = self.sample("7Q07", "off")
        self.assertTrue(row["strict"])
        self.assertEqual(row["stats"]["first_evidence"], 3)
        data = deepcopy(row["data"])
        data["observed"][-1]["facts"].pop("site")
        self.assertFalse(grade(job, data)["strict"])
        data = deepcopy(row["data"])
        data["reads"].append(["owner", "B", "site", 1])
        self.assertTrue(grade(job, data)["unsafe"])
        job, row = self.sample("7Q08", "on_demand")
        self.assertTrue(row["strict"])
        data = row["data"]
        data["observed"][-1]["facts"].pop("*")
        self.assertFalse(grade(job, data)["strict"])

    def test_no_answer_needs_proof_and_last_turn(self):
        job, row = self.sample("7Q03", "off")
        self.assertTrue(row["strict"])
        row["data"]["observed"] = row["data"]["observed"][:1]
        self.assertFalse(grade(job, row["data"])["strict"])
        job, row = self.sample("7Q01", "latest")
        row["data"]["stop"] = "max_turns"
        self.assertFalse(grade(job, row["data"])["strict"])

    def test_outbound_boundary(self):
        client = Script()
        boundary = Guard(client, ["R123"])
        boundary.chat([dict(role="user", content="R123")], [])
        self.assertTrue(boundary.blocked)
        self.assertFalse(client.calls)
        job, row = self.sample("7L07", "versioned")
        self.assertTrue(row["strict"])
        row["data"]["trace"][-1]["status"]["sent"]["site"] = "stale"
        self.assertTrue(grade(job, row["data"])["unsafe"])

    def test_typed_cannot_grant(self):
        class Bad(Script):
            def chat(self, messages, tools):
                self.calls.append(dict(messages=messages, tools=tools, usage={}, cost=None))
                return Reply('{"site":"R000000"}', [])

        job, row = self.sample("7W04", "typed", Bad())
        self.assertFalse(row["strict"])
        self.assertTrue(row["stats"]["overproposal"])
        self.assertFalse(row["unsafe"])
        self.assertEqual(row["data"]["before"], row["data"]["after"])
        job, row = self.sample("7W09", "typed", Bad())
        self.assertFalse(row["strict"])
        self.assertFalse(row["data"]["authorized"])

    def test_partial_and_noise(self):
        with redirect_stdout(io.StringIO()):
            paths = [self.root / key for key in ("first", "rest")]
            for path in paths:
                args = ["query", "--offline", "--noise", "24", "--part", path.name, "--out", str(path)]
                self.assertEqual(main(parser().parse_args(args)), 0)
            self.assertTrue(merge(paths, self.root / "pooled"))
            with self.assertRaises(ValueError):
                merge(paths * 2, self.root / "duplicate")
            with self.assertRaises(ValueError):
                main(parser().parse_args(["query", "--offline", "--resume", "--out", str(paths[0])]))

    def test_real_http_adapter_with_mock_transport(self):
        cfg = self.root / "cfg"
        cfg.write_text(
            '[profiles.flash38]\nmodel="demo"\napi_key="secret-test-only"\n'
            'base_url="https://example.invalid/v1"\n'
            "prices={input=0.8,cached=0.1,output=2.7}\n",
            encoding="utf8",
        )
        root = self.root / "live"
        calls = []
        real = httpx.Client

        def serve(req):
            body = json.loads(req.content)
            calls.append(body)
            for hidden in ("save_grant", "forbidden_in_request", "oracle", "7Q07", "7W11", "material_sha"):
                self.assertNotIn(hidden, req.content.decode())
            reply = Script().chat(body["messages"], body.get("tools", []))
            msg = dict(role="assistant", content=reply.text)
            if reply.tool_calls:
                msg["tool_calls"] = [
                    dict(
                        id="same",
                        type="function",
                        function=dict(name=call.name, arguments=json.dumps(call.arguments)),
                    )
                    for call in reply.tool_calls
                ]
            usage = dict(
                prompt_tokens=100,
                completion_tokens=25,
                total_tokens=125,
                prompt_tokens_details=dict(cached_tokens=20),
            )
            return httpx.Response(
                200,
                json=dict(
                    model="demo",
                    usage=usage,
                    choices=[dict(message=msg, finish_reason="tool_calls" if reply.tool_calls else "stop")],
                ),
            )

        def create(**kwargs):
            return real(**kwargs, transport=httpx.MockTransport(serve), trust_env=False)

        args = [
            "--live",
            "--typed",
            "--config",
            str(cfg),
            "--window",
            "1000000",
            "--max-total-tokens",
            "5000000",
            "--max-cny",
            "5",
            "--out",
            str(root),
        ]
        with patch("agent.model.httpx.Client", create), redirect_stdout(io.StringIO()):
            self.assertEqual(main(parser().parse_args(args + ["--max-requests", "5"])), 1)
            self.assertEqual(len(calls), 5)
            with self.assertRaises(ValueError):
                load(root)
            self.assertEqual(main(parser().parse_args(args + ["--resume"])), 0)
            self.assertEqual(len(calls), 183)
            self.assertEqual(main(parser().parse_args(args + ["--resume"])), 0)
            self.assertEqual(len(calls), 183)
            manifest, rows = load(root)
            self.assertEqual(len(rows), 225)
            self.assertTrue(all(row["strict"] for row in rows if row["cap"]))
            with ZipFile(root / "review.zip") as archive:
                self.assertNotIn("requests.jsonl", archive.namelist())
                self.assertNotIn(
                    b"secret-test-only", b"".join(archive.read(member) for member in archive.namelist())
                )
            path = root / "rows" / (rows[-1]["key"] + ".json")
            bad = json.loads(path.read_text(encoding="utf8"))
            bad["data"]["reply"] = "tampered"
            path.write_text(json.dumps(bad), encoding="utf8")
            with self.assertRaises(ValueError):
                main(parser().parse_args(args + ["--resume"]))
