"""Public tests for the pilot. No private data, model or Linux namespaces needed."""

import contextlib
from decimal import Decimal
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from evals.control_round2.pilot import CASES, campaign as pilot, runtime


class CampaignTests(unittest.TestCase):
    def test_untrusted_zip_cannot_supply_code(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "other.zip"
            with ZipFile(path, "w") as archive:
                archive.writestr(runtime.PREFIX + "checksums.json", '{"../../escape": "bad"}')
                archive.writestr(runtime.PREFIX + "evals/control_round2/__init__.py", "raise SystemExit")
            with self.assertRaisesRegex(ValueError, "modified file"):
                runtime.unpack(path, Path(temp) / "work")
            self.assertFalse((Path(temp) / "work").exists())

    def test_live_requires_confirmation_and_valid_budget(self):
        for args in (
            [],
            ["--budget", "12"],
            ["--confirm-live"],
            ["--confirm-live", "--budget", "NaN"],
            ["--confirm-live", "--budget", "3.99"],
            ["--confirm-live", "--budget", "13"],
        ):
            with (
                patch("sys.argv", ["campaign", "live", "--pack", "none.zip", *args]),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                pilot.main()

    def test_truncated_or_changed_header(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "campaign.jsonl"
            for raw in (b'{"a":1}', b'{"a":2}\n'):
                path.write_bytes(raw)
                with self.assertRaises(ValueError):
                    pilot.read_journal(path, {"a": 1})

    def test_group_budget_resume_and_interrupted_trial(self):
        systems = ["tea", "pi", "dsh", "mcode"]
        rows = [
            dict(id=cid, system_order=systems[index:] + systems[:index]) for index, cid in enumerate(CASES)
        ]
        starts = []

        def append(path, row):
            with path.open("a") as stream:
                stream.write(json.dumps(row) + "\n")

        def trial(system, *, case, trial_started, **kw):
            starts.append((case["id"], system))
            trial_started(Path(f"tea-r2-trial-{len(starts):032x}"))

        def settled(rt, started, quota):
            return (dict(started, event="settled", usage=["1", "100", "0.2"]), {"rounds": []}, [])

        rt = SimpleNamespace(
            plan={"cases": rows},
            cases={cid: {"id": cid, "group": ""} for cid in CASES},
            native=SimpleNamespace(trial=trial, grade=None),
            host=SimpleNamespace(
                journal_write=append,
                for_group=lambda config, group: config,
                trial_config=lambda config, system: system,
                limits=lambda config: ((80, 1200000, Decimal(1)), None),
            ),
        )
        with (
            TemporaryDirectory() as temp,
            patch.object(pilot, "BATCH", Path(temp)),
            patch.object(pilot, "account", side_effect=settled),
            patch.object(pilot, "export"),
            patch.object(pilot, "key_input", return_value="stub"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            pilot.campaign(rt, {}, Decimal(4))
            self.assertEqual(len(starts), 4)
            pilot.campaign(rt, {}, Decimal(12), stop_after="S-L02")
            self.assertEqual(len(starts), 8)
            pilot.campaign(rt, {}, Decimal(12))
            pilot.campaign(rt, {}, Decimal(12))
            self.assertEqual(starts, pilot.schedule(rt.plan))
            path = Path(temp) / "campaign.jsonl"
            # No report after the final durable start. Never pay for the same trial twice.
            path.write_bytes(b"".join(path.read_bytes().splitlines(keepends=True)[:-1]))
            with (
                patch.object(pilot, "account", side_effect=ValueError("unresolved")),
                self.assertRaises(ValueError),
            ):
                pilot.campaign(rt, {}, Decimal(12))
            self.assertEqual(len(starts), 12)


class RelayTests(unittest.TestCase):
    def test_missing_unix_server_fails_before_meter_setup(self):
        from evals.control_round2.pilot import native

        with patch.object(native, "_UnixServer", None), self.assertRaisesRegex(RuntimeError, "Unix"):
            native.Meter(None, None, None, None, None, None)

    def test_public_plan_without_sandbox(self):
        output = io.StringIO()
        with (
            patch("sys.argv", ["campaign", "plan"]),
            patch("sys.platform", "win32"),
            patch.object(pilot, "precheck", side_effect=AssertionError),
            contextlib.redirect_stdout(output),
        ):
            pilot.main()
        self.assertIn("12 trials", output.getvalue())

    def test_authenticated_request_and_turn_attribution(self):
        import socket
        import struct
        from unittest.mock import Mock
        from evals.control_round2.pilot.native import Request

        def exact(sock, count):
            data = bytearray()
            while len(data) < count:
                block = sock.recv(count - len(data))
                if not block:
                    raise EOFError
                data.extend(block)
            return bytes(data)

        meter = SimpleNamespace(
            module=SimpleNamespace(exact=exact, MAX_REQ=4096, Stopped=RuntimeError),
            system="tea",
            turn=3,
            nonce="current",
            send=Mock(),
            ledger=SimpleNamespace(handle=Mock(return_value=b"fixture"), requests=7),
            metrics=Mock(),
        )
        request = {"model": "offline"}
        for nonce in ("wrong", "current"):
            sender, receiver = socket.socketpair()
            with sender, receiver:
                sender.settimeout(2)
                raw = json.dumps(dict(nonce=nonce, request=request)).encode()
                sender.sendall(struct.pack("!I", len(raw)) + raw)
                Request(receiver, None, meter)
                if nonce == "wrong":
                    meter.ledger.handle.assert_not_called()
                else:
                    self.assertEqual(exact(sender, 15), struct.pack("!II", 200, 7) + b"fixture")
        meter.ledger.handle.assert_called_once_with("tea", request, meter.send)
        meter.metrics.record.assert_called_once_with(request, b"fixture", seq=7, turn=3)
