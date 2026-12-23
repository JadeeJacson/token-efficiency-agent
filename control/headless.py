"""One non-interactive Control request. Only operate on a disposable, trusted text tree."""
import argparse
from dataclasses import asdict
from difflib import unified_diff
import json
import math
from pathlib import Path
from time import perf_counter

from agent.config import get_profile, load_config
from agent.contracts import instruction
from agent.model import ModelClient, Reply, ToolCall
from agent.presets import workspace
from agent.session import Session
from agent.tools import ToolContext
from runtime_bench.ledger import Account, Pause, exclusive, store
from runtime_bench.matrix import digest, dump


def snapshot(root):
    files = {}
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if ".git" in relative.parts:
            continue
        if path.is_symlink() or path.resolve() != path:
            raise ValueError("工作区不能含链接")
        if path.is_file():
            files[relative.as_posix()] = path.read_bytes()
    return files


def patch(old, new):
    lines = []
    for path in sorted(old.keys() | new.keys()):
        if old.get(path) == new.get(path):
            continue
        a, b = old.get(path, b""), new.get(path, b"")
        lines.append(f"diff --git a/{path} b/{path}\n")
        if path not in old:
            lines.append("new file mode 100644\n")
        if path not in new:
            lines.append("deleted file mode 100644\n")
        try:
            diff = unified_diff(a.decode().splitlines(True), b.decode().splitlines(True),
                                "a/" + path if path in old else "/dev/null",
                                "b/" + path if path in new else "/dev/null")
            for line in diff:
                lines.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
        except UnicodeError:
            lines.append("Binary files differ\n")
    return "".join(lines)


class Scope:
    def __init__(self, writable, hidden=()):
        self.writable, self.hidden = writable, hidden

    def check(self, name, args, cwd):
        if name == "fetch" or (name == "check" and not args):
            return "allow"
        if name == "grep" and "path" not in args:
            return "deny" if self.hidden else "allow"
        try:
            raw = args["path"]
            if not isinstance(raw, str) or not raw or Path(raw).is_absolute() or ":" in raw:
                return "deny"
            path = (cwd / raw).resolve()
            key = path.relative_to(cwd).as_posix().casefold()
            if any(part.startswith(".") for part in Path(key).parts) or key == "config.toml":
                return "deny"
            if any(key == h.casefold() or key.startswith(h.casefold() + "/") for h in self.hidden):
                return "deny"
            if name in ("read", "grep"):
                return "allow"
            if name in ("edit", "write") and ("*" in self.writable or path.relative_to(cwd).as_posix() in self.writable):
                return "allow"
        except (KeyError, OSError, RuntimeError, ValueError):
            pass
        return "deny"


class Meter:
    """The existing request journal reserves usage before the only HTTP attempt."""
    def __init__(self, account, log, script=None):
        self.account, self.log, self.script = account, log, script
        self.model = account.api.model if account.api else "offline-witness"
        self.max_tokens = account.spec["max_tokens"]
        self.stream = False
        self.count = 0

    def chat(self, messages, tools):
        self.count += 1
        store(self.log / f"request-{self.count:03}.json", dict(messages=messages, tools=tools))
        if self.script is not None:
            reply = self.script(messages, tools)
            self.account.entries.append(dict(sha=digest(["agent", messages, tools]), reply=asdict(reply)))
            self.account.flush()
            return reply
        record = self.account("agent", messages, tools, None)
        return Reply(**dict(record, tool_calls=[ToolCall(**tc) for tc in record["tool_calls"]]))


def serve(root, folder, task, candidate, meter, scope, expected=(), resume=None, session_cls=Session,
          output_chars=8000, context_chars=120000, extra=None, json_keys=(), prefix="", focused_recall=False,
          memory=False, verification=None):
    start = perf_counter()
    session = session_cls(folder, resume)
    agent = workspace(meter, session, scope, ToolContext(root, lambda _: False, output_chars=output_chars),
                      candidate=candidate, context_chars=context_chars, memory=memory, verification=verification)
    # Both arms get the same file-only interface. Never execute model-supplied commands.
    del agent.tools["bash"]
    agent._system_msg["content"] = agent._system_msg["content"].replace("- bash: 执行 shell 命令\n", "")
    if focused_recall:
        from agent.candidate import FOCUSED_RECALL
        agent._system_msg["content"] += FOCUSED_RECALL
    if extra:
        agent.register(extra)
    if prefix:
        agent._system_msg["content"] = prefix + "\n" + agent._system_msg["content"]
    if json_keys:
        task += "\n" + instruction(json_keys)
        agent.json_keys = tuple(json_keys)
    agent.expected = expected
    before = snapshot(root)
    answer = ""
    try:
        answer = agent.run(task)
    finally:
        diff = patch(before, snapshot(root))
        (folder / "changes.patch").write_bytes(diff.encode())
        result = dict(final=answer, stop=agent.stop_reason, session=session.path.name,
                      patch="changes.patch", usage=[e["reply"]["usage"] for e in meter.account.entries
                                                    if "reply" in e],
                      calls=meter.count, totals=meter.account.totals.copy(), ms=round((perf_counter() - start) * 1000))
        if verification:
            result["unmet"] = getattr(agent, "unmet", [])
            if result["unmet"] and result["stop"] == "final":
                result["stop"] = "incomplete"
        store(folder / "receipt.json", result)
    return result


