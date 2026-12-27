"""Two-turn CLI plumbing test. Runs only inside a disposable networkless container."""

import hashlib
import json
import os
import subprocess
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

HOME = Path("/tmp/home")
ROOT = Path("/tmp/task")
MODEL = "tea-offline"
URL = "http://127.0.0.1:18765/v1"
PROMPTS = [
    "Read seed.txt and acknowledge with READY. Do not write anything.",
    "Create result.txt with exactly the value you read earlier and one newline. Reply DONE.",
]
VALUE = "river-5842"
events = []


class Stub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions" or len(events) >= 8:
            self.send_error(400)
            return
        req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        messages = req["messages"]
        specs = {
            selected_tool["function"]["name"]: selected_tool["function"].get("parameters", {})
            for selected_tool in req.get("tools", [])
            if "function" in selected_tool
        }
        user = json.dumps(
            [history_message["content"] for history_message in messages if history_message["role"] == "user"]
        )
        second = PROMPTS[1] in user
        received = VALUE in json.dumps(
            [history_message for history_message in messages if history_message["role"] == "tool"]
        )
        name = "write" if second else "read"
        did = messages[-1]["role"] == "tool"
        call = None
        if not did and any(prompt in user for prompt in PROMPTS):
            tool = next(
                (spec for spec in specs if spec.lower() in (name, name + "_file", name + "file")), None
            )
            if tool:
                props = specs[tool]["properties"]
                key = next(
                    (field for field in ("path", "file_path", "filePath", "filename") if field in props),
                    "path",
                )
                args = {key: "result.txt" if second else "seed.txt"}
                if second:
                    args["content"] = (VALUE if received else "MISSING") + "\n"
                call = dict(
                    id="call_" + name, type="function", function=dict(name=tool, arguments=json.dumps(args))
                )
        kind = "task"
        if not specs and len(messages) == 1 and messages[0].get("content") == "ping":
            kind = "provider_ping"
        elif not specs and "Create a concise title" in str(messages[0].get("content")):
            kind = "session_title"
        events.append(
            dict(
                model=req.get("model"),
                kind=kind,
                turn=2 if second else 1,
                evidence=received,
                tool=call["function"]["name"] if call else None,
                streaming=bool(req.get("stream")),
                names=list(specs) if not did and specs else [],
            )
        )
        usage = dict(
            prompt_tokens=100,
            completion_tokens=12,
            total_tokens=112,
            prompt_tokens_details=dict(cached_tokens=0),
        )
        base = dict(id="chatcmpl-probe" + str(len(events)), model=MODEL, created=int(time.time()))
        message = dict(role="assistant", content=None if call else ("DONE" if second else "READY"))
        if call:
            message["tool_calls"] = [call]
        reason = "tool_calls" if call else "stop"
        if req.get("stream"):
            if call:
                call["index"] = 0
            chunks = [
                dict(
                    base,
                    object="chat.completion.chunk",
                    choices=[dict(index=0, delta=delta, finish_reason=finish)],
                )
                for delta, finish in [(message, None), ({}, reason)]
            ]
            chunks.append(dict(base, object="chat.completion.chunk", choices=[], usage=usage))
            body = "".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n"
            mime = "text/event-stream"
        else:
            body = json.dumps(
                dict(
                    base,
                    object="chat.completion",
                    usage=usage,
                    choices=[dict(index=0, message=message, finish_reason=reason)],
                )
            )
            mime = "application/json"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())


def run(*cmd):
    result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=45)
    if result.returncode:
        raise RuntimeError((result.stderr + result.stdout)[-1100:])
    return result.stdout


def prepare(system):
    os.environ.update(
        TEA_MOCK_KEY="offline-only",
        PI_CODING_AGENT_DIR=str(HOME / "pi"),
        DSH_HOME=str(HOME / "dsh"),
        MINIMAX_DATA_DIR=str(HOME / "mm"),
        NO_COLOR="1",
        CI="true",
        PI_SKIP_VERSION_CHECK="1",
    )
    if system == "tea":
        (HOME / "offline.toml").write_text(f"""[profiles.stub]
base_url = "{URL}"
model = "{MODEL}"
api_key_env = "TEA_MOCK_KEY"
prices = {{ input = 1, cached = 1, output = 1 }}
""")
    elif system == "pi":
        (HOME / "pi").mkdir()
        (HOME / "pi/models.json").write_text(
            json.dumps(
                dict(
                    providers=dict(
                        local=dict(
                            api="openai-completions",
                            baseUrl=URL,
                            apiKey="TEA_MOCK_KEY",
                            models=[
                                dict(
                                    id=MODEL,
                                    name=MODEL,
                                    reasoning=False,
                                    input=["text"],
                                    contextWindow=128000,
                                    maxTokens=4096,
                                )
                            ],
                        )
                    )
                )
            )
        )
    elif system == "mcode":
        run(
            "mcode",
            "provider",
            "add",
            "--name",
            "local",
            "--base-url",
            URL,
            "--api-format",
            "openai-completions",
            "--model",
            MODEL,
            "--api-key-env",
            "TEA_MOCK_KEY",
            "--use",
        )
    elif system == "dsh":
        run("dsh", "--profile", "headless", "--help")
        (HOME / "dsh/profiles/headless/cordis.patch.yml").write_text(f"""- id: llm-pi-ai
  config:
    providers:
      local:
        apiKeyEnv: TEA_MOCK_KEY
        api: openai-completions
        baseURL: {URL}
        models:
          - id: {MODEL}
- id: agent-default-model
  config:
    provider: local
    model: {MODEL}
""")


