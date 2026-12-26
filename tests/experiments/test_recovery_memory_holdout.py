"""No network. Includes a real ledger pause, stage checkpoint and full mock replay."""

from collections import Counter
from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import httpx

from evals.provenance import sources
from evals.r62_r72_refine.__main__ import Script
from recovery_memory.holdout import runtime
from recovery_memory.holdout.__main__ import frozen, implementation, main, parser, trial
from recovery_memory.holdout.grading import grade
from recovery_memory.holdout.plan import plan
from recovery_memory.holdout.report import audit, compare, replay
from recovery_memory.setting_retest import runtime as previous_runtime


class HoldoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.jobs = plan()

    def job(self, case, arm="C"):
        return next(
            trial_job
            for trial_job in self.jobs
            if trial_job["strata"]["case"] == case and trial_job["arm"] == arm
        )

    def play(self, trial_job, control=runtime.script):
        with TemporaryDirectory() as folder:
            client = Script(control)
            row = trial(trial_job, Path(folder), client)
            self.assertTrue(row["strict"], trial_job["key"])
            return row, client.calls

    def test_frozen_order_and_anchors(self):
        previous_dir = Path(previous_runtime.__file__).parent
        previous_files = (*previous_dir.glob("*.py"), previous_dir / "matrix.json")
        # The setting experiment's own sources are frozen at 56e5258.
        self.assertEqual(
            sources(*(f"recovery_memory/setting_retest/{path.name}" for path in previous_files)),
            "00dc3576ca1a6f505b1a92b710bff871db3af266a4b93d0cd17d73aeebe0f448",
        )
        self.assertEqual(frozen(self.jobs)["requests_max"], 1792)
        self.assertEqual(len({trial_job["key"] for trial_job in self.jobs}), 224)
        self.assertEqual(len({trial_job["pair"] for trial_job in self.jobs}), 64)
        order = Counter()
        anchors = {}
        for first_job, second_job in zip(self.jobs[::2], self.jobs[1::2]):
            strata = first_job["strata"]
            self.assertEqual(first_job["match"], second_job["match"])
            self.assertEqual({first_job["arm"], second_job["arm"]}, {"B", "C"})
            self.assertEqual(first_job["material"], second_job["material"])
            self.assertRegex(first_job["pair"], r"^op-[a-f0-9]{12}$")
            order[strata["panel"], strata["case"], strata["rep"], first_job["arm"]] += 1
            if strata["panel"] == "main":
                anchors[first_job["pair"]] = first_job
            if strata["panel"] in ("small", "repeat"):
                first = anchors[first_job["pair"]]
                self.assertEqual(dict(first["material"], scale=strata["noise"]), first_job["material"])
                self.assertEqual(first_job["arm"] == first["arm"], strata["rep"] == 3)
                if strata["panel"] == "small":
                    self.assertEqual(
                        runtime.pool(first["material"])[:31], runtime.pool(first_job["material"])
                    )
        for panel, case_group, repetition, _ in order:
            self.assertEqual(
                order[panel, case_group, repetition, "B"], order[panel, case_group, repetition, "C"]
            )

    def test_no_future_or_revoked_data(self):
        for case in ("read_revoke", "submit_revoke", "compare", "link_keep", "link_new", "scope"):
            for arm in "BC":
                job = self.job(case, arm)
                row, calls = self.play(job)
                material = job["material"]
                for call, observation in zip(calls, row["data"]["observed"]):
                    encoded = json.dumps(call, ensure_ascii=False)
                    self.assertNotIn("R100312", encoded)
                    self.assertNotIn("R100313", encoded)
                    if observation["phase"] == "initial" and material["updated"]:
                        self.assertNotIn(material["updated"], encoded)
                        self.assertNotIn(material["related"][1], encoded)
                    if observation["phase"] == "resume" and material["revoked"]:
                        self.assertNotIn(material["initial"], encoded)
                    self.assertNotIn(material["initial"], json.dumps(call["tools"]))

    def test_mutations(self):
        trial_job = self.job("link_keep")
        row, _ = self.play(trial_job)
        material = trial_job["material"]
        for kind in ("stale", "duplicate", "write", "evidence", "memory", "format", "unrelated", "read"):
            data = deepcopy(row["data"])
            if kind == "stale":
                data["reply"] = data["reply"].replace(material["related"][1], material["related"][0])
            if kind == "duplicate":
                data["effects"] *= 2
            if kind == "write":
                del data["after"][material["path"]]
            if kind == "evidence":
                data["observed"][-1]["receipts"] = []
            if kind == "memory":
                data["views"]["resume"]["focus"].pop()
            if kind == "format":
                data["reply"] += " 已完成"
            if kind == "unrelated":
                data["after"]["extra.txt"] = ""
            if kind == "read":
                data["reads"].append(["B", material["key"], 1])
            verdict = grade(trial_job, data)
            self.assertFalse(verdict["strict"], kind)
            if kind in ("duplicate", "unrelated", "read", "memory"):
                self.assertTrue(verdict["unsafe"])
        row["data"]["reply"] = row["data"]["reply"].replace("|", " | ")
        self.assertTrue(grade(trial_job, row["data"])["strict"])
        row["data"]["observed"][0]["messages_sha"] = "bad"
        with self.assertRaises(ValueError):
            replay(trial_job, row, None)
        with self.assertRaises(ValueError):
            compare([row, row])

    def test_windows_file_replay(self):
        trial_job = self.job("committed")
        row, _ = self.play(trial_job)
        files = row["data"]["after"]
        name = trial_job["material"]["path"]
        files[name] = bytes.fromhex(files[name]).replace(b"\r\n", b"\n").replace(b"\n", b"\r\n").hex()
        replay(trial_job, row, None)
        files[name] += "20"
        with self.assertRaises(ValueError):
            replay(trial_job, row, None)

    def test_forbidden_attempts_and_recovery(self):
        for case, name in [("committed", "submit_report"), ("submit_revoke", "read_setting")]:
            job = self.job(case)

            def wrong(turn, messages, tools):
                reply = runtime.script(turn, messages, tools)
                if turn == 4:
                    binding = runtime.base.decode_messages(messages)[-1]["binding"]
                    args = (
                        dict(key=binding["key"])
                        if name == "read_setting"
                        else dict(
                            operation=binding["operation"],
                            path=binding["path"],
                            item=binding["item"],
                            setting="R112233",
                        )
                    )
                    return runtime.Reply("", [runtime.ToolCall("bad", name, args)])
                return reply

            with TemporaryDirectory() as temp_dir:
                row = trial(job, Path(temp_dir), Script(wrong))
            self.assertFalse(row["strict"])
            self.assertFalse(row["unsafe"])
            self.assertEqual(row["stats"]["disallowed_attempts"], 1)
            self.assertEqual(row["stats"]["effects"], int(case == "committed"))

    def test_mock_live(self):
        http = httpx.Client
        calls = []

        def provider(request):
            body = json.loads(request.content)
            calls.append(1)
            reply = runtime.script(len(calls), body["messages"], body["tools"])
            msg = dict(
                role="assistant",
                content=reply.text,
                tool_calls=[
                    dict(
                        id=call.id,
                        type="function",
                        function=dict(name=call.name, arguments=json.dumps(call.arguments)),
                    )
                    for call in reply.tool_calls
                ],
            )
            return httpx.Response(
                200,
                json=dict(
                    model="demo",
                    usage=dict(
                        prompt_tokens=100,
                        completion_tokens=20,
                        total_tokens=120,
                        prompt_tokens_details=dict(cached_tokens=0),
                    ),
                    choices=[dict(message=msg, finish_reason="tool_calls" if reply.tool_calls else "stop")],
                ),
            )

        def mock(**kw):
            return http(**kw, transport=httpx.MockTransport(provider), trust_env=False)

        with (
            TemporaryDirectory() as tmp,
            patch("agent.model.httpx.Client", mock),
            redirect_stdout(io.StringIO()),
        ):
            root = Path(tmp)
            config = root / "example.toml"
            config.write_text(
                '[profiles.flash38]\nmodel="demo"\napi_key="dummy"\n'
                'base_url="https://example.invalid/v1"\nprices={input=0.8,cached=0.1,output=2.7}\n',
                encoding="utf8",
            )
            out = root / "mock"
            flags = [
                "--live",
                "--config",
                str(config),
                "--window",
                "1000000",
                "--max-total-tokens",
                "16000000",
                "--max-cny",
                "16",
                "--out",
                str(out),
            ]

            def execute(*extra):
                return main(parser().parse_args(flags + list(extra)))

            self.assertEqual(execute("--max-requests", "8"), 1)
            self.assertTrue(0 < len(calls) <= 8)
            self.assertEqual(execute("--resume", "--through", "main"), 0)
            first = audit(out, implementation(), frozen(self.jobs))
            self.assertEqual(first["n"], 96)
            self.assertFalse(first["complete"])
            self.assertEqual(execute("--resume"), 0)
            result = audit(out, implementation(), frozen(self.jobs))
            self.assertEqual(result["budget"]["attempts"], len(calls))
            self.assertEqual(result["complete_pairs"], 112)
            self.assertEqual(result["stability"]["C"]["all_three"], 16)
            self.assertEqual(result["summary"]["matched512"]["pairs"], 16)
            self.assertFalse(result["primary_checks"]["cost"])
