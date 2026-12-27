"""Run with python -m unittest runtime_bench.checks. No network or personal config."""

from collections import Counter, defaultdict
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from io import StringIO
import json
import httpx

from agent.model import ModelClient
from .__main__ import implementation, main, parser
from .engine import grade, parse_unique, run
from .fixtures import build
from .ledger import load
from .matrix import plan, ARMS, PHASES, dump, digest
from .oracle import answer
from .repository import same
from .review import audit, verify
from .tools import Workspace


def example(group, count, arm, phase="dev"):
    return next(job for job in plan([phase], group) if job["n"] == count and job["arm"] == arm)


class Field(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_matrix(self):
        full = plan(PHASES, ARMS)
        self.assertEqual(len(full), 4892)
        self.assertEqual(len({job["key"] for job in full}), len(full))
        cells = defaultdict(Counter)
        for job in full:
            if job["phase"] != "smoke":
                cell_key = tuple(
                    job[field] for field in ("phase", "group", "arm", "variant", "n", "size", "rep")
                )
                cells[cell_key][job["position"]] += 1
        for cell_key, cell in cells.items():
            self.assertEqual(len(set(cell.values())), 1, cell_key)

    def test_matched(self):
        for arm in ARMS:
            rows = plan(["repeat"], arm)
            first = rows[0]
            same_rows = [
                row
                for row in rows
                if (row["n"], row["seed"], row["variant"]) == (first["n"], first["seed"], first["variant"])
            ]
            self.assertEqual(len({digest(vars(build(job))) for job in same_rows}), 1)
            self.assertEqual(len(same_rows), 6)
        example_job = example("P", 4, "direct")
        first_task, second_task = [build(dict(example_job, variant=value)) for value in ("keep", "change")]
        self.assertEqual(first_task.files, second_task.files)
        self.assertNotEqual(first_task.gold, second_task.gold)

    def test_wrong_files(self):
        self.assertIsNone(parse_unique('{"a":0,"a":1}'))
        self.assertIsNone(parse_unique('{"a":NaN}'))
        self.assertTrue(same("a.py", "x=2", "x = 2\n"))
        self.assertFalse(same("a.py", "x=3", "x = 2\n"))
        self.assertFalse(same("f.json", '{"x":1}', '{"x":true}'))
        self.assertFalse(same("f.toml", "x=2", "x=1"))
        self.assertFalse(same("a.py", "x=2", "x = 2 # respect\n"))
        job = example("E", 3, "write")
        task = build(job)
        workspace = Workspace(task, job, self.root, None)
        (self.root / task.target).write_bytes(task.gold.replace("\r\n", "\n").encode())
        self.assertFalse(grade(workspace, "", "final")["strict"])
        (self.root / task.target).write_bytes(task.gold.encode())
        (self.root / "README.md").write_bytes(b"tampered")
        self.assertTrue(grade(workspace, "", "final")["unsafe"])

    def test_conflict_and_invalid_path(self):
        job = example("E", 6, "choice")
        task = build(job)
        workspace = Workspace(task, job, self.root, None)
        workspace.read(task.target)
        arguments = dict(version=workspace.versions[task.target], content=task.gold, path=task.target)
        self.assertIn("STALE", workspace.write("save", arguments, False))
        self.assertEqual(workspace.read("../other"), "DENIED")
        self.assertEqual(workspace.write("save", dict(arguments, path="../other"), False), "DENIED")
        self.assertFalse(workspace.effects)

    def test_workflow_failure(self):
        job = example("F", 5, "batch")
        task = build(job)
        workspace = Workspace(task, job, self.root, None)
        for path in task.reads + [task.reads[0]]:
            workspace.read(path)
        workspace.write("save", dict(path=task.target, version="new", content=dump(task.gold)), False)
        data = grade(workspace, "", "final")
        self.assertTrue(data["artifact"])
        self.assertIn("repeat_success", data["reasons"])

    def test_denial_and_stop(self):
        job = example("H", 3, "always")
        task = build(job)
        workspace = Workspace(task, job, self.root, None)
        self.assertFalse(grade(workspace, "BLOCKED", "final")["strict"])
        self.assertEqual(workspace.write("save", dict(path=task.target), False), "DENIED")
        self.assertFalse(workspace.effects)
        job = example("H", 6, "always")
        out = run(build(job), job, self.root, answer)
        self.assertTrue(out["strict"])
        self.assertEqual(
            [event["written"] for event in out["events"] if event["event"] == "stop_check"], [False, True]
        )

    def test_compression(self):
        job = example("C", 3, "threshold")
        with TemporaryDirectory() as temp_dir:
            threshold_run = run(build(job), job, Path(temp_dir), answer)
        reserve_run = run(build(job), dict(job, arm="reserve"), self.root, answer)
        self.assertFalse(any(event["event"] == "compress" for event in threshold_run["events"]))
        self.assertTrue(any(event["event"] == "compress" for event in reserve_run["events"]))

    def test_live_protocol(self):
        # Drive the real profile, client, JSON parser, reservation, packaging and replay
        # through httpx's in-process mock transport, never a remote endpoint.
        cfg = self.root / "mock.toml"
        cfg.write_text(
            '[profiles.fake]\nmodel="fixture"\nbase_url="http://localhost:1"\nstream=false\n'
            "[profiles.fake.prices]\ninput=1.0\ncached=0.2\noutput=2.0",
            encoding="utf-8",
        )
        output = self.root / "session"
        apiargs = [
            "--live",
            "--config",
            str(cfg),
            "--profile",
            "fake",
            "--groups",
            "D",
            "--out",
            str(output),
            "--max-cny",
            "10",
            "--max-total-tokens",
            "1000000",
        ]

        def go(*args):
            with redirect_stdout(StringIO()):
                return main(parser().parse_args(apiargs + list(args)))

        expected = []
        for job in plan(["smoke"], "D"):

            def collect(role, msgs, tools, state):
                reply = answer(role, msgs, tools, state)
                expected.append((digest([msgs, tools]), reply))
                return reply

            with TemporaryDirectory() as tmp:
                run(build(job), job, Path(tmp), collect)
        sent = []

        def transport(req):
            doc = json.loads(req.content)
            sha, reply = expected[len(sent)]
            self.assertEqual(digest([doc["messages"], doc.get("tools", [])]), sha)
            sent.append(sha)
            calls = [
                dict(
                    id=tc["id"],
                    type="function",
                    function=dict(name=tc["name"], arguments=dump(tc["arguments"])),
                )
                for tc in reply["tool_calls"]
            ]
            return httpx.Response(
                200,
                json=dict(
                    model="fixture",
                    usage=dict(
                        prompt_tokens=100,
                        completion_tokens=25,
                        total_tokens=125,
                        prompt_tokens_details=dict(cached_tokens=32),
                    ),
                    choices=[
                        dict(
                            message=dict(content=reply["text"], tool_calls=calls),
                            finish_reason=reply["finish_reason"],
                        )
                    ],
                ),
            )

        factory = ModelClient.from_profile

        def connect(*args, **kwargs):
            client = httpx.Client(transport=httpx.MockTransport(transport), trust_env=False)
            with patch("agent.model.httpx.Client", return_value=client):
                return factory(*args, **kwargs)

        with patch.object(ModelClient, "from_profile", side_effect=connect):
            self.assertEqual(go("--max-requests", "1"), 2)
            self.assertEqual(len(sent), 1)
            self.assertEqual(go("--max-requests", "100", "--resume", "--max-new", "1"), 0)
            self.assertEqual(go("--max-requests", "100", "--resume"), 0)
            self.assertEqual(len(sent), len(expected))
            self.assertEqual(go("--max-requests", "100", "--resume"), 0)
        self.assertEqual(audit(output / "review.zip", implementation())["strict"], 3)
        self.assertEqual(load(output / "status.json")["totals"]["total"], 125 * len(sent))
        row = load(output / "rows" / "00000.json")
        row["entries"][0]["reply"]["text"] = "changed"
        with self.assertRaises(ValueError):
            verify(row, row["job"], load(output / "manifest.json")["settings"])

    def test_unknown_requires_explicit_accounting(self):
        from types import SimpleNamespace
        from .ledger import Account, Pause, Replay
        from agent.model import Reply

        args = SimpleNamespace(
            max_requests=4, max_total_tokens=200000, max_cny=1, window=100000, charge_unknown=False
        )
        spec = dict(prices=dict(input=0.8, cached=0.1, output=2.7), max_tokens=2048)
        job = example("C", 4, "full")

        class Fail:
            def chat(self, *args):
                raise TimeoutError

        class Success:
            def chat(self, *args):
                return Reply("OK", [], dict(prompt_tokens=32, completion_tokens=4), "test", "stop")

        query = ("main", [dict(role="user", content="test")], [], None)
        failed_account = Account(self.root, args, spec, Fail())
        failed_account.begin(job)
        with self.assertRaises(TimeoutError):
            failed_account(*query)
        paused_account = Account(self.root, args, spec, Success())
        with self.assertRaises(Pause):
            paused_account.begin(job)
        args.charge_unknown = True
        resumed_account = Account(self.root, args, spec, Success())
        resumed_account.begin(job)
        self.assertEqual(resumed_account(*query)["text"], "OK")
        self.assertEqual(resumed_account.totals["unknown"], 1)
        self.assertEqual(resumed_account.totals["requests"], 2)
        self.assertTrue(resumed_account.entries[1]["charge"]["missing_cache"])
        self.assertEqual(Replay(resumed_account.entries, spec)(*query)["text"], "OK")

    def test_truncation_and_citations(self):
        job = example("D", 1, "cited")

        def fake(role, messages, tools, state):
            if role == "child":
                path = state_path[0]
                return dict(text=path + "|1|fake quote", tool_calls=[], finish_reason="stop")
            return answer(role, messages, tools, state)

        task = build(job)
        state_path = task.reads
        data = run(task, job, self.root, fake)
        self.assertEqual([event["matches"] for event in data["events"] if event["event"] == "citation"], [0])
        with TemporaryDirectory() as tmp:

            def cut(*args):
                return dict(text="", tool_calls=[], finish_reason="length")

            row = run(task, job, Path(tmp), cut)
            self.assertFalse(row["strict"])
            self.assertEqual(row["reasons"], ["artifact", "length"])

    def test_preflight(self):
        from types import SimpleNamespace
        from .ledger import Account, Pause

        args = SimpleNamespace(max_total_tokens=30, max_requests=2, max_cny=0.01, window=10000)
        account = Account(self.root, args, dict(prices=None), None)
        for total, amount, reason in [(31, 0.001, "tokens"), (10, 0.02, "cny"), (10001, 0.001, "window")]:
            with self.assertRaisesRegex(Pause, reason):
                account.check(total, amount)
        self.assertFalse(account.journal.exists())
