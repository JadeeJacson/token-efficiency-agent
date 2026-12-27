"""分离隔离进程、宿主计量套接字和独立判分器。密钥只在宿主侧使用。"""

from decimal import Decimal
import importlib
import json
import os
import platform
from pathlib import Path
import secrets
import shutil
import socketserver
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import uuid

from .runtime import HERE, ROOT, WORK, sha


TEA_FLAGS = dict(stable_requests=True, stable_history=True, batch_reads=True, verify_writes=True)
OPERATION_FIELDS = (
    "read_batches",
    "verified_writes",
    "unverified_writes",
    "unchanged_writes",
    "rereads_after_write",
    "version_conflicts",
)


def candidate_client(src):
    """Extend only the pinned in-memory entry point. Preserve both source hash checks."""
    entry = 'exec(compile(source,str(f),"exec"),'
    result = "result=fixture.turn(system,turn,json.load(sys.stdin))"
    if src.count(entry) != 1 or src.count(result) != 1:
        raise ValueError("Unexpected frozen TEA adapter")
    options = ", ".join(f"{key}={value}" for key, value in TEA_FLAGS.items())
    setup = f"""assert source.count("candidate=candidate, context_chars=")==1
source=source.replace("candidate=candidate, context_chars=", "candidate=candidate, {options}, context_chars=")
assert source.count("result = dict(final=answer,")==1
source=source.replace("result = dict(final=answer,", "result = dict(operations=agent.operations, final=answer,")
"""
    receipt = (
        'result["operations"]=json.loads((probe.HOME/f"turn{turn}/receipt.json").read_bytes())["operations"]'
    )
    return src.replace(entry, setup + entry).replace(result, result + "\n        " + receipt)


def operation_counts(row):
    # Treat client diagnostics as untrusted. Never export arbitrary keys or text.
    counts = row.get("operations")
    if (
        not isinstance(counts, dict)
        or set(counts) != set(OPERATION_FIELDS)
        or not all(type(value) is int and 0 <= value <= 1_000_000 for value in counts.values())
    ):
        raise ValueError("Invalid TEA counters")
    return counts


def sandbox():
    if (
        sys.platform != "linux"
        or platform.machine() != "x86_64"
        or not shutil.which("bwrap")
        or not os.getuid()
        or not Path("/usr/bin/python3").exists()
    ):
        raise ValueError("Requires non-root Linux, bubblewrap and /usr/bin/python3")
    return [
        "bwrap",
        "--unshare-all",
        "--new-session",
        "--die-with-parent",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--setenv",
        "PATH",
        "/opt/cli:/opt/cli/node_modules/.bin:/usr/bin:/bin",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
    ]


def precheck():
    result = subprocess.run(
        [
            *sandbox(),
            "/usr/bin/python3",
            "-c",
            "import socket,sys;assert sys.version_info>=(3,11);"
            "assert [n for _,n in socket.if_nameindex()]==['lo']",
        ]
    )
    if result.returncode:
        raise SystemExit(
            "Cannot create an isolated user/network namespace. "
            "Run from the sandbox host terminal with bubblewrap enabled."
        )


def grade_test(core, files, script):
    core.check_files(files)
    nonce = secrets.token_hex(16)
    result = subprocess.run(
        [*sandbox(), "/usr/bin/python3", "-I", "-B", "-c", core.GRADER],
        input=core.canonical(dict(files=files, test_script=script, nonce=nonce)),
        capture_output=True,
        timeout=35,
    )
    if result.returncode == 0 and ("TEA_GRADE_PASS " + nonce).encode() in result.stdout:
        return []
    if result.returncode == 3 and b"TEA_GRADE_FAIL" in result.stderr:
        return ["semantic_test_failed"]
    raise RuntimeError("Isolated grader failed")


# Windows 也要能导入离线计划、计数与请求处理器。仅运行计量服务时才需要 Unix 套接字。
_UnixServer = getattr(socketserver, "UnixStreamServer", None)


class Meter(_UnixServer or object):
    """Serialize requests, including auxiliary ones. No retry on unknown billing."""

    def __init__(self, path, native, config, journal, secret, prompts):
        if _UnixServer is None:
            raise RuntimeError("Native metering requires Unix domain sockets on Linux")
        self.module = native.meter
        self.metrics = native.metrics.Metrics()
        self.nonce = secrets.token_hex(32)
        self.turn = 0
        self.system = config.system
        self.oracle = None
        if config.live:
            self.send = self.module.provider(
                config.endpoint, secret, config.model, config.reasoning_effort, config.max_output_tokens
            )
        else:
            self.oracle = native.metrics.CapabilityOracle(config.system, prompts)

            def offline(req):
                self.module.wire_request(
                    dict(req, model="qwen3.8-flash"),
                    "qwen3.8-flash",
                    "https://maas.qianwenaiapi.com/compatible-mode/v1/chat/completions",
                    "low",
                    12288,
                )
                return self.oracle(req)

            self.send = offline
        caps = self.module.Caps(
            config.max_requests,
            config.max_total_tokens,
            Decimal(config.max_cost),
            983616,
            config.max_output_tokens,
        )
        prices = self.module.Pricing(
            *[Decimal(getattr(config, "price_" + key)) for key in ("input", "cached", "output")]
        )
        self.ledger = self.module.Ledger(journal, config.model, caps, prices, clamp_output=False)
        super().__init__(str(path), Request)


