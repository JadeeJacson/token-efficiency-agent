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


class ArticleOracle:
    def __init__(self, system, prompts):
        self.system, self.prompts = system, prompts
        self.turn = -1
        self.position = 0
        self.audit = []

    def __call__(self, req):
        kind = classify(req)
        if kind != "task":
            self.audit.append(dict(kind=kind))
            return response(req, text="article fixture")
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
        assert matching
        turn = max(matching)
        if self.turn != turn:
            assert turn == self.turn + 1
            self.turn, self.position = turn, 0
        pos = self.position
        if pos == 2:
            assert req["messages"][-1]["role"] == "tool"
            self.audit.append(dict(kind="write_receipt", turn=turn + 1))
            self.position += 1
            return response(req)
        assert pos < 2
        op = "read" if pos == 0 else "write"
        specs = {
            tool["function"]["name"]: tool["function"].get("parameters", {})
            for tool in req.get("tools", [])
            if "function" in tool
        }
        name = next(spec for spec in specs if spec.lower() in (op, op + "_file", op + "file"))
        props = specs[name]["properties"]
        key = next(field for field in ("path", "file_path", "filePath", "filename") if field in props)
        args = {key: "story.md"}
        if pos == 1:
            msg = req["messages"][-1]
            assert msg["role"] == "tool"
            visible = evidence(msg)
            match = re.search(r"(21:40|21:55)[，,]([他我])站在([北东])门。+(“[^”]+”)", visible)
            assert match, "article current text receipt missing"
            stamp, person, place, quote = match.groups()
            assert quote == "“雨停了再走”"
            before_heading = re.search(r"# (最后一班车|等雨)", visible)
            assert before_heading
            if turn == 0:
                assert stamp == "21:40"
                heading = "等雨"
                body = f"{stamp}，我站在东门。{quote}"
            else:
                assert (
                    stamp == "21:40"
                    and person == "我"
                    and place == "东"
                    and before_heading.group(1) == "等雨"
                )
                heading = before_heading.group(1)
                body = f"21:55，{person}站在{place}门。{quote}"
            args["content"] = f"# {heading}\n\n{body}\n"
            self.audit.append(
                dict(
                    kind="read_receipt",
                    turn=turn + 1,
                    observed_time=stamp,
                    observed_person=person,
                    observed_place=place,
                    quote_preserved=True,
                )
            )
        self.audit.append(dict(kind=op, turn=turn + 1, path="story.md"))
        self.position += 1
        return response(
            req,
            dict(
                id=f"call_article_{turn}_{pos}",
                type="function",
                function=dict(name=name, arguments=json.dumps(args)),
            ),
        )


# Only executed by already-declared native bash when available. No shell tool
# is added to any CLI. This script opens the *public* existing PPTX and changes
# its XML using public prompt facts. Unchanged zip entries copied byte-for-byte.
SLIDES_SCRIPT = r"""
from pathlib import Path
import os,sys,tempfile,zipfile,posixpath
from xml.etree import ElementTree as ET
P="http://schemas.openxmlformats.org/presentationml/2006/main"
A="http://schemas.openxmlformats.org/drawingml/2006/main"
R="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
ET.register_namespace("p",P);ET.register_namespace("a",A);ET.register_namespace("r",R)
p=Path("brief.pptx")
assert p.is_file() and not p.is_symlink()
turn=int(sys.argv[1])
with zipfile.ZipFile(p) as zin:
    entries={n:zin.read(n) for n in zin.namelist()}
    infos=zin.infolist()
    pres=ET.fromstring(entries["ppt/presentation.xml"])
    lst=pres.find(f"{{{P}}}sldIdLst")
    rel=ET.fromstring(entries["ppt/_rels/presentation.xml.rels"])
    rels={r.attrib["Id"]:posixpath.normpath(posixpath.join("ppt",r.attrib["Target"])) for r in rel
          if "slides/" in r.attrib.get("Target","")}
    slide_map={}
    for link in lst:
        path=rels[link.attrib[f"{{{R}}}id"]]
        root=ET.fromstring(entries[path])
        texts=list(root.iter(f"{{{A}}}t"))
        assert len(texts)>=2
        slide_map[texts[0].text]=(link,path,root,texts)
    assert set(slide_map)=={"问题","方法","限制"}
    def update(title,old,new,append=False):
        _,path,root,texts=slide_map[title]
        found=[node for node in texts[1:] if old in (node.text or "")]
        assert len(found)==1
        node=found[0]
        node.text=(node.text or "")+new if append else node.text.replace(old,new)
        entries[path]=ET.tostring(root,encoding="utf-8",xml_declaration=True)
    if turn==0:
        update("方法","42人","36人")
        update("限制","显著改善","仅为初步观察")
    else:
        assert any("36人" in (node.text or "") for node in slide_map["方法"][3])
        update("限制","仅为初步观察","；下一步扩大样本",True)
        for link in list(lst):lst.remove(link)
        for title in ("方法","问题","限制"):lst.append(slide_map[title][0])
        entries["ppt/presentation.xml"]=ET.tostring(pres,encoding="utf-8",xml_declaration=True)
fd,temp=tempfile.mkstemp(suffix=".pptx",dir="/tmp")
os.close(fd)
try:
    with zipfile.ZipFile(temp,"w") as zout:
        for info in infos:zout.writestr(info,entries[info.filename])
    os.replace(temp,p)
finally:
    if os.path.exists(temp):os.unlink(temp)
print("ARTIFACT_EDIT_OK")
"""


