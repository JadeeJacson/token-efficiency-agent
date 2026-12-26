"""Grader-only SWE-bench Lite dev calibration. No models, no contestant access."""

from __future__ import annotations
import argparse
import hashlib
import json
import os
from pathlib import Path
from datetime import datetime, timezone
from contextlib import redirect_stdout, redirect_stderr
from importlib.metadata import version
from .panel import CANDIDATES, DEV_SHA256, OUT, load_projection

HARNESS = "4.0.4"
# The pinned harness filters empty predictions and requires a valid patch.
# This creates only an inert, uniquely named text file, not source/test edits.
BASELINE = """diff --git a/.tea-round2-baseline-marker-20261224 b/.tea-round2-baseline-marker-20261224
new file mode 100644
--- /dev/null
+++ b/.tea-round2-baseline-marker-20261224
@@ -0,0 +1 @@
+Baseline calibration; no application source edits.
"""


def statuses(spec, sm, found, report, baseline):
    """Reject missing tests, parser failures, partial reference fixes."""
    if not found or report.get("patch_successfully_applied") is not True:
        return False, 0, 0
    f2p, p2p = spec.FAIL_TO_PASS, spec.PASS_TO_PASS
    if not f2p or not all(key in sm for key in [*f2p, *p2p]):
        return False, 0, 0
    passing = {"PASSED", "XFAIL"}
    failed = sum(sm[test_name] == "FAILED" for test_name in f2p)
    passed = sum(sm[test_name] in passing for test_name in f2p)
    maintained = all(sm[test_name] in passing for test_name in p2p)
    ok = maintained and (
        (failed > 0 and report.get("resolved") is False)
        if baseline
        else (passed == len(f2p) and report.get("resolved") is True)
    )
    return ok, failed, passed


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_selected():
    """Read only grading-side local pinned dev rows. Never emit patch text."""
    import duckdb

    public = load_projection(OUT / "dev-public.json")
    source = OUT / "dev.parquet"
    if digest(source) != DEV_SHA256:
        raise ValueError("private dev digest mismatch")
    sql = "select * from read_parquet(?) where instance_id in (" + ",".join("?" for _ in public) + ")"
    with duckdb.connect() as db:
        result = db.execute(sql, [str(source), *public])
        rows = [dict(zip([value[0] for value in result.description], row)) for row in result.fetchall()]
    if {row["instance_id"] for row in rows} != set(public) or len(rows) != len(public):
        raise ValueError("missing or duplicated private rows")
    for record in rows:
        pub = public[record["instance_id"]]
        if any(record[key] != pub[key] for key in pub):
            raise ValueError("grading/public mismatch")
        if not record.get("patch") or not record.get("test_patch"):
            raise ValueError("missing grading material")
    return {row["instance_id"]: row for row in rows}


class GradingContainers:
    """Keep official controller behavior but constrain its execution containers."""

    def __init__(self, original):
        self.original = original

    def __getattr__(self, name):
        return getattr(self.original, name)

    def create(self, *args, **kwargs):
        forbidden = {"volumes", "mounts", "volumes_from", "privileged", "network", "network_mode", "devices"}
        if forbidden.intersection(kwargs):
            raise ValueError("unexpected harness runtime arguments")
        if kwargs.get("cap_add"):
            raise ValueError("unexpected extra container capabilities")
        kwargs.update(
            network_mode="none",
            cap_drop=["ALL"],
            mem_limit="3g",
            nano_cpus=2_000_000_000,
            pids_limit=180,
            security_opt=["no-new-privileges"],
        )
        return self.original.create(*args, **kwargs)


class GradingClient:
    def __init__(self, original):
        self.original = original
        self.containers = GradingContainers(original.containers)

    def __getattr__(self, name):
        return getattr(self.original, name)