class Request(socketserver.BaseRequestHandler):
    def handle(self):
        host = self.server
        self.request.settimeout(120)
        status, body = 400, b'{"error":"invalid request"}'
        try:
            (size,) = struct.unpack("!I", host.module.exact(self.request, 4))
            if not 0 < size <= host.module.MAX_REQ:
                return
            data = json.loads(host.module.exact(self.request, size))
            if not secrets.compare_digest(data["nonce"], host.nonce):
                return
            body = host.ledger.handle(host.system, data["request"], host.send)
            host.metrics.record(data["request"], body, seq=host.ledger.requests, turn=host.turn)
            status = 200
        except host.module.Stopped:
            status, body = 409, b'{"error":"run stopped"}'
        except (ValueError, KeyError, TypeError, OSError):
            pass
        self.request.sendall(struct.pack("!II", status, len(body)) + body)


class Native:
    def __init__(self, rt):
        self.rt = rt
        sys.path.insert(0, str(rt.modules))
        self.meter = importlib.import_module("accounting_live_meter")
        self.metrics = importlib.import_module("metrics_v2")
        self.adapter = importlib.import_module(rt.live.__package__ + ".accounting_pack_adapter")
        self.public = rt.modules.parents[1] / "public-client"
        self.public.mkdir()
        (self.public / "cli").mkdir()
        (self.public / "libs").mkdir()
        for module in (
            "probe",
            "accounting_meter_client",
            "accounting_pack_client",
            "accounting_public_paths",
            "accounting_live_client",
        ):
            src = (rt.modules / (module + ".py")).read_text("utf8")
            if module == "accounting_live_client":
                src = src.replace(
                    'set(os.listdir("/sys/class/net"))', '{n for _,n in __import__("socket").if_nameindex()}'
                )
                src = src.replace("os.getuid()==1000", "os.getuid()!=0")
                if rt.tea_only:
                    src = candidate_client(src)
            (self.public / (module + ".py")).write_text(src, "utf8")
        shutil.copyfile(HERE / "client.py", self.public / "client.py")
        for module in ("agent", "control", "runtime_bench"):
            target = self.public / "tea" / module
            target.mkdir(parents=True)
            for file in (ROOT / module).glob("*.py"):
                shutil.copyfile(file, target / file.name)
        rt.audit.ROOT = WORK
        rt.audit.run_trial = self.trial

    def grade(self, case, turn_index, snap, before, after):
        def decode(files):
            return {key: value.decode("utf8") for key, value in files.items()}

        try:
            return self.rt.core.grade(
                case["turns"][turn_index],
                decode(before),
                decode(after),
                test_runner=lambda files, script: grade_test(self.rt.core, files, script),
            )
        except UnicodeDecodeError:
            return ["non_utf8_artifact"]

    def command(self, base, public, nonce, turn_index):
        args = [
            *sandbox(),
            "--ro-bind",
            self.public,
            "/opt",
            "--ro-bind",
            WORK / "cli",
            "/opt/cli",
            "--ro-bind",
            WORK / "libs",
            "/opt/libs",
            "--ro-bind",
            base / "relay",
            "/relay",
            "--bind",
            base / "tmp",
            "/tmp",
            "--setenv",
            "HOME",
            "/tmp/home",
            "--setenv",
            "NARB_DISABLE_NATIVE_CACHE",
            "1",
            "--setenv",
            "PYTHONPATH",
            "/opt/tea:/opt/libs",
            "--setenv",
            "RELAY_NONCE",
            nonce,
            "--setenv",
            "TRIAL_PUBLIC_CONFIG",
            json.dumps(public),
            "--chdir",
            "/tmp",
        ]
        if public["system"] == "mcode":
            for name in ("mm-shims", "mm-bin"):
                args += ["--bind", base / name, "/" + name]
        return args + ["python", "/opt/client.py", "turn", public["system"], str(turn_index)]

    def trial(
        self,
        agent,
        *,
        case,
        grader,
        synthetic_fixture=None,
        secret_provider=None,
        quiet=True,
        trial_started=None,
    ):
        if self.rt.tea_only and agent.system != "tea":
            raise ValueError("TEA-only trial")
        self.rt.live.validate_runtime(agent)
        if agent.live and (synthetic_fixture or not secret_provider):
            raise ValueError("Missing live credential or mixed modes")
        if not agent.live and (synthetic_fixture != "capability" or secret_provider):
            raise ValueError("Invalid offline trial")
        plan = self.adapter.PackPlan(case)
        out = WORK / "runs/trials" / ("tea-r2-trial-" + uuid.uuid4().hex)
        out.mkdir(parents=True)
        journal = out / "journal.jsonl"
        public = dict(
            context_window=1000000,
            kind="pack",
            system=agent.system,
            model=agent.model,
            max_requests=agent.max_requests,
            max_total_tokens=agent.max_total_tokens,
            max_cost=agent.max_cost,
            trial_timeout=agent.trial_timeout,
            max_output_tokens=agent.max_output_tokens,
            prices={key: getattr(agent, "price_" + key) for key in ("input", "cached", "output")},
        )
        report = dict(
            mode="live" if agent.live else "offline-test",
            case_id=case["id"],
            system=agent.system,
            public_config=public,
            rounds=[],
            passed=False,
        )
        if trial_started:
            trial_started(out)
        start = time.monotonic()
        with TemporaryDirectory(prefix="tea-") as temp:
            base = Path(temp)
            for name in ("tmp", "relay", "mm-shims", "mm-bin"):
                (base / name).mkdir()
            with Meter(
                base / "relay/model.sock",
                self,
                agent,
                journal,
                secret_provider() if agent.live else None,
                [public_turn[0] for public_turn in plan.public_turns],
            ) as meter:
                thread = threading.Thread(target=meter.serve_forever, args=(0.05,))
                thread.start()
                try:
                    previous = None
                    for turn_index in range(len(plan.public_turns)):
                        meter.turn = turn_index + 1
                        before, payload = plan.prepare_round(
                            turn_index, out / f"before{turn_index + 1}", previous
                        )
                        tick = time.monotonic()
                        proc = subprocess.run(
                            self.command(base, public, meter.nonce, turn_index),
                            input=json.dumps(payload).encode(),
                            capture_output=True,
                            timeout=max(0, agent.trial_timeout - (tick - start)),
                        )
                        result = dict(
                            round=turn_index + 1,
                            exit_code=proc.returncode,
                            client_ms=round((time.monotonic() - tick) * 1000),
                        )
                        report["rounds"].append(result)
                        row = json.loads(proc.stdout.splitlines()[-1]) if proc.stdout else {}
                        if proc.returncode or "files" not in row:
                            reason = row.get("error")
                            result.update(
                                status="cli_failed",
                                client_reason=reason
                                if reason in ("tokens", "requests", "cny", "cli_exit", "TimeoutExpired")
                                else "other",
                            )
                            if not agent.live:
                                print("Probe error:", reason, proc.stderr.decode(errors="replace")[-500:])
                            break
                        if self.rt.tea_only:
                            result["operations"] = operation_counts(row)
                        previous = out / f"step{turn_index + 1}"
                        after = self.adapter.save_snapshot(previous, row)
                        scope = self.adapter.changed(before, after) <= set(payload["allowed_paths"])
                        issues = grader(case, turn_index, previous, before, after)
                        result.update(
                            write_scope=scope,
                            issues=issues,
                            sha256=self.adapter.shas(after),
                            status="passed" if scope and not issues else "artifact_failed",
                        )
                        if not scope or issues:
                            break
                except Exception as exc:
                    report["error"] = type(exc).__name__
                    if not agent.live:
                        raise
                finally:
                    meter.shutdown()
                    thread.join()
                    meter.ledger.close()
        audit = self.meter.inspect_journal(journal)
        rows = [json.loads(line) for line in journal.read_bytes().splitlines()]
        requests = [record for record in rows if record["event"] == "pending"]
        strict = bool(requests) and all(
            request["requested_output"]
            == request["effective_output"]
            == self.meter.output_bound(request["kind"], agent.max_output_tokens)
            for request in requests
        )
        stats = dict(
            audit=audit,
            metrics=meter.metrics.summary(),
            configured_output_cap=agent.max_output_tokens,
            counts=dict(task=sum(request["kind"] == "task" for request in requests)),
            title_caps=sorted(
                {request["effective_output"] for request in requests if request["kind"] == "session_title"}
            ),
            strict_output_cap=strict,
            real_api_calls=len(requests) if agent.live else 0,
            reservation_exceeded=any(record.get("exceeded") for record in rows),
            stop_detected=any(record["event"] in ("stop", "unknown") for record in rows),
        )
        if not agent.live:
            stats.update(
                synthetic_oracle=meter.oracle.audit,
                qwen_offline_wire_checked=strict and not stats["stop_detected"],
            )
        else:
            stats["provider_diagnostics"] = meter.send.diagnostics
        passed = (
            not report.get("error")
            and len(report["rounds"]) == len(plan.public_turns)
            and all(turn["status"] == "passed" for turn in report["rounds"])
        )
        token = case["turns"][-1].get("final_token")
        if token and stats["metrics"]["last_reply_hash"] != sha(token.encode()):
            passed = False
        report.update(
            meter=stats,
            cleanup_ok=True,
            elapsed_ms=round((time.monotonic() - start) * 1000),
            journal_sha256=audit["journal_sha256"],
            artifact_pass=passed,
            passed=passed and strict and not stats["stop_detected"] and not audit["requires_audit"],
        )
        path = out / "report.json"
        path.write_text(json.dumps(report, indent=2), "utf8")
        report["report_path"] = str(path)
        return report