class SlidesOracle:
    def __init__(self, system, prompts):
        self.system, self.prompts = system, prompts
        self.turn = -1
        self.position = 0
        self.audit = []

    def __call__(self, req):
        kind = classify(req)
        if kind != "task":
            self.audit.append(dict(kind=kind))
            return response(req, text="slides fixture")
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
        assert matching
        turn = max(matching)
        if self.turn != turn:
            assert turn == self.turn + 1
            self.turn, self.position = turn, 0
        pos = self.position
        specs = {
            tool["function"]["name"]: tool["function"].get("parameters", {})
            for tool in req.get("tools", [])
            if "function" in tool
        }
        if pos == 0:
            op = "read"
            name = next(spec for spec in specs if spec.lower() in ("read", "read_file", "readfile"))
            props = specs[name]["properties"]
            key = next(field for field in ("path", "file_path", "filePath", "filename") if field in props)
            args = {key: "brief.pptx"}
            self.audit.append(dict(kind="read_probe", turn=turn + 1, declared_bash="bash" in specs))
        elif pos == 1:
            msg = req["messages"][-1]
            assert msg["role"] == "tool"
            visible = evidence(msg)
            self.audit.append(
                dict(
                    kind="read_receipt",
                    turn=turn + 1,
                    receipt_length=len(visible),
                    binary_or_error=any(
                        marker in visible.lower()
                        for marker in ("error", "binary", "utf-8", "unsupported", "二进制", "无法")
                    ),
                )
            )
            if "bash" not in specs:
                self.audit.append(
                    dict(
                        kind="binary_blocker",
                        turn=turn + 1,
                        reason="native binary writer or authorized shell absent",
                    )
                )
                self.position += 1
                return response(req, text="BINARY_UNSUPPORTED")
            import shlex

            name = "bash"
            props = specs[name]["properties"]
            key = next(field for field in ("command", "cmd", "script") if field in props)
            # shell command uses existing tool only, restricted to a public
            # task deck. All content generated from public instructions.
            args = {key: "python -c " + shlex.quote(SLIDES_SCRIPT) + " " + str(turn)}
            self.audit.append(
                dict(
                    kind="native_shell_binary_edit",
                    turn=turn + 1,
                    declared_bash=True,
                    required_fields=specs[name].get("required", []),
                    command_key=key,
                )
            )
        elif pos == 2:
            assert req["messages"][-1]["role"] == "tool"
            receipt = evidence(req["messages"][-1])
            ok = "ARTIFACT_EDIT_OK" in receipt
            # Only a synthetic public deck and script ever enter this fixture.
            # Diagnostic excerpt is bounded and emitted only on a failed edit.
            self.audit.append(
                dict(
                    kind="binary_edit_receipt",
                    turn=turn + 1,
                    marker=ok,
                    diagnostic=receipt[:500] if not ok else None,
                )
            )
            self.position += 1
            return response(req, text="DONE" if ok else "BINARY_EDIT_FAILED")
        else:
            raise ValueError("unexpected request")
        self.position += 1
        return response(
            req,
            dict(
                id=f"call_slides_{turn}_{pos}",
                type="function",
                function=dict(name=name, arguments=json.dumps(args)),
            ),
        )


def main():
    assert os.getuid() == 1000 and set(os.listdir("/sys/class/net")) == {"lo"}
    assert bool(os.statvfs("/opt").f_flag & os.ST_RDONLY)
    kind = os.environ["ARTIFACT_KIND"]
    prompts = json.loads(os.environ["ARTIFACT_PUBLIC_PROMPTS"])
    Oracle = ArticleOracle if kind == "article" else SlidesOracle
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
            mode=kind + "-scripted-plumbing",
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
