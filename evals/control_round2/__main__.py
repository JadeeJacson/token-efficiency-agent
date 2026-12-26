"""Build or run the offline four-CLI integration check from the repository root."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
OUT = ROOT / "eval-runs/local/cc-r2-prep"
SYSTEMS = ("tea", "pi", "dsh", "mcode")
IMAGE = "tea-r2:probe"


def checked(*cmd):
    return subprocess.check_output(cmd, cwd=ROOT, text=True, encoding="utf8").strip()


def build():
    from . import packages
    packages.main()
    wheels = OUT / "wheels"
    subprocess.run([sys.executable, "-m", "pip", "download", "--disable-pip-version-check",
                    "--only-binary=:all:", "--platform", "manylinux2014_x86_64",
                    "-d", str(wheels), "--require-hashes", "-r", str(HERE / "wheels.txt")],
                   cwd=ROOT, check=True)
    subprocess.run(["docker", "build", "-f", "evals/control_round2/Dockerfile",
                    "-t", IMAGE, "."], cwd=ROOT, check=True)


def run(image, system):
    name = "tea-r2-" + uuid.uuid4().hex
    args = ["docker", "run", "--name", name, "--rm", "--network", "none", "--read-only",
            "--user", "1000:1000", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
            "--tmpfs", "/tmp:rw,size=512m,mode=1777", "--memory", "2g", "--pids-limit", "180",
            "--cpus", "2", image, "python", "/opt/probe.py", system]
    try:
        p = subprocess.run(args, capture_output=True, encoding="utf8", errors="replace", timeout=160)
    except subprocess.TimeoutExpired:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=20)
        return dict(system=system, passed=False, error="wall timeout")
    try:
        row = json.loads(p.stdout)
        if row["source_sha256"] != hashlib.sha256((HERE/"probe.py").read_bytes()).hexdigest():
            return dict(system=system, passed=False, error="stale probe image, use --build")
        if row["system"] != system or row["mode"] != "synthetic":
            raise ValueError("unexpected report")
    except (ValueError, KeyError, TypeError):
        return dict(system=system, passed=False, error=(p.stderr+p.stdout)[-1200:])
    row["exit_code"] = p.returncode
    row["passed"] = row.get("passed") is True and p.returncode == 0
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--system", choices=SYSTEMS, action="append")
    args = parser.parse_args()
    if args.build:
        build()
    image = checked("docker", "image", "inspect", "--format", "{{.Id}}", IMAGE)
    batch = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    folder = OUT / "probes" / batch
    folder.mkdir(parents=True, exist_ok=False)
    print(folder, flush=True)
    rows = []
    for system in args.system or SYSTEMS:
        r = run(image, system)
        rows.append(r)
        print(system, "PASS" if r["passed"] else "FAIL", len(r.get("calls", [])),
              r.get("error", ""), flush=True)
        (folder / (system+".json")).write_text(json.dumps(r, indent=2)+"\n", encoding="utf8")
    summary = dict(mode="offline-transport", image=image, started=batch,
                   versions={r["system"]: r.get("version") for r in rows},
                   source_sha256=hashlib.sha256((HERE / "probe.py").read_bytes()).hexdigest(),
                   systems={r["system"]: r["passed"] for r in rows},
                   files={p.name:hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in sorted(folder.glob("*.json"))})
    (folder / "summary.json").write_text(json.dumps(summary, indent=2)+"\n", encoding="utf8")
    return int(not all(r["passed"] for r in rows))


if __name__ == "__main__":
    sys.exit(main())