def verify_base(client, image, expected):
    """Check the pulled official environment at the pinned unmodified code commit."""
    import uuid

    container = client.containers.create(
        image=image.id,
        name="tea-r2-base-check-" + uuid.uuid4().hex,
        user="0",
        detach=True,
        command=[
            "/bin/bash",
            "-c",
            "set -e; git -C /testbed rev-parse HEAD; git -C /testbed diff --quiet; git -C /testbed diff --cached --quiet",
        ],
    )
    try:
        container.start()
        result = container.wait(timeout=60)
        head = container.logs().decode("utf8").strip()
        if result["StatusCode"] != 0 or head != expected:
            raise RuntimeError("official image does not expose exact clean tracked base")
        return head
    finally:
        container.remove(force=True)


def smoke_container():
    """Use an existing local Python image; no pulls or grading data."""
    import uuid
    import docker

    client = GradingClient(docker.from_env())
    image = client.images.get("python:3.13-slim-bookworm")
    container = client.containers.create(
        image=image.id,
        name="tea-r2-grader-isolation-" + uuid.uuid4().hex,
        user="0",
        detach=True,
        command=[
            "python",
            "-B",
            "-c",
            "import os; assert set(os.listdir('/sys/class/net')) == {'lo'}; print('isolated')",
        ],
    )
    try:
        container.start()
        result = container.wait(timeout=30)
        container.reload()
        host_config = container.attrs["HostConfig"]
        assert result["StatusCode"] == 0 and container.logs().strip() == b"isolated"
        assert host_config["NetworkMode"] == "none" and host_config["Memory"] == 3 * 1024**3
        assert host_config["NanoCpus"] == 2_000_000_000 and host_config["PidsLimit"] == 180
        assert (
            host_config["CapDrop"] == ["ALL"]
            and not container.attrs["Mounts"]
            and host_config["Privileged"] is False
        )
        print(
            json.dumps(
                {
                    "isolated": True,
                    "image_id": image.id,
                    "network": host_config["NetworkMode"],
                    "memory": host_config["Memory"],
                    "nano_cpus": host_config["NanoCpus"],
                    "pids": host_config["PidsLimit"],
                    "mounts": len(container.attrs["Mounts"]),
                    "cap_drop": host_config["CapDrop"],
                }
            )
        )
    finally:
        container.remove(force=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CANDIDATES, action="append")
    parser.add_argument(
        "--smoke-container", action="store_true", help="verify container bounds with cached Python image"
    )
    parser.add_argument(
        "--check-specs", action="store_true", help="generate official test specs without Docker runs"
    )
    parser.add_argument("--execute", action="store_true", help="run serial local Docker calibration")
    parser.add_argument(
        "--local-build",
        action="store_true",
        help="build official images locally rather than pull official namespace",
    )
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    if not 30 <= args.timeout <= 1800:
        parser.error("timeout must be 30-1800 seconds")
    if args.smoke_container:
        if args.execute or args.check_specs or args.case:
            parser.error("smoke must run on its own")
        return smoke_container()
    if version("swebench") != HARNESS:
        raise ValueError("harness version mismatch")
    # Import trusted grading modules only after moving to a private run folder.
    rows = read_selected()
    if args.execute and not args.case:
        parser.error("execution requires explicit --case; no bulk pulls by default")
    ids = args.case or list(CANDIDATES)
    if len(ids) != len(set(ids)):
        parser.error("duplicate cases")
    if not args.execute:
        report = {"harness": HARNESS, "cases": ids, "planned_grades": 2 * len(ids), "executed": 0}
        if args.check_specs:
            from swebench.harness.test_spec.test_spec import make_test_spec

            specs = [make_test_spec(rows[identifier], namespace="swebench") for identifier in ids]
            report["specs"] = [
                {
                    "instance_id": spec.instance_id,
                    "image": spec.instance_image_key,
                    "f2p_count": len(spec.FAIL_TO_PASS),
                    "p2p_count": len(spec.PASS_TO_PASS),
                }
                for spec in specs
            ]
            if not all(entry["f2p_count"] > 0 for entry in report["specs"]):
                raise ValueError("empty failure-to-pass specification")
        print(json.dumps(report))
        return 0
    root = (OUT / "scoring").resolve()
    run = root / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    run.mkdir(parents=True, exist_ok=False)
    os.chdir(run)
    import docker
    from swebench.harness.docker_build import build_env_images
    from swebench.harness.test_spec.test_spec import make_test_spec
    from swebench.harness.run_evaluation import run_instance
    from swebench.harness.grading import get_logs_eval

    client = GradingClient(docker.from_env())
    if client.info().get("OSType") != "linux":
        raise RuntimeError("Linux Docker engine required")
    # Snapshot package versions for reproduction. No environment variable values.
    from importlib.metadata import distributions

    (run / "packages.json").write_text(
        json.dumps(
            sorted((distribution.metadata["Name"], distribution.version) for distribution in distributions()),
            indent=2,
        ),
        encoding="utf-8",
    )
    summary = {}
    for case in ids:
        row = rows[case]
        spec = make_test_spec(row, namespace=None if args.local_build else "swebench")
        detail = {
            "base_commit": row["base_commit"],
            "image": spec.instance_image_key,
            "harness_version": HARNESS,
            "test_patch_sha256": hashlib.sha256(row["test_patch"].encode("utf8")).hexdigest(),
            "eval_script_sha256": hashlib.sha256(spec.eval_script.encode("utf8")).hexdigest(),
            "controls": {},
        }
        summary[case] = detail
        try:
            if args.local_build:
                build_env_images(client, [row], False, 1)
                from swebench.harness.docker_build import build_instance_image

                build_instance_image(spec, client, None, False)
            else:
                try:
                    client.images.get(spec.instance_image_key)
                except docker.errors.ImageNotFound:
                    client.images.pull(spec.instance_image_key)
            image = client.images.get(spec.instance_image_key)
            detail["image_id"] = image.id
            detail["repo_digests"] = image.attrs.get("RepoDigests", [])
            detail["verified_clean_base"] = verify_base(client, image, row["base_commit"])
            for label, patch in (("baseline", BASELINE), ("gold", row["patch"])):
                if client.images.get(spec.instance_image_key).id != detail["image_id"]:
                    raise RuntimeError("image changed between controls")
                pred = {"instance_id": case, "model_name_or_path": label, "model_patch": patch}
                run_id = "tea-r2-" + run.name + "-" + label
                logs = run / "logs" / "run_evaluation" / run_id / label / case
                if logs.exists():
                    raise RuntimeError("refusing to reuse cached report path")
                detail["controls"][label] = {
                    "run_id": run_id,
                    "model_label": label,
                    "patch_sha256": hashlib.sha256(patch.encode("utf8")).hexdigest(),
                }
                with (run / (case + "-" + label + "-controller.log")).open(
                    "w", encoding="utf8"
                ) as controller:
                    with redirect_stdout(controller), redirect_stderr(controller):
                        result = run_instance(spec, pred, False, False, client, run_id, args.timeout)
                report_path, log_path = logs / "report.json", logs / "test_output.txt"
                if not result or not report_path.is_file() or not log_path.is_file():
                    detail[label] = {"verified": False, "reason": "missing report/log"}
                    continue
                current_report = json.loads(report_path.read_bytes())[case]
                sm, found = get_logs_eval(spec, str(log_path))
                ok, failed, passed = statuses(spec, sm, found, current_report, label == "baseline")
                detail[label] = {
                    "verified": ok,
                    "resolved": current_report["resolved"],
                    "explicit_f2p_failed": failed,
                    "f2p_passed": passed,
                    "f2p_expected": len(spec.FAIL_TO_PASS),
                    "p2p_expected": len(spec.PASS_TO_PASS),
                    "report_sha256": digest(report_path),
                    "test_log_sha256": digest(log_path),
                }
            if client.images.get(spec.instance_image_key).id != detail["image_id"]:
                raise RuntimeError("image changed during controls")
        except Exception as exc:
            # exception details may contain hidden material; raw harness logs stay here.
            detail["error_type"] = type(exc).__name__
        detail["verified"] = "error_type" not in detail and all(
            detail.get(key, {}).get("verified") is True for key in ("baseline", "gold")
        )
        (run / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        print(case, "PASS" if detail["verified"] else "NOT VERIFIED", flush=True)
    print("Grading output:", run, flush=True)
    return 0 if all(value["verified"] for value in summary.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
