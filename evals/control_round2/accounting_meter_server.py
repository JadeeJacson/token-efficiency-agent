"""Trusted synthetic-only metering container. Dedicated Unix socket per CLI."""

import io
import json
import os
from pathlib import Path
import secrets
import socketserver
import struct
from threading import Thread
import time
import importlib.util
from decimal import Decimal

from accounting_ledger import Ledger, Caps, Pricing, Stopped, SYSTEMS

MAX_REQ = 2 * 1024 * 1024
MODEL = "tea-offline"
CAPS = Caps(18, 1000000, Decimal("100"), 128000, 2048)


def exact(sock, size):
    buf = bytearray()
    while len(buf) < size:
        part = sock.recv(size - len(buf))
        if not part:
            raise EOFError()
        buf.extend(part)
    return bytes(buf)


def load_probe(system):
    spec = importlib.util.spec_from_file_location("synthetic_" + system, "/opt/probe.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Fake:
    path = "/v1/chat/completions"

    def __init__(self, body):
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.headers = {"Content-Length": str(len(body))}
        self.status = None

    def send_error(self, status):
        raise ValueError("synthetic provider limit")

    def send_response(self, status):
        self.status = status

    def send_header(self, *args):
        pass

    def end_headers(self):
        pass


class UDS(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def main():
    isolation = dict(
        nonroot=os.getuid() == 1000,
        only_loopback=set(os.listdir("/sys/class/net")) == {"lo"},
        root_readonly=bool(os.statvfs("/opt").f_flag & os.ST_RDONLY),
        no_grading_socket=not any(
            Path(file_path).exists()
            for file_path in (
                "/var/run/docker.sock",
                "/opt/tea/.env",
                "/opt/tea/eval-runs",
                "/opt/tea/field-traces",
                "/opt/tea/.git",
                "/opt/tea/docs",
            )
        ),
        no_credential_keys=not any(
            any(
                secret_marker in key.upper()
                for secret_marker in ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
            )
            for key in os.environ
        ),
        isolated_mounts=all(sorted(os.listdir(Path("/relay") / system)) == [] for system in SYSTEMS),
    )
    assert all(isolation.values()), isolation
    keys = {system_name: os.environ["RELAY_NONCE_" + system_name.upper()] for system_name in SYSTEMS}
    assert len(set(keys.values())) == 4 and all(len(key_value) >= 32 for key_value in keys.values())
    mods = {system_name: load_probe(system_name) for system_name in SYSTEMS}
    ledger = Ledger(Path("/tmp/ledger.jsonl"), MODEL, CAPS, Pricing(8, 2, 27), clamp_output=False)
    servers = []
    control_start = []

    def handler(system):
        module = mods[system]

        def transport(req):
            fake = Fake(json.dumps(req).encode())
            module.Stub.do_POST(fake)
            if fake.status != 200:
                raise ValueError("synthetic status")
            return fake.wfile.getvalue()

        class Worker(socketserver.BaseRequestHandler):
            def handle(self):
                self.request.settimeout(30)
                status, body = 400, b'{"error":"invalid request"}'
                try:
                    frame_size = struct.unpack("!I", exact(self.request, 4))[0]
                    if not 0 < frame_size <= MAX_REQ:
                        raise ValueError("size")
                    envelope = json.loads(exact(self.request, frame_size))
                    if set(envelope) != {"nonce", "request"} or not isinstance(envelope["nonce"], str):
                        raise ValueError("envelope")
                    if not secrets.compare_digest(envelope["nonce"], keys[system]):
                        status, body = 403, b'{"error":"forbidden"}'
                    else:
                        if Path("/tmp/after_cli").exists() and not control_start:
                            control_start.append(ledger.requests)
                        body = ledger.handle(system, envelope["request"], transport)
                        status = 200
                except Stopped as exc:
                    print(json.dumps(dict(system=system, diagnostic=type(exc).__name__)), flush=True)
                    status, body = 409, b'{"error":"run stopped"}'
                except Exception as exc:
                    allowed = {
                        "unsupported completion bound",
                        "invalid output cap",
                        "invalid token count",
                        "invalid streaming flag",
                        "invalid messages",
                    }
                    msg = str(exc)
                    print(
                        json.dumps(
                            dict(system=system, diagnostic=msg if msg in allowed else type(exc).__name__)
                        ),
                        flush=True,
                    )
                try:
                    self.request.sendall(struct.pack("!II", status, len(body)) + body)
                except OSError:
                    pass

        return Worker

    try:
        for system_name in SYSTEMS:
            path = Path("/relay") / system_name / "model.sock"
            assert not path.exists()
            srv = UDS(str(path), handler(system_name))
            path.chmod(0o600)
            servers.append(srv)
            Thread(target=srv.serve_forever, daemon=True).start()
        print("READY", flush=True)
        deadline = time.monotonic() + 480
        while not Path("/tmp/finish").exists() and time.monotonic() < deadline:
            time.sleep(0.25)
        for srv in servers:
            srv.shutdown()
        rows = [json.loads(line) for line in Path("/tmp/ledger.jsonl").read_text().splitlines()]
        pending = [row for row in rows if row["event"] == "pending"]
        settled = [row for row in rows if row["event"] == "settled"]
        cutoff = control_start[0] if control_start else len(pending)
        cli_pending = [row for row in pending if row["seq"] <= cutoff]
        counts = {
            current_system_name: {
                key: sum(row["system"] == current_system_name and row["kind"] == key for row in cli_pending)
                for key in ("task", "session_title", "provider_ping")
            }
            for current_system_name in SYSTEMS
        }
        checks = {
            "real_cli_task_counts": all(value["task"] == 4 for value in counts.values()),
            "ancillary_counts_observed": counts["tea"]["session_title"] == counts["tea"]["provider_ping"] == 0
            and counts["pi"]["session_title"] == counts["pi"]["provider_ping"] == 0
            and 0 <= counts["dsh"]["session_title"] <= 1
            and counts["dsh"]["provider_ping"] == 0
            and counts["mcode"]["provider_ping"] == 1
            and counts["mcode"]["session_title"] == 0,
            "control_fills_separate": control_start and len(pending) - cutoff in (0, 1),
            "all_requests_settled": len(pending) == len(settled) == 18
            and not any(row["event"] == "unknown" for row in rows),
            "sse_terminal_metered": any(row["streaming"] for row in pending)
            and all(row["usage"]["total"] == 112 for row in settled),
            "budget_blocked": rows[-1].get("reason") == "budget"
            and sum(len(module.events) for module in mods.values()) == 18,
            "real_session_evidence": all(
                [event["turn"] for event in module.events if event["kind"] == "task"] == [1, 1, 2, 2]
                and [event for event in module.events if event["kind"] == "task"][2]["evidence"]
                for module in mods.values()
            ),
            "all_effective_bounds": all(
                row["effective_output"] == row["requested_output"] == 2048 for row in pending
            ),
            "strict_without_clamp": rows[0]["clamp_output"] is False,
            "sanitized_ledger": not any(
                key in Path("/tmp/ledger.jsonl").read_text()
                for key in ("river-5842", "seed.txt", "result.txt", *keys.values())
            ),
        }
        print(
            json.dumps(
                dict(
                    mode="synthetic-meter",
                    checks=checks,
                    isolation=isolation,
                    counts=counts,
                    settled=len(settled),
                    cli_settled=cutoff,
                    control_settled=len(settled) - cutoff,
                    streaming=sum(row["streaming"] for row in cli_pending),
                    events={
                        current_system_name: mods[current_system_name].events
                        for current_system_name in SYSTEMS
                    },
                    statuses=[(row["event"], row.get("seq"), row.get("reason")) for row in rows],
                    output_caps=[
                        {
                            key: row[key]
                            for key in (
                                "system",
                                "kind",
                                "output_key",
                                "requested_output",
                                "effective_output",
                            )
                        }
                        for row in pending
                    ],
                    synthetic_tokens=ledger.tokens,
                    synthetic_amount=str(ledger.amount),
                    real_api_calls=0,
                )
            ),
            flush=True,
        )
        return int(not all(checks.values()))
    finally:
        ledger.close()
        for srv in servers:
            srv.server_close()
        for system_name in SYSTEMS:
            file_path = Path("/relay") / system_name / "model.sock"
            if file_path.is_socket():
                file_path.unlink()


if __name__ == "__main__":
    raise SystemExit(main())
