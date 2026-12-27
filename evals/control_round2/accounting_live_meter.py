"""Trusted opt-in trial meter. Synthetic mode defaults to no external network.

Live mode is only started by explicit operator run; key arrives on stdin. The
contestant only speaks a private authenticated model socket; it cannot select
the upstream URL or access the journal. The server never retries a request.
"""

import hashlib
import json
import os
from pathlib import Path
import socketserver
import struct
import secrets
from threading import Thread
import time
from decimal import Decimal
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, HTTPRedirectHandler, Request, build_opener

from accounting_ledger import Ledger, Caps, Pricing, Stopped, MAX_RESPONSE
from accounting_recovery import inspect_journal
from accounting_meter_server import UDS, exact, MAX_REQ


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kw):
        return None


def validate_endpoint(value):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or not parsed.path.endswith("/chat/completions")
    ):
        raise ValueError("fixed HTTPS Chat Completions URL required")
    return value


def provider(endpoint, key):
    endpoint = validate_endpoint(endpoint)
    assert isinstance(key, str) and key and "\n" not in key and "\r" not in key
    opener = build_opener(ProxyHandler({}), NoRedirect())

    def send(req):
        # No caller-selected headers, URL, proxy or retries. SSL default trust.
        raw = json.dumps(req, ensure_ascii=False).encode()
        request = Request(
            endpoint,
            data=raw,
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
            method="POST",
        )
        with opener.open(request, timeout=90) as resp:
            if resp.status != 200:
                raise ValueError("provider status")
            body = resp.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                raise ValueError("response limit")
            return body

    return send


def main():
    cfg = json.loads(__import__("sys").stdin.readline(1024 * 1024))
    system = cfg["system"]
    mode = cfg["mode"]
    kind = cfg["kind"]
    assert system in ("tea", "pi", "dsh", "mcode") and kind in ("repo", "article", "slides", "pack")
    assert mode in ("offline-test", "live")
    assert os.getuid() == 1000 and os.statvfs("/opt").f_flag & os.ST_RDONLY
    assert not any(
        Path(file_path).exists()
        for file_path in (
            "/var/run/docker.sock",
            "/opt/tea/.env",
            "/opt/tea/eval-runs",
            "/opt/tea/field-traces",
        )
    )
    assert not any(
        any(
            secret_marker in key.upper()
            for secret_marker in ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
        )
        for key in os.environ
    )
    nonce = cfg["nonce"]
    assert len(nonce) >= 32
    if mode == "offline-test":
        assert (
            set(os.listdir("/sys/class/net")) == {"lo"}
            and cfg.get("endpoint") is None
            and cfg.get("key") is None
        )
        synthetic_kind = cfg.get("synthetic_fixture") if kind == "pack" else kind
        assert synthetic_kind in ("repo", "article", "slides")
        if synthetic_kind == "repo":
            from accounting_repo_meter import Oracle
        elif synthetic_kind == "article":
            from accounting_artifact_meter import ArticleOracle as Oracle
        else:
            from accounting_artifact_meter import SlidesOracle as Oracle
        transport = Oracle(system, cfg["public_prompts"])
    else:
        assert cfg["live_confirmed"] is True and cfg.get("public_prompts") is None
        transport = provider(cfg["endpoint"], cfg["key"])
        # Keep key only captured inside the trusted transport callable.
        cfg["key"] = None
    caps = Caps(cfg["max_requests"], cfg["max_total_tokens"], Decimal(cfg["max_cost"]), 128000, 2048)
    prices = Pricing(*[Decimal(cfg["prices"][key]) for key in ("input", "cached", "output")])
    journal = Path("/journal/ledger.jsonl")
    ledger = Ledger(journal, cfg["model"], caps, prices, clamp_output=False)
    path = Path("/trialrelay/model.sock")
    assert not path.exists()

    class Worker(socketserver.BaseRequestHandler):
        def handle(self):
            status, body = 400, b'{"error":"invalid request"}'
            try:
                self.request.settimeout(120)
                frame_size = struct.unpack("!I", exact(self.request, 4))[0]
                assert 0 < frame_size <= MAX_REQ
                envelope = json.loads(exact(self.request, frame_size))
                if set(envelope) != {"nonce", "request"} or not secrets.compare_digest(
                    envelope["nonce"], nonce
                ):
                    status, body = 403, b'{"error":"forbidden"}'
                else:
                    body = ledger.handle(system, envelope["request"], transport)
                    status = 200
            except Stopped:
                status, body = 409, b'{"error":"run stopped"}'
            except Exception:
                pass
            try:
                self.request.sendall(struct.pack("!II", status, len(body)) + body)
            except OSError:
                pass

    srv = UDS(str(path), Worker)
    path.chmod(0o600)
    try:
        Thread(target=srv.serve_forever, daemon=True).start()
        print("READY", flush=True)
        until = time.monotonic() + cfg["trial_timeout"] + 60
        while not Path("/tmp/finish").exists() and time.monotonic() < until:
            time.sleep(0.25)
        srv.shutdown()
        rows = [json.loads(line) for line in journal.read_text().splitlines()]
        pending = [row for row in rows if row["event"] == "pending"]
        report = dict(
            mode=mode,
            system=system,
            kind=kind,
            audit=inspect_journal(journal),
            strict_2048=all(row["requested_output"] == row["effective_output"] == 2048 for row in pending),
            counts={
                key: sum(row["kind"] == key for row in pending)
                for key in ("task", "session_title", "provider_ping")
            },
            streaming=sum(row["streaming"] for row in pending),
            real_api_calls=0 if mode == "offline-test" else len(pending),
            stop_detected=any(row["event"] in ("stop", "unknown") for row in rows),
        )
        if mode == "offline-test":
            report["synthetic_oracle"] = transport.audit
        print(json.dumps(report), flush=True)
    finally:
        srv.server_close()
        ledger.close()
        if path.is_socket():
            path.unlink()


if __name__ == "__main__":
    main()
