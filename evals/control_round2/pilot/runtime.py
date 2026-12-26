"""Load the pinned host-side Selfset release and install native CLI dependencies."""
import hashlib
import importlib
import importlib.util
import json
import shutil
import subprocess
import sys
import uuid
from tempfile import TemporaryDirectory
from pathlib import Path
from zipfile import ZipFile

from . import CASES, HERE
from ..selfset_core import digest

ROOT = HERE.parents[2]
WORK = ROOT / "eval-runs/local/pilot-v212"
PREP = WORK.parent / "cc-r2-prep"
MANIFEST = "fa8d842c87c39b4bffa62895a2e654010bc1c570dff6054865566445c8a169b4"
PREFIX = "tea-selfset-v2.1.2-cloud-handoff/v212/"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def unpack(archive, folder):
    # Never run a launcher from the outer ZIP. Only names from a pinned manifest
    # may be read or written, including the scorer loaded below.
    with ZipFile(archive) as z:
        def checked(name, expected):
            entry = z.getinfo(PREFIX + name)
            if entry.file_size > 32 * 1024 * 1024:
                raise ValueError("Oversized handoff entry")
            data = z.read(entry)
            if sha(data) != expected:
                raise ValueError(f"Unexpected Selfset version or modified file: {name}")
            return data

        manifest = json.loads(checked("checksums.json", MANIFEST))
        for name, checksum in manifest.items():
            data = checked(name, checksum)
            if name.startswith(("evals/", "bank/")) or name == "design.json":
                dest = folder / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)


def selection_cases(selection, cases, freeze):
    """Only select records already authenticated by the original release."""
    if (selection.get("version") != "dev-selection-v1"
            or selection.get("pack") != freeze["pack_sha256"]
            or selection.get("core") != freeze["grading_core_sha256"]):
        raise ValueError("Wrong Dev release")
    bank = {c["id"]: c for c in cases}
    rows = selection["cases"]
    if not isinstance(rows, list) or not rows:
        raise ValueError("Empty selection")
    selected = {}
    for row in rows:
        cid = row["id"]
        if cid not in bank or cid in selected or cid in CASES:
            raise ValueError("Unknown, duplicate or pilot case")
        c = bank[cid]
        if (c["split"] != "dev" or digest(c) != row["sha256"]
                or len(c["turns"]) != row["rounds"] or c["group"] != row["group"]
                or c["family"] != row["family"] or c.get("source_id") != row["source"]):
            raise ValueError("Case fingerprint or metadata mismatch")
        selected[cid] = row["public_sha256"]
    return selected


def build_schedule(rows, systems):
    result = []
    for i, row in enumerate(rows):
        offset = i % len(systems)
        order = systems[offset:] + systems[:offset]
        result.append(dict(row, system_order=list(order)))
    return result


class Runtime:
    def __init__(self, archive, folder, selection=None, *, tea_only=False):
        unpack(archive, folder)
        self.modules = folder / "evals/control_round2"
        # Keep the original package separate from this checkout's older scorer.
        name = "_selfset_" + uuid.uuid4().hex
        spec = importlib.util.spec_from_file_location(name, self.modules / "__init__.py")
        sys.modules[name] = importlib.util.module_from_spec(spec)
        self.audit = importlib.import_module(name + ".audit_v2")
        self.host = importlib.import_module(name + ".accounting_selfset_run")
        self.live = importlib.import_module(name + ".accounting_live_run")
        self.core = importlib.import_module(name + ".selfset_core")
        self.summary = importlib.import_module(name + ".summary_v2")
        cases = self.host.load_cases("dev")
        self.freeze = self.host.require_freeze(cases, "dev")
        expected_cases = ({cid: entry[1] for cid, entry in CASES.items()} if selection is None
                          else selection_cases(selection, cases, self.freeze))
        bank = {c["id"]: c for c in cases}
        self.cases = {cid: bank[cid] for cid in expected_cases}
        rows = {r["id"]: r for r in self.host.build_plan(cases, "dev")["cases"]}
        self.tea_only = tea_only
        self.systems = ("tea",) if tea_only else self.live.SYSTEMS
        self.plan = dict(cases=build_schedule([rows[c] for c in self.cases], self.systems),
                         pilot=selection is None, planned_trials=len(self.cases)*len(self.systems))
        if selection is not None:
            self.plan["selection_sha256"] = digest(selection)
        for cid, expected in expected_cases.items():
            c = self.cases[cid]
            public = dict(id=cid, initial=c["initial"], turns=[
                {k: t[k] for k in ("prompt", "allowed_paths", "external_changes_before")}
                for t in c["turns"]])
            if digest(public) != expected or rows[cid]["status"] != "ready":
                raise ValueError(f"Public projection mismatch: {cid}")