def arguments(parser):
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--config", default="config.toml", type=Path)
    parser.add_argument("--profile")
    parser.add_argument("--max-requests", type=int)
    parser.add_argument("--max-total-tokens", type=int)
    parser.add_argument("--max-cny", type=float)
    parser.add_argument("--max-tokens", type=int, default=2048)
    parser.add_argument("--window", type=int, default=128000)


def connect(args):
    if not all(v and math.isfinite(v) and v > 0 for v in (
            args.max_requests, args.max_total_tokens, args.max_cny, args.max_tokens, args.window)):
        raise SystemExit("需要明确的正数预算 --max-requests --max-total-tokens --max-cny")
    cfg = load_config(args.config)
    profile = get_profile(cfg, args.profile or cfg.get("default_profile", "deepseek"))
    if not profile.prices or not all(math.isfinite(p) for p in profile.prices.values()):
        raise SystemExit("请先核实并配置 profile.prices")
    client = ModelClient.from_profile(profile, stream=False, max_tokens=args.max_tokens, max_retries=1)
    spec = dict(profile=profile.name, model=client.model, endpoint_sha=digest(profile.base_url),
                effort=profile.reasoning_effort, thinking=profile.enable_thinking,
                max_tokens=args.max_tokens, window=args.window, prices=profile.prices)
    return client, spec


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    arguments(parser)
    parser.add_argument("--task", required=True)
    parser.add_argument("--cwd", type=Path, required=True)
    parser.add_argument("--candidate", action="store_true")
    parser.add_argument("--verification", choices=("off", "remind", "direct"),
                        help="启用交付核验并选择补读时机，off 只核验")
    parser.add_argument("--require-read", action="append", default=[], help="明确要求核查的当前文件，可重复")
    parser.add_argument("--require-json", action="append", nargs=3, default=[], metavar=("FILE", "KEY", "JSON"),
                        help="检查文件顶层字段的目标值，写权限仍由 --allow-write 指定")
    parser.add_argument("--focused-recall", action="store_true", help="在候选预设上启用按需回查提示")
    parser.add_argument("--allow-write", action="append", default=[])
    parser.add_argument("--expect", action="append", default=[])
    parser.add_argument("--json-keys", nargs="+", default=[], help="要求返回指定顶层字符串字段")
    parser.add_argument("--resume", type=Path)
    args = parser.parse_args()
    if args.focused_recall and not args.candidate:
        parser.error("--focused-recall 需要 --candidate")
    verification = None
    if args.verification:
        from agent.verification import Verification
        from agent.contracts import parse
        if not args.candidate:
            parser.error("--verification 需要 --candidate")
        try:
            goals = tuple((p, k, parse(v)) for p, k, v in args.require_json)
            verification = Verification(args.verification, tuple(args.require_read), goals)
        except ValueError as exc:
            parser.error(str(exc))
    elif args.require_read or args.require_json:
        parser.error("指定核验目标需要 --verification")
    root, out = args.cwd.resolve(strict=True), args.out.resolve()
    if not root.is_dir() or out.is_relative_to(root) or args.config.resolve().is_relative_to(root):
        parser.error("工作区必须为目录，输出与配置需置于工作区外")
    out.mkdir(parents=True, exist_ok=False)
    with exclusive(out):
        client, spec = connect(args)
        try:
            store(out / "settings.json", dict(spec, candidate=args.candidate, focused_recall=args.focused_recall,
                  writable=args.allow_write, expected=args.expect, json_keys=args.json_keys,
                  verification=asdict(verification) if verification else None))
            account = Account(out, args, spec, client)
            account.begin(dict(key="single"))
            resume = None
            if args.resume:
                resume = out / "resumed.jsonl"
                resume.write_bytes(args.resume.read_bytes())
            result = serve(root, out, args.task, args.candidate, Meter(account, out),
                           Scope(args.allow_write), args.expect, resume, json_keys=args.json_keys,
                           focused_recall=args.focused_recall, verification=verification)
            print(dump(dict(result, totals=account.totals)))
            if result["stop"] != "final":
                raise SystemExit(1)
        except Pause as exc:
            raise SystemExit(f"预算暂停 {exc}") from exc
        finally:
            client.http.close()


if __name__ == "__main__":
    main()
