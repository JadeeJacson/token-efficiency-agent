import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from agent.config import get_profile, load_config
from agent.loop import Agent
from agent.model import ModelClient
from agent.policy import Policy
from agent.session import Session
from agent.tools import ToolContext, ReadTool
from main import TerminalUI
from pathlib import Path


def frame(delta, finish=None):
    return "data: " + json.dumps(
        {"model": "test-snapshot", "choices": [{"delta": delta, "finish_reason": finish}]}
    )


def stream(*frames):
    return "\n\n".join(
        [
            ": keep-alive",
            *frames,
            'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":5,"total_tokens":15}}',
            "data: [DONE]",
            "",
        ]
    ).encode()


def piece(index, name, args, ident=None):
    return dict(index=index, id=ident, function=dict(name=name, arguments=args))


def test_real_http_stream_loop(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-only")
    monkeypatch.setenv("NO_PROXY", "localhost,127.0.0.1")
    requests = []
    replies = [
        stream(
            frame({"reasoning_content": "测试片段"}),
            frame({"tool_calls": [piece(0, "re", '{"pa', "A"), piece(1, "read", '{"path":', "B")]}),
            frame({"tool_calls": [piece(1, "", '"b.txt"}'), piece(0, "ad", 'th":"a.txt"}')]}),
            frame({}, "tool_calls"),
        ),
        stream(frame({"content": "回"}), frame({"content": "答完毕"}), frame({}, "stop")),
    ]

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers["content-length"]))))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(replies.pop(0))

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    ui = TerminalUI()
    monkeypatch.setenv("QWEN_API_KEY", "dummy-only")
    profile = get_profile(load_config(Path(__file__).parents[1] / "config.example.toml"), "qwen")
    model = ModelClient.from_profile(
        profile,
        base_url=f"http://127.0.0.1:{server.server_port}",
        thinking=True,
        on_delta=ui.delta,
        max_tokens=256,
    )
    session = Session(tmp_path / "logs")
    agent = Agent(model, session, Policy(), ToolContext(tmp_path, lambda _: False), ui)
    agent.register(ReadTool())
    try:
        for name in ("a.txt", "b.txt"):
            (tmp_path / name).write_text("ok")
        assert agent.run("开始") == "回答完毕"
    finally:
        server.shutdown()
        server.server_close()
        model.http.close()
    first, second = requests
    assert first["stream_options"]["include_usage"] and first["enable_thinking"]
    assert first["max_tokens"] == 256
    assert [message["tool_call_id"] for message in second["messages"][-2:]] == ["A", "B"]
    assert all(message["content"].startswith("1\tok") for message in second["messages"][-2:])
    assert "reasoning_content" not in second["messages"][-3]
    raw = session.path.read_text(encoding="utf-8")
    assert "测试片段" not in raw and "test-only" not in raw
    ui.stats()
    shown = capsys.readouterr().out
    assert "测试片段" in shown and shown.count("回答完毕") == 1 and "合计 30" in shown
    assert Session(session.dir, session.path).messages == session.messages


@pytest.mark.parametrize(
    "raw",
    [
        [frame({"tool_calls": [piece(0, "read", "{}", "r")]}, "tool_calls")],
        [frame({"content": "half"}), "data: [DONE]"],
        ['data: {"error":{"code":"bad"}}', "data: [DONE]"],
    ],
)
def test_no_incomplete_stream(raw):
    with pytest.raises(RuntimeError):
        ModelClient._collect(raw, lambda *args: None)


def test_nonstream_toggle_and_hidden_reasoning(capsys):
    ui = TerminalUI(show_reasoning=False)
    model = ModelClient("http://localhost", "fake", "stub", on_delta=ui.delta)
    model.http.close()

    def handler(req):
        payload = json.loads(req.content)
        assert not payload["stream"]
        assert "enable_thinking" not in payload and "stream_options" not in payload
        return httpx.Response(
            200, json={"choices": [{"message": {"content": "ok", "reasoning_content": "hidden"}}]}
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as model.http:
        assert model.chat([], []).text == "ok"
    assert "hidden" not in capsys.readouterr().out


def test_length_cannot_execute_partial_call():
    data = ModelClient._collect(
        stream(frame({"tool_calls": [piece(0, "write", "{}", "w")]}, "length")).decode().splitlines(),
        lambda *args: None,
    )
    reply = ModelClient._parse(None, data)
    assert not reply.wants_tool and reply.finish_reason == "length" and reply.usage["total_tokens"] == 15
