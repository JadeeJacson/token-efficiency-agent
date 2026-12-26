import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.model import ModelClient  # noqa: E402


class _Handler(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("content-length", 0))
        type(self).seen.append(json.loads(self.rfile.read(length)))
        payload = json.dumps(
            {
                "choices": [
                    {
                        "message": {"role": "assistant", "content": "完成", "tool_calls": []},
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            }
        ).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def _chat(reasoning_effort):
    _Handler.seen = []
    server = HTTPServer(("127.0.0.1", 0), _Handler)
    client = ModelClient(
        base_url=f"http://127.0.0.1:{server.server_address[1]}/v1",
        model="fake",
        api_key="fake",
        reasoning_effort=reasoning_effort,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client.chat([{"role": "user", "content": "hi"}], [])
    finally:
        server.shutdown()
        client.http.close()
    return _Handler.seen[0]


def test_reasoning_effort_is_sent_when_configured():
    assert _chat("high")["reasoning_effort"] == "high"


def test_reasoning_effort_is_absent_when_empty():
    assert "reasoning_effort" not in _chat("")
