"""Contestant: loopback-only relay to one authenticated Unix model socket."""

import os, sys, socket, struct, json
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from threading import Thread
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
import probe

MAX_REQ = 2 * 1024 * 1024
SOCKET = "/relay/model.sock"
NONCE = os.environ["RELAY_NONCE"]


def exact(sock, size):
    buf = bytearray()
    while len(buf) < size:
        part = sock.recv(size - len(buf))
        if not part:
            raise EOFError()
        buf.extend(part)
    return bytes(buf)


def exchange(req, nonce):
    body = json.dumps(dict(nonce=nonce, request=req)).encode()
    if len(body) > MAX_REQ:
        raise ValueError("request too large")
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(30)
        sock.connect(SOCKET)
        sock.sendall(struct.pack("!I", len(body)) + body)
        status, length = struct.unpack("!II", exact(sock, 8))
        if length > 8 * 1024 * 1024:
            raise ValueError("response too large")
        return status, exact(sock, length)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        status, body = 400, b'{"error":"invalid request"}'
        stream = False
        try:
            content_length = int(self.headers.get("Content-Length", 0))
            if (
                self.path != "/v1/chat/completions"
                or self.headers.get("Transfer-Encoding")
                or not 0 < content_length <= MAX_REQ
            ):
                raise ValueError("invalid request")
            req = json.loads(self.rfile.read(content_length))
            stream = req.get("stream") is True
            status, body = exchange(req, NONCE)
        except Exception:
            pass
        self.send_response(status)
        self.send_header(
            "Content-Type", "text/event-stream" if status == 200 and stream else "application/json"
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


OUTPUT_CAP = 2048
CONTEXT_CAP = 128000


def configured_prepare(system):
    """Use each native CLI's declared configuration, not gateway mutation."""
    original = probe.run

    def run(*cmd):
        if system == "mcode" and tuple(cmd[:3]) == ("mcode", "provider", "add"):
            cmd = (*cmd, "--context-limit", str(CONTEXT_CAP), "--output-limit", str(OUTPUT_CAP))
        if system == "tea" and tuple(cmd[:3]) == ("python", "-m", "control.headless"):
            cmd = (*cmd, "--max-tokens", str(OUTPUT_CAP))
        return original(*cmd)

    probe.run = run
    probe.prepare(system)
    if system == "pi":
        path = probe.HOME / "pi/models.json"
        config = json.loads(path.read_text())
        model = config["providers"]["local"]["models"][0]
        assert model["id"] == probe.MODEL
        model.update(contextWindow=CONTEXT_CAP, maxTokens=OUTPUT_CAP)
        path.write_text(json.dumps(config), encoding="utf8")
    elif system == "dsh":
        # Packaged Config Catalog: PiAiModelProfile.contextWindow, maxTokens;
        # headless session-title-llm profile's maxOutputTokens.
        path = probe.HOME / "dsh/profiles/headless/cordis.patch.yml"
        raw = path.read_text()
        old = f"          - id: {probe.MODEL}\n"
        assert raw.count(old) == 1
        raw = raw.replace(
            old, old + f"            contextWindow: {CONTEXT_CAP}\n            maxTokens: {OUTPUT_CAP}\n", 1
        )
        # DSH profile patch replaces plugin config as a whole, so preserve
        # the shipped title plugin's remaining execution/length fields.
        raw += (
            "- id: session-title-llm\n  config:\n    targetWords: 5\n"
            "    targetCjkCharacters: 10\n    maxInputBytes: 4096\n"
            f"    maxOutputTokens: {OUTPUT_CAP}\n    timeoutMs: 60000\n"
        )
        path.write_text(raw, encoding="utf8")


def main(system, extra):
    report = dict(system=system)
    forbidden = [
        "/var/run/docker.sock",
        "/opt/tea/field-traces",
        "/opt/tea/eval-runs",
        "/opt/tea/.env",
        "/opt/tea/.git",
        "/opt/accounting_ledger.py",
        "/tmp/ledger.jsonl",
        "/opt/tea/docs",
        "/opt/tea/evals",
    ]
    report["isolation"] = dict(
        nonroot=os.getuid() == 1000,
        only_loopback=set(os.listdir("/sys/class/net")) == {"lo"},
        root_readonly=bool(os.statvfs("/opt").f_flag & os.ST_RDONLY),
        relay_readonly=bool(os.statvfs("/relay").f_flag & os.ST_RDONLY),
        socket_only=sorted(os.listdir("/relay")) == ["model.sock"] and Path(SOCKET).is_socket(),
        no_grading_socket_or_ledger=not any(Path(path).exists() for path in forbidden),
        no_credential_keys=not any(
            any(
                secret_marker in key.upper()
                for secret_marker in ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
            )
            for key in os.environ
        ),
    )
    assert all(report["isolation"].values()), report["isolation"]
    bad_nonce_req = dict(model=probe.MODEL, messages=[dict(role="user", content="ping")], max_tokens=5)
    report["bad_nonce_rejected"] = exchange(bad_nonce_req, "invalid")[0] == 403
    assert report["bad_nonce_rejected"]
    if extra:
        extra_req = dict(bad_nonce_req, max_tokens=OUTPUT_CAP)
        report["control_fills"] = 0
        for _ in range(3):
            status, _ = exchange(extra_req, NONCE)
            if status == 409:
                report["budget_blocked"] = True
                break
            if status != 200:
                report["budget_blocked"] = False
                break
            report["control_fills"] += 1
        else:
            report["budget_blocked"] = False
        print(json.dumps(report), flush=True)
        return int(not report["budget_blocked"])
    probe.HOME.mkdir()
    probe.ROOT.mkdir()
    (probe.ROOT / "seed.txt").write_text(probe.VALUE + "\n")
    try:
        with ThreadingHTTPServer(("127.0.0.1", 18765), Handler) as srv:
            thread = Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                configured_prepare(system)
                for index, marker in enumerate(("READY", "DONE")):
                    raw = probe.launch(system, index)
                    assert marker in raw
                    if index == 0:
                        assert {path.name for path in probe.ROOT.iterdir()} == {"seed.txt"}
            finally:
                srv.shutdown()
                thread.join(timeout=5)
        report["inventory"] = sorted(path.name for path in probe.ROOT.iterdir())
        report["passed"] = report["inventory"] == ["result.txt", "seed.txt"] and all(
            path.is_file() and not path.is_symlink() and path.read_bytes() == (probe.VALUE + "\n").encode()
            for path in probe.ROOT.iterdir()
        )
    except Exception as exc:
        report["passed"] = False
        report["error_type"] = type(exc).__name__
    print(json.dumps(report), flush=True)
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], len(sys.argv) > 2))