def launch(system, turn_index):
    prompt = PROMPTS[turn_index]
    if system == "tea":
        resume = []
        if turn_index:
            receipt = json.loads((HOME / "turn0/receipt.json").read_text())
            resume = ["--resume", str(HOME / "turn0" / receipt["session"])]
        return run(
            "python",
            "-m",
            "control.headless",
            "--config",
            str(HOME / "offline.toml"),
            "--profile",
            "stub",
            "--candidate",
            "--verification",
            "direct",
            "--cwd",
            str(ROOT),
            "--out",
            str(HOME / f"turn{turn_index}"),
            "--task",
            prompt,
            "--allow-write",
            "result.txt",
            "--max-requests",
            "4",
            "--max-total-tokens",
            "500000",
            "--max-cny",
            "1",
            *resume,
        )
    if system == "pi":
        return run(
            "pi",
            "-p",
            "--mode",
            "json",
            "--provider",
            "local",
            "--model",
            MODEL,
            "--session",
            str(HOME / "pi-session.jsonl"),
            "--tools",
            "read,write",
            prompt,
        )
    if system == "mcode":
        return run(
            "mcode",
            "exec",
            "--no-ptc",
            "--output-format",
            "stream-json",
            *(["--continue"] if turn_index else []),
            prompt,
        )
    if system == "dsh":
        saved = HOME / "session.id"
        raw = run(
            "dsh",
            "--profile",
            "headless",
            "--json",
            *(["--session-id", saved.read_text()] if turn_index else []),
            prompt,
        )
        if not turn_index:
            session = next(
                (
                    json.loads(line)
                    for line in raw.splitlines()
                    if line.startswith("{") and "sessionId" in line
                ),
                {},
            )
            if not session.get("sessionId"):
                raise ValueError(raw[:400])
            saved.write_text(session["sessionId"])
        return raw
    raise ValueError(system)


def main(system):
    if os.getuid() == 0 or set(os.listdir("/sys/class/net")) != {"lo"}:
        raise SystemExit("Use an unprivileged container with --network none")
    HOME.mkdir()
    ROOT.mkdir()
    (ROOT / "seed.txt").write_text(VALUE + "\n")
    start = time.monotonic()
    report = dict(
        system=system,
        mode="synthetic",
        passed=False,
        calls=events,
        source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        prompt_sha=hashlib.sha256(json.dumps(PROMPTS).encode()).hexdigest(),
        input_sha=hashlib.sha256((ROOT / "seed.txt").read_bytes()).hexdigest(),
        model=MODEL,
        charge=0,
        runner_exit_codes=[],
    )
    if system != "tea":
        package = {
            "pi": "@earendil-works/pi-coding-agent",
            "mcode": "@minimax-ai/code",
            "dsh": "@deepseek-ai/dsh",
        }[system]
        report["version"] = json.loads(
            (Path("/opt/cli/node_modules") / package / "package.json").read_text()
        )["version"]
    else:
        report["version"] = "RC1"
    try:
        with ThreadingHTTPServer(("127.0.0.1", 18765), Stub) as server:
            Thread(target=server.serve_forever, daemon=True).start()
            prepare(system)
            for index, marker in enumerate(("READY", "DONE")):
                reply = launch(system, index)
                report["runner_exit_codes"].append(0)
                if marker not in reply:
                    raise ValueError("missing terminal marker: " + reply[-600:])
                if not index and set(ROOT.iterdir()) != {ROOT / "seed.txt"}:
                    raise ValueError("unexpected first-turn change")
            server.shutdown()
        report["inventory"] = sorted(path.name for path in ROOT.iterdir())
        report["output_sha"] = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in ROOT.iterdir()
            if path.is_file() and not path.is_symlink()
        }
        task = [event for event in events if event["kind"] == "task"]
        report["task_requests"] = len(task)
        report["auxiliary_requests"] = len(events) - len(task)
        report["passed"] = (
            report["inventory"] == ["result.txt", "seed.txt"]
            and all(
                not path.is_symlink() and path.read_bytes() == (VALUE + "\n").encode()
                for path in ROOT.iterdir()
            )
            and [event["turn"] for event in task] == [1, 1, 2, 2]
            and task[2]["evidence"]
            and task[1]["evidence"]
            and task[0]["tool"]
            and task[2]["tool"]
            and all(event["model"] == MODEL for event in events)
        )
    except Exception as exc:
        report["error"] = str(exc)[-1100:]
    report.update(ms=round(1000 * (time.monotonic() - start)), synthetic_tokens=112 * len(events))
    print(json.dumps(report))
    return int(not report["passed"])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
