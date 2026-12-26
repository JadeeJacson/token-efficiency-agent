"""Measure requested calls only. Never persist messages or unredacted tool arguments."""

import hashlib, json, os
from collections import Counter


def text_hash(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def parse_message(body, stream):
    calls = {}
    text = []
    stop = None

    def events():
        if not stream:
            yield json.loads(body)
            return
        for frame in body.decode("utf8").replace("\r\n", "\n").split("\n\n"):
            data = "\n".join(line[5:].strip() for line in frame.splitlines() if line.startswith("data:"))
            if data and data != "[DONE]":
                yield json.loads(data)

    for row in events():
        for choice in row.get("choices") or []:
            if choice.get("index", 0) != 0:
                continue
            message = choice.get("message") or choice.get("delta") or {}
            if isinstance(message.get("content"), str):
                text.append(message["content"])
            stop = choice.get("finish_reason") or stop
            for index, tool_call in enumerate(message.get("tool_calls") or []):
                function = tool_call.get("function", {})
                acc = calls.setdefault(tool_call.get("index", index), ["", ""])
                acc[0] += function.get("name") or ""
                acc[1] += function.get("arguments") or ""
    return list(calls.values()), "".join(text).strip(), stop


class Metrics:
    def __init__(self):
        self.tools = Counter()
        self.reads = Counter()
        self.samples = 0
        self.errors = 0
        self.reply = None
        self.outputs = []
        self.timeline = []
        self.previous = None
        self.turn = None
        self.read_args = set()

    def observe(self, req, calls, seq, turn):
        # Compare adjacent task messages in memory. Export counts, not text or hashes.
        encode = lambda item: json.dumps(item, ensure_ascii=False, separators=(",", ":")).encode()
        msgs = req.get("messages", [])
        parts = [encode(message) for message in msgs]
        tools = hashlib.sha256(encode(req.get("tools", []))).digest()
        opts = hashlib.sha256(
            encode({field: value for field, value in req.items() if field not in ("tools", "messages")})
        ).digest()
        first = self.previous is None or self.turn != turn
        if first:
            self.read_args.clear()
        entry = dict(
            seq=seq,
            turn=turn,
            first=first,
            tools=len(calls),
            messages=len(msgs),
            repeated_read_args=0,
            tool_result_bytes=sum(
                len(prefix) for prefix, message in zip(parts, msgs) if message.get("role") == "tool"
            ),
        )
        for name, raw in calls:
            if name.lower().replace("_", "").startswith("read"):
                key = text_hash(name + raw)
                entry["repeated_read_args"] += int(key in self.read_args)
                self.read_args.add(key)
        if self.previous is not None:
            old, old_tools, old_opts = self.previous
            idx = 0
            while idx < min(len(old), len(parts)) and old[idx] == parts[idx]:
                idx += 1
            common = sum(map(len, parts[:idx]))
            if idx < min(len(old), len(parts)):
                common += len(os.path.commonprefix([old[idx], parts[idx]]))
            role = msgs[idx].get("role") if idx < len(msgs) else None
            entry.update(
                first_changed_index=idx,
                role=role if role in ("system", "developer", "user", "tool", "assistant") else "other",
                append_only=idx == len(old),
                common_message_bytes=common,
                schema_changed=tools != old_tools,
                options_changed=opts != old_opts,
            )
        self.turn = turn
        self.previous = parts, tools, opts
        self.timeline.append(entry)

    def record(self, req, body, *, seq=None, turn=None):
        from .accounting_ledger import classify

        if classify(req) != "task":
            return
        self.reply = None
        try:
            calls, answer, stop = parse_message(body, req.get("stream", False))
            self.observe(req, calls, seq, turn)
            self.samples += 1
            for name, raw in calls:
                op = name.lower().replace("_", "")
                op = next(
                    (
                        key
                        for key in [
                            "read",
                            "write",
                            "edit",
                            "search",
                            "grep",
                            "list",
                            "bash",
                            "delete",
                            "runcode",
                        ]
                        if op.startswith(key)
                    ),
                    "other",
                )
                self.tools["run_code" if op == "runcode" else op] += 1
                if op == "read":
                    try:
                        args = json.loads(raw)
                    except ValueError:
                        continue
                    path = next(
                        (
                            args.get(key)
                            for key in ("path", "file_path", "filePath", "filename")
                            if args.get(key)
                        ),
                        None,
                    )
                    if isinstance(path, str):
                        self.reads[text_hash(path)] += 1
            if not calls and stop == "stop":
                self.reply = text_hash(answer)
        except Exception:
            self.errors += 1

    def summary(self):
        opaque = bool(self.tools.get("run_code"))
        return dict(
            timeline=self.timeline,
            requested_tools=dict(self.tools),
            tool_visibility="top_level",
            read_paths=None if opaque else sum(self.reads.values()),
            repeated_path_reads=None if opaque else sum(count - 1 for count in self.reads.values()),
            task_responses=self.samples,
            parse_errors=self.errors,
            last_reply_hash=self.reply,
        )
