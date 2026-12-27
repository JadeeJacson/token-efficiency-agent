"""Loopback-only fake provider HTTP acceptance harness; deliberately no live mode."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
from threading import Thread
from pathlib import Path
from tempfile import TemporaryDirectory
from decimal import Decimal

from .accounting_ledger import Ledger, Caps, Pricing, Stopped, SYSTEMS

MODEL = "offline-test"
urlopen = build_opener(ProxyHandler({})).open
USAGE = dict(
    prompt_tokens=100, completion_tokens=12, total_tokens=112, prompt_tokens_details=dict(cached_tokens=20)
)


def synthetic_transport(req):
    """Fixed response, no external network, no credentials."""
    row = dict(
        model=MODEL,
        choices=[dict(finish_reason="stop", message=dict(role="assistant", content="READY"))],
        usage=USAGE,
    )
    if not req.get("stream"):
        return json.dumps(row).encode()
    return (
        "data: "
        + json.dumps(dict(model=MODEL, choices=[dict(finish_reason="stop")]))
        + "\n\ndata: "
        + json.dumps(dict(model=MODEL, choices=[], usage=USAGE))
        + "\n\ndata: [DONE]\n\n"
    ).encode()


def create_server(ledger, system):
    """Dedicated port, host-defined identity; never sends identity to a live service."""
    if system not in SYSTEMS:
        raise ValueError("invalid system")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, body, mime="application/json"):
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path != "/v1/chat/completions":
                self.reply(404, b'{"error":"invalid endpoint"}')
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 2 * 1024 * 1024 or self.headers.get("Transfer-Encoding"):
                    raise ValueError("invalid size")
                req = json.loads(self.rfile.read(size))
                body = ledger.handle(system, req, synthetic_transport)
            except Stopped:
                self.reply(409, b'{"error":"run stopped"}')
                return
            except (ValueError, TypeError, KeyError):
                self.reply(400, b'{"error":"invalid request"}')
                return
            self.reply(200, body, "text/event-stream" if req.get("stream") else "application/json")

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def main():
    with TemporaryDirectory(prefix="tea-r2-accounting-") as tmp:
        path = Path(tmp) / "ledger.jsonl"
        ledger = Ledger(path, MODEL, Caps(6, 3000, Decimal("1"), 300, 40), Pricing(8, 2, 27))
        try:
            for system in SYSTEMS:
                with create_server(ledger, system) as server:
                    worker = Thread(target=server.serve_forever, daemon=True)
                    worker.start()
                    try:
                        messages = ["task"]
                        if system == "dsh":
                            messages.append("Create a concise title")
                        if system == "mcode":
                            messages.append("ping")
                        for prompt in messages:
                            request = dict(
                                model=MODEL,
                                messages=[dict(role="user", content=prompt)],
                                stream=system in {"dsh", "mcode"},
                                max_tokens=30,
                            )
                            body = json.dumps(request).encode()
                            url = "http://127.0.0.1:%d/v1/chat/completions" % server.server_port
                            with urlopen(
                                Request(
                                    url,
                                    data=body,
                                    headers={"Content-Type": "application/json", "X-System": "forged"},
                                ),
                                timeout=5,
                            ) as resp:
                                assert resp.status == 200 and resp.read()
                    finally:
                        server.shutdown()
                        worker.join(timeout=5)
            records = [json.loads(line) for line in path.read_text().splitlines()]
            pending = [record for record in records if record["event"] == "pending"]
            assert [(request_record["system"], request_record["kind"]) for request_record in pending] == [
                ("tea", "task"),
                ("pi", "task"),
                ("dsh", "task"),
                ("dsh", "session_title"),
                ("mcode", "task"),
                ("mcode", "provider_ping"),
            ]
            assert ledger.requests == 6 and ledger.tokens == 672
            assert ledger.amount == Decimal("0.006024")
            with create_server(ledger, "tea") as server:
                worker = Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    request = dict(model=MODEL, messages=[dict(role="user", content="extra")])
                    try:
                        urlopen(
                            Request(
                                "http://127.0.0.1:%d/v1/chat/completions" % server.server_port,
                                data=json.dumps(request).encode(),
                            ),
                            timeout=5,
                        )
                    except HTTPError as error:
                        assert error.code == 409 and error.read() == b'{"error":"run stopped"}'
                    else:
                        raise AssertionError("budget failed")
                finally:
                    server.shutdown()
                    worker.join(timeout=5)
            print(
                json.dumps(
                    dict(
                        mode="synthetic-loopback",
                        identities=4,
                        settled=6,
                        total_tokens=ledger.tokens,
                        synthetic_amount=str(ledger.amount),
                        real_api_calls=0,
                        forged_identity_ignored=True,
                        excess_request_blocked=True,
                    )
                )
            )
        finally:
            ledger.close()


if __name__ == "__main__":
    main()
