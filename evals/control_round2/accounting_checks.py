"""No credentials, real API or internet. Exercises all four identities through
the host ledger/transport boundary with synthetic JSON and terminal SSE.
"""

import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from .accounting_ledger import Ledger, Caps, Pricing, SYSTEMS, Stopped

MODEL = "fake-model"
USAGE = dict(
    prompt_tokens=100, completion_tokens=12, total_tokens=112, prompt_tokens_details=dict(cached_tokens=20)
)


def req(content="private-prompt", stream=False):
    return dict(model=MODEL, messages=[dict(role="user", content=content)], stream=stream, max_tokens=30)


def answer(request, **kw):
    row = dict(
        model=MODEL,
        usage=USAGE,
        choices=[dict(finish_reason="stop", message=dict(content="private-response"))],
    )
    row.update(kw)
    if request["stream"]:
        return (
            "data: "
            + json.dumps(dict(model=MODEL, choices=[dict(finish_reason="stop")]))
            + "\n\ndata: "
            + json.dumps(dict(model=row["model"], choices=[], usage=row["usage"]))
            + "\n\ndata: [DONE]\n\n"
        ).encode()
    return json.dumps(row).encode()


class Checks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "ledger.jsonl"
        self.ledger = Ledger(self.path, MODEL, Caps(6, 3000, Decimal("1"), 300, 40), Pricing(8, 2, 27))
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.ledger.close)

    def rows(self):
        return [json.loads(line) for line in self.path.read_text().splitlines()]

    def test_four_systems_and_ancillary(self):
        for idx, system in enumerate(SYSTEMS):
            self.ledger.handle(system, req(stream=bool(idx % 2)), answer)
        self.ledger.handle("dsh", req("Create a concise title for example"), answer)
        self.ledger.handle("mcode", req("ping"), answer)
        self.assertEqual(self.ledger.requests, 6)
        self.assertEqual(self.ledger.tokens, 672)
        self.assertEqual(self.ledger.amount, Decimal("0.006024"))
        self.assertEqual(
            [row["kind"] for row in self.rows() if row["event"] == "pending"],
            ["task"] * 4 + ["session_title", "provider_ping"],
        )
        self.assertNotIn("private-prompt", self.path.read_text())
        self.assertNotIn("private-response", self.path.read_text())
        with self.assertRaises(Stopped):
            self.ledger.handle("tea", req(), lambda _: self.fail("paid after budget"))

    def test_unknown_stops_and_no_retry(self):
        attempts = []

        def bad(_):
            attempts.append(1)
            raise TimeoutError("secret")

        with self.assertRaises(Stopped):
            self.ledger.handle("tea", req(), bad)
        with self.assertRaises(Stopped):
            self.ledger.handle("tea", req(), bad)
        self.assertEqual(attempts, [1])
        self.assertEqual(self.rows()[-1]["event"], "unknown")
        self.assertNotIn("secret", self.path.read_text())
        with self.assertRaises(FileExistsError):
            Ledger(self.path, MODEL, self.ledger.caps, self.ledger.prices)

    def test_missing_terminal(self):
        with self.assertRaises(Stopped):
            self.ledger.handle(
                "pi", req(stream=True), lambda request: answer(request).replace(b"data: [DONE]\n\n", b"")
            )

    def test_model_drift(self):
        with self.assertRaises(Stopped):
            self.ledger.handle("mcode", req(), lambda request: answer(request, model="other-model"))

    def test_unknown_cached(self):
        with self.assertRaises(Stopped):
            self.ledger.handle(
                "tea",
                req(),
                lambda row: answer(
                    row, usage={key: value for key, value in USAGE.items() if key != "prompt_tokens_details"}
                ),
            )

    def test_stream_requested_usage(self):
        def stream_transport(request):
            self.assertEqual(request["stream_options"], {"include_usage": True})
            return answer(request)

        self.ledger.handle("tea", req(stream=True), stream_transport)

    def test_alternate_completion_bound(self):
        request = req()
        request["max_completion_tokens"] = request.pop("max_tokens")

        def transport(request_data):
            self.assertEqual(request_data["max_completion_tokens"], 30)
            self.assertNotIn("max_tokens", request_data)
            return answer(request_data)

        self.ledger.handle("pi", request, transport)
        request["max_tokens"] = 30
        with self.assertRaises(ValueError):
            self.ledger.handle("pi", request, lambda _: self.fail("ambiguous completion bound"))

    def test_explicit_clamping_logged(self):
        request = req()
        request["max_tokens"] = 500
        with self.assertRaises(ValueError):
            self.ledger.handle("tea", request, lambda _: self.fail("implicit clamp"))
        ledger = Ledger(
            Path(self.tmp.name) / "clamped.jsonl",
            MODEL,
            Caps(6, 3000, Decimal("1"), 300, 40),
            Pricing(8, 2, 27),
            clamp_output=True,
        )
        try:

            def transport(request_data):
                self.assertEqual(request_data["max_tokens"], 40)
                return answer(request_data)

            ledger.handle("dsh", request, transport)
            row = json.loads((Path(self.tmp.name) / "clamped.jsonl").read_text().splitlines()[1])
            self.assertEqual((row["requested_output"], row["effective_output"]), (500, 40))
        finally:
            ledger.close()

    def test_wrong_request_model(self):
        request = req()
        request["model"] = "other"
        with self.assertRaises(Stopped):
            self.ledger.handle("tea", request, lambda _: self.fail("sent mismatch"))

    def test_budget_before_transport(self):
        path = Path(self.tmp.name) / "small.jsonl"
        with self.assertRaises(Stopped):
            small = Ledger(path, MODEL, Caps(1, 329, Decimal("1"), 300, 40), Pricing(8, 2, 27))
            try:
                small.handle("tea", req(), lambda _: self.fail("sent too much"))
            finally:
                small.close()

    def test_provider_exceeds_bound(self):
        over = dict(USAGE, completion_tokens=31, total_tokens=131)
        with self.assertRaises(Stopped):
            self.ledger.handle("tea", req(), lambda request: answer(request, usage=over))
        rows = self.rows()
        self.assertTrue(rows[-2]["exceeded"])
        self.assertEqual(rows[-2]["usage"]["total"], 131)


if __name__ == "__main__":
    unittest.main()
