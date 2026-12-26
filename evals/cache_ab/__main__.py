"""One matched O/A/AB comparison. Plan by default. No image or auto-retry."""

import argparse
import csv
from decimal import Decimal
import getpass
from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import warnings

from agent.model import ModelClient
from agent.presets import workspace
from agent.session import Session
from agent.tools import BashTool, ToolContext
from control.headless import Scope
from .accounting_ledger import Caps, Ledger, Pricing
from .accounting_live_meter import provider
from .accounting_pack_adapter import PackPlan, apply, changed, read_workspace
from .accounting_recovery import inspect_journal
from .metrics_v2 import Metrics
from .qwen_policy import MODEL

HERE = Path(__file__).resolve().parent
OUT = HERE.parents[1] / "eval-runs/local/cache-ab-02"
ARMS = ("O", "A", "AB")
ENDPOINT = "https://maas.qianwenaiapi.com/compatible-mode/v1/chat/completions"
CAPS = Caps(80, 3600000, Decimal("1"), 983616, 12288)
PRICES = Pricing("0.8", "0.1", "2.7")
BALANCE = Decimal("7.6684213")
# Host-side acceptance digests, sorted compact JSON including the allowed filename.
TARGETS = """
229c9a7d64e89139458c7dd58f7ef41091977a28f81f2b9b2555edd7fd439da4
8554aad711b13653a82eee82be3f165c30c966d04cacee9a82d7a3f351123f68
18b52a81e4b0908c557fe5092cfafdb0832b59ab65179344a0568d492d6c0afa
845511cb7ab4ebd3fb3484391fa810676bbac748f8c26751bbe2a20542a65910
0bd4065d07fad237865d9d876cdb0a3899ed79249d47aed2d68fc746a1fbd780
9380747808aab8e5db62482c95010cf0b23a51271a0dba10aad6cd2fdee873f2
c9f2c1b57ff69577b0eb96c71514d23acb6ab9c8af0a81b378b9125ef35affec
""".split()


def load():
    raw = (HERE / "public.json").read_bytes().replace(b"\r\n", b"\n")
    if sha256(raw).hexdigest() != "62cf46d9b64994a604ca33cdf4dbbd3e71ffc2465696ea5136cb2aebfb80888f":
        raise ValueError("Unexpected input snapshot")
    return PackPlan(json.loads(raw))


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("duplicate JSON key")
    return dict(pairs)


def grade(turn_index, paths, before, after):
    if not changed(before, after) <= set(paths):
        return "out_of_scope"
    try:
        obj = {path: json.loads(after[path].decode("utf8"), object_pairs_hook=unique) for path in paths}
        data = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    except KeyError:
        return "missing_file"
    except (ValueError, RecursionError):
        return "invalid_json"
    return "pass" if sha256(data).hexdigest() == TARGETS[turn_index] else "wrong_json"


class Access(Scope):
    def check(self, name, args, cwd):
        return "allow" if name == "bash" else super().check(name, args, cwd)


class Shell(BashTool):
    """Keep BashTool receipts. Never give generated commands host files or network."""

    def run(self, args, ctx):
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            return "Error: empty command"
        cmd = [
            shutil.which("bwrap"),
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--setenv",
            "PATH",
            "/usr/bin:/bin",
            "--setenv",
            "HOME",
            "/tmp",
            "--setenv",
            "LANG",
            "C.UTF-8",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
        ]
        for folder in ("/usr", "/bin", "/lib", "/lib64"):
            if Path(folder).exists():
                cmd += ["--ro-bind", folder, folder]
        cmd += ["--bind", str(ctx.cwd), "/task", "--chdir", "/task", "--", "/bin/sh", "-c", command]
        result = super().run({"command": "exec " + shlex.join(cmd) + " </dev/null"}, ctx)
        try:
            read_workspace(ctx.cwd)
        except (OSError, ValueError):
            raise SystemExit("Unsafe workspace after Bash") from None
        return result


class Meter:
    model = MODEL
    max_tokens = CAPS.max_output
    stream = False

    def __init__(self, ledger, send):
        self.ledger, self.send = ledger, send
        self.metrics = Metrics()
        self.start = time.monotonic()

    def chat(self, messages, tools):
        if time.monotonic() - self.start >= 1200:
            raise TimeoutError("trial deadline")
        req = dict(model=MODEL, messages=messages, max_tokens=self.max_tokens, stream=False)
        if tools:
            req["tools"] = tools
        body = self.ledger.handle("tea", req, self.send)
        self.metrics.record(req, body, seq=self.ledger.requests, turn=self.turn)
        return ModelClient._parse(self, json.loads(body))


def save(path, obj):
    with path.open("x", encoding="utf8") as stream:
        json.dump(obj, stream, indent=2, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())


def make_agent(arm, model, folder, session, allowed):
    agent = workspace(
        model,
        session,
        Access(allowed),
        ToolContext(folder, lambda _: False, output_chars=8000),
        candidate=True,
        stable_requests=arm != "O",
        stable_history=arm == "AB",
    )
    agent.register(Shell())
    return agent


