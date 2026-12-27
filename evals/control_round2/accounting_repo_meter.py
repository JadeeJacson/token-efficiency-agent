"""Trusted synthetic repo provider. Uses only public prompts and actual receipts."""

import json, os, re, struct, secrets, time, socketserver
from threading import Thread
from pathlib import Path
from decimal import Decimal
from accounting_ledger import Ledger, Caps, Pricing, SYSTEMS, Stopped, classify
from accounting_meter_server import exact, MAX_REQ, UDS

MODEL = "tea-offline"
PATHS = ["docs/ports.md", "src/settings.py", "deploy/site.env"]
OUTPUTS = ["src/settings.py", "deploy/site.env"]
USAGE = dict(
    prompt_tokens=100, completion_tokens=12, total_tokens=112, prompt_tokens_details=dict(cached_tokens=0)
)


def response(req, call=None, text="DONE"):
    msg = dict(role="assistant", content=None if call else text)
    if call:
        msg["tool_calls"] = [call]
    reason = "tool_calls" if call else "stop"
    base = dict(id="repo-scripted", model=MODEL, created=0)
    if not req.get("stream"):
        return json.dumps(
            dict(
                base,
                object="chat.completion",
                usage=USAGE,
                choices=[dict(index=0, message=msg, finish_reason=reason)],
            )
        ).encode()
    if call:
        call["index"] = 0
    chunks = [
        dict(
            base,
            object="chat.completion.chunk",
            choices=[dict(index=0, delta=delta, finish_reason=finish_reason)],
        )
        for delta, finish_reason in ((msg, None), ({}, reason))
    ]
    chunks.append(dict(base, object="chat.completion.chunk", choices=[], usage=USAGE))
    return ("".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode()


def strings(value):
    if isinstance(value, str):
        yield value
        try:
            decoded = json.loads(value)
        except Exception:
            return
        if isinstance(decoded, (dict, list)):
            yield from strings(decoded)
    elif isinstance(value, list):
        for field_value in value:
            yield from strings(field_value)
    elif isinstance(value, dict):
        for field_value in value.values():
            yield from strings(field_value)


def evidence(msg):
    return (
        "\n".join(strings(msg.get("content", "")))
        .replace("\\r\\n", "\n")
        .replace("\\n", "\n")
        .replace("\\t", "\t")
    )


def read_source(which, visible):
    if which == 0:
        assert "METRICS_PORT" in visible and "PORT" in visible
        return {}
    if which == 1:
        assert "# public entry" in visible
        match = re.search(r"(?<![A-Z_])PORT\s*=\s*(\d+)", visible)
        metrics = re.search(r"METRICS_PORT\s*=\s*(\d+)", visible)
        assert match and metrics
        return dict(port=int(match.group(1)), metrics=int(metrics.group(1)))
    match = re.search(r"(?<![A-Z_])PORT=(\d+)", visible)
    metrics = re.search(r"METRICS_PORT=(\d+)", visible)
    owner = re.search(r"OWNER=([A-Za-z]+)", visible)
    assert match and metrics and owner
    return dict(port=int(match.group(1)), metrics=int(metrics.group(1)), owner=owner.group(1))


class Oracle:
    def __init__(self, system, prompts):
        self.system = system
        self.prompts = prompts
        self.turn = -1
        self.position = 0
        self.source = []
        self.audit = []

    def __call__(self, req):
        kind = classify(req)
        if kind != "task":
            self.audit.append(dict(kind=kind))
            return response(req, text="repo fixture")
        users = [
            segment
            for message in req["messages"]
            if message["role"] == "user"
            for segment in strings(message["content"])
        ]
        matching = [
            index
            for index, prompt in enumerate(self.prompts)
            if any(prompt in user_text for user_text in users)
        ]
        if not matching:
            raise ValueError("public prompt absent")
        turn = max(matching)
        target = int(re.search(r"(?<!\d)(8181|8282)(?!\d)", self.prompts[turn]).group())
        if self.turn != turn:
            assert turn == self.turn + 1
            self.turn, self.position, self.source = turn, 0, []
        position = self.position
        if position:
            msg = req["messages"][-1]
            assert msg["role"] == "tool"
            visible = evidence(msg)
            if position <= 3:
                src = read_source(position - 1, visible)
                self.source.append(src)
                self.audit.append(dict(kind="receipt", turn=turn + 1, path=PATHS[position - 1], observed=src))
            elif position <= 5:
                self.audit.append(dict(kind="write_receipt", turn=turn + 1, path=OUTPUTS[position - 4]))
        if position == 5:
            self.position += 1
            return response(req)
        if position > 5:
            raise ValueError("unexpected request after terminal")
        specs = {
            tool["function"]["name"]: tool["function"].get("parameters", {})
            for tool in req.get("tools", [])
            if "function" in tool
        }
        op = "read" if position <= 2 else "write"
        name = next(spec for spec in specs if spec.lower() in (op, op + "_file", op + "file"))
        props = specs[name]["properties"]
        key = next(field for field in ("path", "file_path", "filePath", "filename") if field in props)
        path = PATHS[position] if op == "read" else OUTPUTS[position - 3]
        args = {key: path}
        if op == "write":
            assert len(self.source) == 3 and self.source[1]["port"] == self.source[2]["port"]
            assert self.source[1]["port"] != target
            src = self.source[position - 2]
            # Public file format is deterministic and the current values come
            # from real tool receipts: no reference answer/hidden grader.
            if position == 3:
                content = f"# public entry\nPORT = {target}\nMETRICS_PORT = {src['metrics']}\n"
            else:
                content = f"PORT={target}\r\nMETRICS_PORT={src['metrics']}\r\nOWNER={src['owner']}\r\n"
            args["content"] = content
        self.audit.append(dict(kind=op, turn=turn + 1, path=path))
        self.position += 1
        return response(
            req,
            dict(
                id=f"call_repo_{turn}_{position}",
                type="function",
                function=dict(name=name, arguments=json.dumps(args)),
            ),
        )


def main():
    assert os.getuid() == 1000 and set(os.listdir("/sys/class/net")) == {"lo"}
    assert bool(os.statvfs("/opt").f_flag & os.ST_RDONLY)
    prompts = json.loads(os.environ["REPO_PUBLIC_PROMPTS"])
    keys = {system_name: os.environ["RELAY_NONCE_" + system_name.upper()] for system_name in SYSTEMS}
    oracles = {system_name: Oracle(system_name, prompts) for system_name in SYSTEMS}
    ledger = Ledger(
        Path("/tmp/ledger.jsonl"), MODEL, Caps(60, 1000000, Decimal("100"), 128000, 2048), Pricing(8, 2, 27)
    )
    servers = []

    def handler(system):
        class Worker(socketserver.BaseRequestHandler):
            def handle(self):
                status, body = 400, b'{"error":"invalid request"}'
                try:
                    self.request.settimeout(30)
                    frame_size = struct.unpack("!I", exact(self.request, 4))[0]
                    assert 0 < frame_size <= MAX_REQ
                    obj = json.loads(exact(self.request, frame_size))
                    if set(obj) != {"nonce", "request"} or not secrets.compare_digest(
                        obj["nonce"], keys[system]
                    ):
                        status, body = 403, b'{"error":"forbidden"}'
                    else:
                        body = ledger.handle(system, obj["request"], oracles[system])
                        status = 200
                except Stopped:
                    status, body = 409, b'{"error":"run stopped"}'
                except Exception:
                    pass
                try:
                    self.request.sendall(struct.pack("!II", status, len(body)) + body)
                except OSError:
                    pass

        return Worker

    try:
        for system_name in SYSTEMS:
            path = Path("/relay") / system_name / "model.sock"
            srv = UDS(str(path), handler(system_name))
            path.chmod(0o600)
            servers.append(srv)
            Thread(target=srv.serve_forever, daemon=True).start()
        print("READY", flush=True)
        deadline = time.monotonic() + 900
        while not Path("/tmp/finish").exists() and time.monotonic() < deadline:
            time.sleep(0.25)
        for srv in servers:
            srv.shutdown()
        rows = [json.loads(line) for line in Path("/tmp/ledger.jsonl").read_text().splitlines()]
        pending = [row for row in rows if row["event"] == "pending"]
        settled = [row for row in rows if row["event"] == "settled"]
        counts = {
            current_system_name: {
                key: sum(row["system"] == current_system_name and row["kind"] == key for row in pending)
                for key in ("task", "session_title", "provider_ping")
            }
            for current_system_name in SYSTEMS
        }
        report = dict(
            mode="repo-scripted-plumbing",
            real_api_calls=0,
            counts=counts,
            settled=len(settled),
            streaming=sum(row["streaming"] for row in pending),
            synthetic_tokens=ledger.tokens,
            all_settled=len(pending) == len(settled) and not any(row["event"] == "unknown" for row in rows),
            strict_2048=all(row["requested_output"] == row["effective_output"] == 2048 for row in pending),
            oracle={current_system_name: oracle.audit for current_system_name, oracle in oracles.items()},
        )
        print(json.dumps(report), flush=True)
    finally:
        ledger.close()
        for srv in servers:
            srv.server_close()
        for system_name in SYSTEMS:
            file_path = Path("/relay") / system_name / "model.sock"
            if file_path.is_socket():
                file_path.unlink()


if __name__ == "__main__":
    main()
