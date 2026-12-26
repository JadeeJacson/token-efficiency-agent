"""Trusted journal volume crash/restart acceptance; no paid calls."""

import hashlib, json, uuid
from pathlib import Path
from .accounting_integration import docker, common, OUT, ROOT, CLIENT

METER = "tea-r2:metering-recovery"


def main():
    tag = "tea-r2-journal-" + uuid.uuid4().hex
    out = OUT / "metering" / tag
    out.mkdir(parents=True, exist_ok=False)
    report = dict(mode="synthetic-crash-restart", real_api_calls=0, passed=False)
    created = False
    allocated = []
    try:
        if docker("volume", "inspect", tag, check=False).returncode == 0:
            raise RuntimeError("volume collision")
        docker("volume", "create", tag)
        created = True
        mount = ["--mount", f"type=volume,source={tag},target=/journal"]
        for stage in ("crash", "recover"):
            name = tag + "-" + stage
            allocated.append(name)
            process = docker(
                "run",
                "--rm",
                *common(name),
                *mount,
                METER,
                "python",
                "/opt/accounting_crash.py",
                stage,
                check=False,
            )
            report[stage + "_exit"] = process.returncode
            if stage == "crash":
                assert process.returncode == 73
            else:
                if process.returncode:
                    report["synthetic_recover_error"] = process.stderr[-600:]
                    raise RuntimeError("recover failed")
                report["recovery"] = json.loads(process.stdout.strip())
        name = tag + "-contestant"
        allocated.append(name)
        process = docker(
            "run",
            "--rm",
            *common(name),
            CLIENT,
            "python",
            "-c",
            "import os,pathlib; assert not pathlib.Path('/journal/ledger.jsonl').exists(); "
            "assert not pathlib.Path('/var/run/docker.sock').exists(); "
            "assert not pathlib.Path('/opt/accounting_recovery.py').exists(); "
            "assert set(os.listdir('/sys/class/net'))=={'lo'}",
            check=False,
        )
        report["contestant_journal_inaccessible"] = process.returncode == 0
        report["source_sha256"] = {
            key: hashlib.sha256((ROOT / "evals/control_round2" / key).read_bytes()).hexdigest()
            for key in (
                "accounting_recovery.py",
                "accounting_crash.py",
                "accounting_recovery_run.py",
                "accounting_ledger.py",
            )
        }
        report["passed"] = (
            report["contestant_journal_inaccessible"] and report["recovery"]["existing_run_reopen_denied"]
        )
    except Exception as exc:
        report["error_type"] = type(exc).__name__
    finally:
        ok = True
        for name in allocated:
            if docker("container", "inspect", name, check=False).returncode == 0:
                ok &= docker("rm", "-f", name, check=False).returncode == 0
        if created:
            ok &= docker("volume", "rm", tag, check=False).returncode == 0
        report["cleanup_ok"] = ok
        report["passed"] &= ok
        process = out / "report.json"
        process.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
        print(str(process))
        print(json.dumps(report))
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
