"""Run four real CLI probes against isolated synthetic accounting containers.

No provider URL/key accepted. Each CLI has --network none and a dedicated RO
Docker volume exposing only its authenticated model Unix socket. The trusted
meter also has --network none, and its journal stays in its private tmpfs.
"""

import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import time
import uuid
from .__main__ import ROOT, OUT

SYSTEMS = ("tea", "pi", "dsh", "mcode")
METER = "tea-r2:metering-offline"
CLIENT = "tea-r2:metering-contestant"
BASE = "tea-r2:probe"


def docker(*args, timeout=60, check=True):
    process = subprocess.run(
        ["docker", *args], cwd=ROOT, capture_output=True, encoding="utf8", errors="replace", timeout=timeout
    )
    if check and process.returncode:
        raise RuntimeError("docker operation failed: " + args[0])
    return process


def common(name):
    return [
        "--name",
        name,
        "--network",
        "none",
        "--read-only",
        "--user",
        "1000:1000",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--tmpfs",
        "/tmp:rw,size=512m,mode=1777",
        "--memory",
        "2g",
        "--pids-limit",
        "180",
        "--cpus",
        "2",
    ]


def main():
    tag = "tea-r2-meter-" + uuid.uuid4().hex
    out = OUT / "metering" / tag
    out.mkdir(parents=True, exist_ok=False)
    report = dict(mode="synthetic-only", systems={}, real_api_calls=0, passed=False)
    vols = {}
    containers = []
    nonces = {system_name: secrets.token_hex(32) for system_name in SYSTEMS}
    meter = tag + "-trusted"
    try:
        own_files = (
            "accounting_ledger.py",
            "accounting_meter_server.py",
            "accounting_meter_client.py",
            "accounting_integration.py",
            "accounting_Dockerfile",
            "accounting_Dockerfile.dockerignore",
            "probe.py",
        )
        report["source_sha256"] = {
            name: hashlib.sha256((ROOT / "evals/control_round2" / name).read_bytes()).hexdigest()
            for name in own_files
        }
        report["images"] = {
            index: docker("image", "inspect", index, "--format", "{{.Id}}").stdout.strip()
            for index in (BASE, METER, CLIENT)
        }
        mounts = []
        for system_name in SYSTEMS:
            name = tag + "-" + system_name
            if docker("volume", "inspect", name, check=False).returncode == 0:
                raise RuntimeError("volume name already exists")
            docker("volume", "create", name)
            vols[system_name] = name
            mounts += [
                "--mount",
                f"type=volume,source={name},target=/relay/{system_name}",
                "-e",
                f"RELAY_NONCE_{system_name.upper()}={nonces[system_name]}",
            ]
        docker("run", "-d", *common(meter), *mounts, METER)
        containers.append(meter)
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if "READY" in docker("logs", meter, check=False).stdout.splitlines():
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("meter readiness timed out")

        def run_client(current_system_name, extra=False):
            name = tag + "-cli-" + current_system_name + ("-extra" if extra else "")
            containers.append(name)
            process = docker(
                "run",
                "--rm",
                *common(name),
                "--mount",
                f"type=volume,source={vols[current_system_name]},target=/relay,readonly",
                "-e",
                f"RELAY_NONCE={nonces[current_system_name]}",
                CLIENT,
                "python",
                "/opt/accounting_meter_client.py",
                current_system_name,
                *(["extra"] if extra else []),
                timeout=140,
                check=False,
            )
            try:
                row = json.loads(process.stdout.strip().splitlines()[-1])
            except (ValueError, IndexError):
                row = dict(error="no result")
            row["exit_code"] = process.returncode
            if process.returncode:
                row["synthetic_diagnostic"] = process.stderr[-1200:]
            return row

        for system in SYSTEMS:
            row = run_client(system)
            report["systems"][system] = row
            print(system, row, flush=True)
            if row["exit_code"] or not row.get("passed"):
                raise RuntimeError("contestant failed: " + system)
        docker("exec", meter, "python", "-c", "from pathlib import Path; Path('/tmp/after_cli').touch()")
        extra = run_client("tea", True)
        report["budget_probe"] = extra
        if extra["exit_code"] or not extra.get("budget_blocked"):
            raise RuntimeError("budget probe failure")
        docker("exec", meter, "python", "-c", "from pathlib import Path; Path('/tmp/finish').touch()")
        wait = docker("wait", meter, timeout=30)
        remote = docker("logs", meter)
        row = json.loads(remote.stdout.strip().splitlines()[-1])
        report["meter"] = row
        report["passed"] = (
            wait.stdout.strip() == "0" and all(row["checks"].values()) and all(row["isolation"].values())
        )
    except Exception as error:
        report["error"] = type(error).__name__
        report["where"] = str(error) if isinstance(error, RuntimeError) else "inspect isolated run status"
    finally:
        if meter in containers and "meter" not in report:
            try:
                docker(
                    "exec",
                    meter,
                    "python",
                    "-c",
                    "from pathlib import Path; Path('/tmp/finish').touch()",
                    check=False,
                )
                docker("wait", meter, timeout=15, check=False)
                output = docker("logs", meter, check=False).stdout.splitlines()
                report["meter_diagnostics"] = [json.loads(line) for line in output if line.startswith("{")]
            except Exception:
                pass
        cleanup = []
        for name in reversed(containers):
            exists = docker("container", "inspect", name, check=False).returncode == 0
            if exists:
                status = docker("rm", "-f", name, check=False).returncode == 0
                cleanup.append(status)
        for name in vols.values():
            cleanup.append(docker("volume", "rm", name, check=False).returncode == 0)
        report["cleanup_ok"] = all(cleanup)
        report["passed"] &= report["cleanup_ok"]
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
        print(str(out / "report.json"), flush=True)
        print(json.dumps(report, ensure_ascii=False), flush=True)
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
