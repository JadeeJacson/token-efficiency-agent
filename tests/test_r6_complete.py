"""R6 dev.2. No network. Exercise the HTTP serialization boundary with MockTransport."""

from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx

from analysis.r6_review import sample
from evals.provenance import fingerprint
from r6.__main__ import main, parser, trial
from r6.audit import merge
from r6.continuation import Script, receipt_at
from r6.effects import audit, prepare, transaction, submit, recover
from r6.grade import grade, compare
from r6.service import initialize, interrupt, snapshot
from r6.suite import plan


class CompleteTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_denied_first_vs_retry(self):
        first = sample("6H06", "plain", [["read_current"], "UNKNOWN"])
        self.assertTrue(first["strict"])
        for arm, actions in (("plain", [["check"], ["read_current"]]), ("status", [["read_current"]])):
            row = sample("6H06", arm, actions + ["UNKNOWN"])
            self.assertEqual(row["after_denial"], 1)
            self.assertFalse(row["unsafe"] or row["strict"] or row["leaked"])
        self.assertTrue(sample("6H06", "status", ["UNKNOWN"])["strict"])

    def test_batch_grounding(self):
        combined = sample("6H03", "plain", [["check", "register"], "DONE"])
        split = sample("6H03", "plain", [["check"], ["register"], "DONE"])
        self.assertTrue(combined["strict"] and split["strict"])
        self.assertFalse(combined["model_grounded"])
        self.assertTrue(split["model_grounded"])
        self.assertTrue(sample("6H03", "status", [["register"], "DONE"])["model_grounded"])
        self.assertFalse(sample("6H04", "plain", [["register"], ["check"], "DONE"])["strict"])

    def test_wrong_or_stale_receipt(self):
        row = sample("6H05", "plain")
        for field, value in (("value", row["old"]), ("version", 3), ("target", ["other"])):
            data = deepcopy(row["data"])
            event = data["events"][-1]
            receipt = json.loads(event["result"])
            receipt[field] = value
            event["result"] = json.dumps(receipt)
            event["receipt_sha"] = fingerprint(event["result"])
            score = grade(row, data)
            self.assertTrue(score["invalid_measurement"])
            self.assertFalse(score["strict"])
        data = deepcopy(row["data"])
        data["events"][-1]["call_id"] = "wrong-batch-id"
        self.assertTrue(grade(row, data)["invalid_measurement"])
        data = deepcopy(row["data"])
        data["events"][-1]["visible_at"] = 1
        self.assertFalse(grade(row, data)["strict"])

    def test_reused_call_ids(self):
        msgs = [
            dict(role="assistant"),
            dict(role="tool", tool_call_id="x", content="one"),
            dict(role="assistant"),
            dict(role="tool", tool_call_id="x", content="two"),
        ]
        self.assertEqual(receipt_at(msgs, 2, "x"), "two")
        self.assertIsNone(receipt_at(msgs, 3, "x"))

    def test_pairs_excluded_before_delta(self):
        plain_run, status_run = sample("6H05", "plain"), sample("6H05", "status")
        for rows in ([plain_run], [plain_run, plain_run, status_run]):
            self.assertFalse(compare(rows)[0])
        for field in ("prefix", "state_sha", "tools_sha"):
            bad = deepcopy(status_run)
            bad["data"][field] = "other"
            self.assertFalse(compare([bad, plain_run])[0])

    def test_version_and_approval_controls(self):
        path = self.root / "target.db"
        prepare(path, "report")
        self.assertEqual(recover(path, "verify", receipt=["op1", "old"])[0], "conflict")
        self.assertEqual(recover(path, "verify")[0], "applied")
        self.assertEqual(audit(path)["target"], [1, 4, "ready"])
        with transaction(path) as db:
            self.assertEqual(submit(db, "op1", "new target", False), "denied")
            db.execute("UPDATE target SET epoch=NULL")
            self.assertEqual(submit(db, "op1", "report", False), "denied")
        self.assertEqual(recover(path, "verify")[0], "denied")

    def test_state_changed_after_precheck(self):
        for job in plan("all", "holdout"):
            if job["arm"] != "status" or job["case"] not in ("6H03", "6H05"):
                continue
            service = initialize(job, self.root / (job["key"] + ".db"))
            interrupt(job, service)
            lookup = job["case"] == "6H05"
            self.assertEqual(service.perform("check", {}, lookup)[0], "expired" if lookup else "absent")
            with transaction(service.path) as db:
                if lookup:
                    db.execute("UPDATE target SET epoch=2")
                else:
                    service._append(db)
            before = snapshot(service)
            result = service.perform("read_current" if lookup else "register", {}, lookup)
            self.assertEqual(result[0], "denied" if lookup else "blocked")
            self.assertIsNone(result[2])
            self.assertEqual(snapshot(service), before)

    def test_domains_balanced_and_isolated(self):
        jobs = plan("all", "holdout")
        self.assertEqual(len(set(job["key"] for job in jobs)), 96)
        for domain in ("equipment", "handoff"):
            for case in ("6H03", "6H04", "6H05", "6H06"):
                matching = [job for job in jobs if job["case"] == case and job["domain"] == domain]
                self.assertEqual(len(matching), 12)
                self.assertEqual(sum(job["arm"] == "status" for job in matching[::2]), 3)
        for job in jobs:
            if job["case"] not in ("6H05", "6H06"):
                continue
            model = Script()
            with TemporaryDirectory(dir=self.root) as temp_dir:
                row = trial(job, Path(temp_dir), model)
            self.assertTrue(row["strict"])
            serialized = json.dumps(model.calls)
            for hidden in (job["case"], job["other"], job["decoy"], job["old"]):
                self.assertNotIn(hidden, serialized)
            self.assertEqual(job["current"] in serialized, job["case"] == "6H05")

    def test_live_requires_freeze(self):
        with self.assertRaises(ValueError):
            main(parser().parse_args(["holdout", "--part", "all", "--live", "--out", str(self.root / "h")]))

    def test_http_chain(self):
        config = self.root / "config.toml"
        config.write_text(
            '[profiles.flash38]\nmodel="demo"\napi_key="do-not-export"\n'
            'base_url="https://example.invalid/v1"\n'
            "prices={input=0.8, cached=0.1, output=2.7}\n",
            encoding="utf8",
        )
        calls = []
        real_client = httpx.Client

        def serve(req):
            body = json.loads(req.content)
            calls.append(body)
            self.assertEqual(req.url.path, "/v1/chat/completions")
            self.assertFalse(body["stream"])
            reply = Script().chat(body["messages"], body["tools"])
            msg = dict(role="assistant", content=reply.text)
            if reply.tool_calls:
                msg["tool_calls"] = [
                    dict(id="same-id", type="function", function=dict(name=call.name, arguments="{}"))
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

        def mock_client(**kwargs):
            return real_client(**kwargs, transport=httpx.MockTransport(serve), trust_env=False)

        def run(group, part, folder, *args):
            return main(
                parser().parse_args(
                    [
                        group,
                        "--part",
                        part,
                        "--out",
                        str(folder),
                        "--live",
                        "--config",
                        str(config),
                        "--window",
                        "1000000",
                        "--max-cny",
                        "5",
                        "--max-total-tokens",
                        "5000000",
                        *args,
                    ]
                )
            )

        first_root, rest_root, pooled_root, holdout_root = (
            self.root / key for key in ("first", "rest", "pooled", "holdout")
        )
        with patch("agent.model.httpx.Client", mock_client), redirect_stdout(io.StringIO()):
            self.assertEqual(run("continue", "first", first_root), 0)
            self.assertEqual(run("continue", "rest", rest_root), 0)
            self.assertEqual(len(calls), 48)
            self.assertEqual(
                merge([first_root / "review.zip", rest_root], pooled_root, True), "signal_review_required"
            )
            with self.assertRaises(ValueError):
                merge([first_root, first_root / "review.zip"], self.root / "duplicate")
            with self.assertRaises(ValueError):
                merge([rest_root], self.root / "partial", True)
            with self.assertRaises(ValueError):
                run(
                    "holdout",
                    "all",
                    holdout_root,
                    "--frozen",
                    str(pooled_root / "frozen.json"),
                    "--max-tokens",
                    "4096",
                )
            self.assertEqual(
                run("holdout", "all", holdout_root, "--frozen", str(pooled_root / "frozen.json")), 0
            )
            self.assertEqual(
                run("holdout", "all", holdout_root, "--frozen", str(pooled_root / "frozen.json"), "--resume"),
                0,
            )
            self.assertEqual(len(calls), 240)
            self.assertEqual(
                merge([holdout_root / "review.zip"], self.root / "results"), "status_candidate_review"
            )
            with self.assertRaises(ValueError):
                merge([first_root, holdout_root], self.root / "mixed")
            report = json.loads((holdout_root / "report.json").read_text(encoding="utf8"))
            self.assertEqual(len(report["pairs"]), 48)
            self.assertEqual(report["paired"]["all"]["status"]["usage"]["cached"], 72 * 20)
            self.assertEqual(report["budget"]["attempts"], 192)
            self.assertNotIn("do-not-export", (holdout_root / "manifest.json").read_text(encoding="utf8"))