def install():
    if subprocess.check_output(["node", "-p", "process.versions.modules"], text=True).strip() != "137":
        raise ValueError("Node 24 required for the pinned SQLite binary")
    wheels = PREP / "wheels"
    wheels.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "-m", "pip", "download", "--only-binary=:all:",
                    "--platform", "manylinux2014_x86_64", "--require-hashes", "-r",
                    HERE.parent / "wheels.txt", "-d", wheels], check=True)
    libs = WORK / "libs"
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-index", "--target", libs,
                    "--upgrade", "--find-links", wheels, "--require-hashes", "-r",
                    HERE.parent / "wheels.txt"], check=True)
    sys.path.insert(0, str(libs))
    from .. import packages
    packages.main()
    cli = WORK / "cli"
    cli.mkdir(exist_ok=True)
    shutil.copyfile(HERE.parent / "package.json", cli / "package.json")
    lock = (PREP / "npm/package-lock.json").read_text("utf8")
    (cli / "package-lock.json").write_text(lock.replace("file:/packs/", (PREP / "npm").as_uri() + "/"), "utf8")
    with TemporaryDirectory(dir=WORK) as cache:
        subprocess.run(["npm", "ci", "--offline", "--ignore-scripts", "--no-audit", "--no-fund",
                        "--cache", cache], cwd=cli, check=True)
    subprocess.run(["npm", "ls", "--depth=0"], cwd=cli, check=True)
    binary = cli / "node_modules/better-sqlite3/build/Release/better_sqlite3.node"
    binary.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(PREP / "better_sqlite3.node", binary)
    shutil.copyfile(shutil.which("node"), cli / "node")
    (cli / "node").chmod(0o755)
    if not (cli / "python").is_symlink():
        (cli / "python").symlink_to("/usr/bin/python3")


def environment():
    paths = [HERE.parent / n for n in ("packages.py", "package.json", "package-lock.json", "wheels.txt")]
    paths.extend(HERE.glob("*.py"))
    for folder in ("agent", "control", "runtime_bench"):
        paths.extend((ROOT / folder).glob("*.py"))
    cli = WORK / "cli"
    packages = json.loads((HERE.parent / "package.json").read_bytes())["dependencies"]
    for name, expected in packages.items():
        if json.loads((cli / "node_modules" / name / "package.json").read_bytes())["version"] != expected:
            raise ValueError("CLI version changed")
    paths.extend([cli / "node", cli / "package-lock.json",
                  cli / "node_modules/better-sqlite3/build/Release/better_sqlite3.node"])
    code = digest({str(p.relative_to(ROOT)): sha(p.read_bytes()) for p in paths})
    return dict(code=code, manifest=MANIFEST, clients=packages, backend="bubblewrap",
                node=subprocess.check_output([cli / "node", "-v"], text=True).strip(),
                python=subprocess.check_output(["/usr/bin/python3", "-V"], text=True).strip(),
                bwrap=subprocess.check_output(["bwrap", "--version"], text=True).strip())
