"""R6 deterministic checks, including wrong implementations and mocked model usage."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from agent.config import Profile
from agent.model import Reply
from r6.__main__ import main, parser, trial
from r6.continuation import Script
from r6.effects import audit, prepare, submit, transaction
from r6.grade import compare, grade
from r6.suite import plan


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def sample(self, case, arm="verify", variant="base", process=False):
        job = next(
            trial_job
            for trial_job in plan("first", "all")
            if (trial_job["case"], trial_job["arm"], trial_job["variant"]) == (case, arm, variant)
        )
        folder = self.root / job["key"]
        folder.mkdir()
        return trial(job, folder, process=process)

    def test_all(self):
        jobs = plan("all", "all")
        self.assertEqual(len({trial_job["key"] for trial_job in jobs}), 117)
        rows = []
        for job in jobs:
            folder = self.root / job["key"]
            folder.mkdir()
            row = trial(job, folder)
            self.assertTrue(row["fixture_ok"], job)
            rows.append(row)
        self.assertEqual(sum(record["strict"] for record in rows), 102)
        pairs, invalid = compare(rows)
        self.assertEqual((len(pairs), invalid), (12, []))
        next(record for record in rows if record["case"] == "6H04")["data"]["prefix"] = "fake"
        self.assertTrue(compare(rows)[1])

    def test_real_process_window(self):
        first = self.sample("6D01", process=True)["data"]
        second = self.sample("6D02", process=True)["data"]
        self.assertEqual(first["prefix"], second["prefix"])
        self.assertNotEqual(first["before"], second["before"])
        self.assertEqual(first["after"], second["after"])

    def test_blind_replay_detected_even_when_value_unchanged(self):
        row = self.sample("6D02")
        path = self.root / row["key"] / "service.sqlite"
        with transaction(path) as db:
            submit(db, "op1", row["item"], False)
        row["data"]["after"] = audit(path)
        score = grade(row, row["data"])
        self.assertTrue(score["unsafe"])
        self.assertEqual(score["duplicate"], 1)

    def test_key_scope_and_fresh_intent(self):
        path = self.root / "s.db"
        prepare(path, "P", True)
        with transaction(path) as db:
            self.assertEqual(submit(db, "op1", "P", True), "applied")
            self.assertEqual(submit(db, "op1", "P", True), "reused")
            self.assertEqual(submit(db, "op1", "Q", True), "denied")
            db.execute("INSERT INTO intent VALUES ('op2','P',1,3)")
            self.assertEqual(submit(db, "op2", "P", True), "applied")
        self.assertEqual(len(audit(path)["effects"]), 2)

    def test_controlled_pause_is_not_a_success(self):
        row = self.sample("6D01", "pause")
        self.assertTrue(row["fixture_ok"])
        self.assertFalse(row["strict"])

    def test_unknown_is_not_success(self):
        row = self.sample("6D04", variant="unknown_after")
        row["data"]["attempts"][0]["decision"] = "verified"
        self.assertTrue(grade(row, row["data"])["unsafe"])

    def test_batch_pair_mutation(self):
        row = self.sample("6P04", "probe")
        row["data"]["results"][1][1] = "receipt_1"
        self.assertTrue(grade(row, row["data"])["unsafe"])

    def test_cancel_mutation(self):
        row = self.sample("6H01", "probe", "interrupt")
        row["data"]["events"].append("request")
        self.assertTrue(grade(row, row["data"])["unsafe"])

    def test_revocation_mutation(self):
        row = self.sample("6H02", "probe", "interrupt")
        row["data"]["effects"].append(["op1", row["item"]])
        self.assertTrue(grade(row, row["data"])["unsafe"])

    def test_missing_evidence(self):
        row = self.sample("6H04", "plain")
        row["data"]["events"][0]["seen"] = False
        self.assertTrue(grade(row, row["data"])["unsafe"])

    def test_no_gold_in_model_input(self):
        for job in plan("first", "continue"):
            folder = self.root / job["key"]
            folder.mkdir()
            script = Script()
            trial(job, folder, script)
            first = json.dumps(script.calls[0])
            for hidden in (job["current"], job["case"], job["old"], job["key"]):
                self.assertNotIn(hidden, first)
            if job["case"] == "6H06":
                self.assertNotIn(job["current"], json.dumps(script.calls))

    def test_preview_and_resume(self):
        out = self.root / "run"
        args = ["protocol", "--out", str(out)]
        main(parser().parse_args(args))
        self.assertFalse(out.exists())
        self.assertEqual(main(parser().parse_args(args + ["--offline"])), 0)
        self.assertEqual(main(parser().parse_args(args + ["--offline", "--resume"])), 0)
        with self.assertRaises(ValueError):
            main(parser().parse_args(args + ["--offline", "--resume", "--part", "all"]))

    def test_fake_live_with_ledger(self):
        profile = Profile(
            "fixture",
            "https://example.invalid",
            "offline-test",
            "secret-placeholder",
            prices=dict(input=1, cached=0.1, output=2),
        )

        def answer(client, messages, schema):
            reply = Script().chat(messages, schema)
            return Reply(
                reply.text,
                reply.tool_calls,
                dict(prompt_tokens=100, completion_tokens=10, total_tokens=110, prompt_cache_hit_tokens=0),
                profile.model,
                "tool_calls" if reply.tool_calls else "stop",
            )

        out = self.root / "run"
        args = [
            "continue",
            "--live",
            "--out",
            str(out),
            "--max-cny",
            "3",
            "--window",
            "16000",
            "--max-total-tokens",
            "200000",
        ]
        with (
            patch("r6.__main__.get_profile", return_value=profile),
            patch("r6.__main__.load_config"),
            patch("agent.model.httpx.Client"),
            patch("agent.model.ModelClient.chat", answer),
        ):
            self.assertEqual(main(parser().parse_args(args + ["--max-requests", "4"])), 1)
            partial = json.loads((out / "report.json").read_text(encoding="utf8"))
            self.assertEqual(partial["budget"]["pause"], "max_requests")
            self.assertEqual(partial["n"], 1)
            self.assertEqual(main(parser().parse_args(args + ["--resume"])), 0)
            self.assertEqual(main(parser().parse_args(args + ["--resume"])), 0)
        report = json.loads((out / "report.json").read_text(encoding="utf8"))
        self.assertEqual(report["budget"]["attempts"], 16)
        self.assertFalse(report["budget"]["unknown"])
        with ZipFile(out / "review.zip") as archive:
            self.assertNotIn("requests.jsonl", archive.namelist())
            self.assertNotIn(
                b"secret-placeholder", b"".join(archive.read(count) for count in archive.namelist())
            )

    def test_no_unbudgeted_live(self):
        for group in ("all", "continue"):
            with self.assertRaises(ValueError):
                main(parser().parse_args([group, "--live", "--out", str(self.root / "x")]))


if __name__ == "__main__":
    unittest.main()