def check():
    if sys.platform != "linux" or not shutil.which("bwrap") or os.getuid() == 0:
        raise RuntimeError("Use non-root Linux with bubblewrap and user namespaces enabled")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp).resolve()
        result = Shell().run({"command": "printf isolated"}, ToolContext(path, lambda _: False))
        if not result.startswith("isolated") or not result.endswith("[exit code: 0]"):
            raise RuntimeError("Shell isolation unavailable. No API calls.")
    subprocess.run(
        [
            sys.executable,
            "-B",
            "-m",
            "pytest",
            "-q",
            "-o",
            "addopts=",
            "tests/controlcode/test_candidate_efficiency.py",
            "tests/controlcode/test_cache_ab.py",
        ],
        cwd=HERE.parents[1],
        check=True,
    )


def trial(arm, plan, send):
    dest = OUT / arm
    dest.mkdir()
    journal = dest / "journal.jsonl"
    ledger = Ledger(journal, MODEL, CAPS, PRICES)
    meter = Meter(ledger, send)
    results = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve() / "task"
            work.mkdir()
            apply(work, plan.initial)
            resume = None
            for index, (prompt, allowed, changes) in enumerate(plan.public_turns):
                apply(work, changes)
                before = read_workspace(work)
                session = Session(Path(tmp) / "sessions", resume)
                meter.turn = index + 1
                agent = make_agent(arm, meter, work, session, allowed)
                prompt += "\n\nUse local tools to inspect the workspace as needed."
                prompt += "\nWrite scope: " + ", ".join(allowed) + ". Keep all other files unchanged."
                agent.run(prompt)
                resume = session.path
                result = grade(index, allowed, before, read_workspace(work))
                results.append(result)
                print(arm, index + 1, result, ledger.requests, ledger.amount, flush=True)
                if result != "pass":
                    break
    finally:
        stopped = ledger.stopped
        ledger.close()
    audit = inspect_journal(journal)
    metrics = meter.metrics.summary()
    if (
        audit["requires_audit"]
        or audit["settled"] != ledger.requests
        or stopped
        or metrics["parse_errors"]
        or len(metrics["timeline"]) != ledger.requests
    ):
        raise RuntimeError("Check billing and metrics. Do not replay.")
    save(
        dest / "report.json",
        dict(
            arm=arm,
            rounds=results,
            audit=audit,
            metrics=metrics,
            seconds=round(time.monotonic() - meter.start, 3),
        ),
    )
    if results[-1] == "out_of_scope":
        raise RuntimeError("Write scope violation")


def report():
    spent = Decimal(0)
    rows = []
    for arm in ARMS:
        folder = OUT / arm
        journal = folder / "journal.jsonl"
        if not journal.exists():
            print(arm, "not started")
            continue
        audit = inspect_journal(journal)
        print(arm, audit, flush=True)
        if audit["requires_audit"] or not (folder / "report.json").exists():
            raise RuntimeError("Incomplete trial. Do not replay.")
        current_report = json.loads((folder / "report.json").read_bytes())
        if audit != current_report["audit"]:
            raise ValueError("Ledger changed")
        spent += Decimal(audit["known_amount"])
        bills = {
            event["seq"]: event["usage"]
            for event in map(json.loads, journal.read_bytes().splitlines())
            if event["event"] == "settled"
        }
        trace = current_report["metrics"]["timeline"]

        def hit(items):
            total = sum(bills[item["seq"]]["input"] for item in items)
            cached = sum(bills[item["seq"]]["cached"] for item in items)
            return round(100 * cached / total, 3) if total else None

        first = [operation for operation in trace if operation["first"]]
        rows.append(
            dict(
                arm=arm,
                passed=current_report["rounds"] == ["pass"] * 7,
                status=current_report["rounds"][-1],
                rounds=len(current_report["rounds"]),
                requests=len(trace),
                cost=audit["known_amount"],
                wall_s=current_report["seconds"],
                hit=hit(trace),
                first_hit=hit(first),
                later_hit=hit([operation for operation in trace if not operation["first"]]),
                uncached=sum(usage["input"] - usage["cached"] for usage in bills.values()),
                appended=sum(turn.get("append_only") is True for turn in first),
                schema_changes=sum(bool(operation.get("schema_changed")) for operation in trace),
            )
        )
        print(rows[-1])
    if len(rows) == 3:
        with (OUT / "summary.csv").open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        print("CNY", spent, "remaining", BALANCE - spent)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    for flag in ("check", "live", "report"):
        group.add_argument("--" + flag, action="store_true")
    args = parser.parse_args()
    if args.report:
        return report()
    plan = load()
    print("D-P01 / O A AB / 7 rounds each /", MODEL, "low / 3 CNY maximum /", OUT)
    if not (args.check or args.live):
        return
    if not __debug__:
        raise RuntimeError("Assertions required")
    if args.live and OUT.exists():
        raise RuntimeError("Already started. Use --report only.")
    check()
    if not args.live:
        return
    if not sys.stdin.isatty():
        raise RuntimeError("Interactive terminal required")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        key = getpass.getpass("Qwen API key (hidden, blank cancels): ")
    if not key or any(character.isspace() for character in key):
        return
    OUT.mkdir(parents=True, exist_ok=False)
    save(OUT / "plan.json", dict(arms=ARMS, case=plan.case_id, model=MODEL, initial_balance=str(BALANCE)))
    for arm in ARMS:
        trial(arm, plan, provider(ENDPOINT, key, MODEL, "low", CAPS.max_output))
    report()


if __name__ == "__main__":
    main()
