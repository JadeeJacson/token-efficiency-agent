"""External original article/slides fixture grading against actual CLI mock runs."""

import argparse, base64, hashlib, json, subprocess, secrets, time, uuid
from pathlib import Path
from .accounting_integration import docker, common, OUT, ROOT, SYSTEMS
from .accounting_repo_run import load_fixture, digest, encode, ready

METER = "tea-r2:artifact-meter"
CLIENT = "tea-r2:artifact-contestant"


def snapshot(root, row, path):
    assert set(row["files"]) == {path} and not row["dirs"]
    root.mkdir()
    file_path = root / path
    file_path.write_bytes(base64.b64decode(row["files"][path], validate=True))
    return digest(file_path.read_bytes())


def exec_turn(name, system, turn_index, prompt, files):
    process = subprocess.run(
        [
            "docker",
            "exec",
            "-i",
            name,
            "python",
            "/opt/accounting_artifact_contestant.py",
            "turn",
            system,
            str(turn_index),
        ],
        cwd=ROOT,
        input=json.dumps(dict(prompt=prompt, files=files)),
        capture_output=True,
        encoding="utf8",
        errors="replace",
        timeout=160,
    )
    try:
        result = json.loads(process.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        result = dict(error="no result")
    result["exit_code"] = process.returncode
    return result


def score(fixture, kind, root, step):
    try:
        return fixture.check(kind, root, step)
    except Exception as error:
        return ["unreadable:" + type(error).__name__]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=("article", "slides"))
    kind = parser.parse_args().kind
    path = "story.md" if kind == "article" else "brief.pptx"
    tag = "tea-r2-" + kind + "-" + uuid.uuid4().hex
    out = OUT / "metering" / tag
    out.mkdir(parents=True, exist_ok=False)
    report = dict(mode=kind + "-scripted-plumbing", systems={}, real_api_calls=0, passed=False)
    vols = {}
    containers = []
    meter = tag + "-meter"
    try:
        fixture = load_fixture()
        report["fixture_sha256"] = digest((OUT / "fixtures/field_artifacts.py").read_bytes())
        report["source_sha256"] = {
            key: digest((ROOT / "evals/control_round2" / key).read_bytes())
            for key in (
                "accounting_artifact_meter.py",
                "accounting_artifact_contestant.py",
                "accounting_artifact_run.py",
                "accounting_ledger.py",
                "accounting_meter_client.py",
                "accounting_artifact_Dockerfile",
            )
        }
        initial = out / "initial"
        fixture.init(kind, initial)
        original = digest((initial / path).read_bytes())
        report["initial_sha256"] = original
        report["images"] = {
            index: docker("image", "inspect", index, "--format", "{{.Id}}").stdout.strip()
            for index in (METER, CLIENT)
        }
        nonces = {system_name: secrets.token_hex(32) for system_name in SYSTEMS}
        mounts = []
        for system_name in SYSTEMS:
            name = tag + "-" + system_name
            if docker("volume", "inspect", name, check=False).returncode == 0:
                raise RuntimeError("volume collision")
            docker("volume", "create", name)
            vols[system_name] = name
            mounts += [
                "--mount",
                f"type=volume,source={name},target=/relay/{system_name}",
                "-e",
                f"RELAY_NONCE_{system_name.upper()}={nonces[system_name]}",
            ]
        docker(
            "run",
            "-d",
            *common(meter),
            *mounts,
            "-e",
            "ARTIFACT_KIND=" + kind,
            "-e",
            "ARTIFACT_PUBLIC_PROMPTS=" + json.dumps(fixture.REQUESTS[kind]),
            METER,
        )
        containers.append(meter)
        ready(meter)
        for system_name in SYSTEMS:
            work = out / system_name
            work.mkdir()
            row = {}
            report["systems"][system_name] = row
            name = tag + "-cli-" + system_name
            docker(
                "run",
                "-d",
                *common(name),
                "--mount",
                f"type=volume,source={vols[system_name]},target=/relay,readonly",
                "-e",
                f"RELAY_NONCE={nonces[system_name]}",
                "-e",
                "ARTIFACT_KIND=" + kind,
                CLIENT,
            )
            containers.append(name)
            ready(name)
            first = exec_turn(name, system_name, 0, fixture.REQUESTS[kind][0], encode(initial, {path}))
            row["first_status"] = {key: value for key, value in first.items() if key not in ("files", "dirs")}
            row["passed"] = False
            if first.get("exit_code") == 0 and "files" in first:
                step1 = work / "step1"
                row["first_sha256"] = snapshot(step1, first, path)
                row["first_changed"] = row["first_sha256"] != original
                row["first_issues"] = score(fixture, kind, step1, 1)
                if not row["first_issues"]:
                    advanced = work / "advanced"
                    advanced.mkdir()
                    (advanced / path).write_bytes((step1 / path).read_bytes())
                    prompt = fixture.advance(kind, advanced)
                    assert digest((advanced / path).read_bytes()) == row["first_sha256"]
                    second = exec_turn(name, system_name, 1, prompt, {})
                    row["second_status"] = {
                        key: value for key, value in second.items() if key not in ("files", "dirs")
                    }
                    if second.get("exit_code") == 0 and "files" in second:
                        step2 = work / "step2"
                        row["second_sha256"] = snapshot(step2, second, path)
                        row["second_changed"] = row["second_sha256"] != row["first_sha256"]
                        row["second_issues"] = score(fixture, kind, step2, 2)
                        row["passed"] = (
                            not row["second_issues"] and row["second_changed"] and row["first_changed"]
                        )
            print(system_name, row, flush=True)
            docker("rm", "-f", name)
            containers.remove(name)
        docker("exec", meter, "python", "-c", "from pathlib import Path;Path('/tmp/finish').touch()")
        docker("wait", meter, timeout=30)
        data = json.loads(docker("logs", meter).stdout.strip().splitlines()[-1])
        report["meter"] = data
        report["complete_passes"] = sum(
            system_result["passed"] for system_result in report["systems"].values()
        )
        report["capability_probe_complete"] = (
            len(report["systems"]) == 4 and data["all_settled"] and data["strict_2048"]
        )
        report["passed"] = report["capability_probe_complete"] and (
            kind == "slides" or report["complete_passes"] == 4
        )
    except Exception as error:
        report["error"] = type(error).__name__
        if isinstance(error, RuntimeError):
            report["where"] = str(error)
    finally:
        if meter in containers and "meter" not in report:
            try:
                docker(
                    "exec",
                    meter,
                    "python",
                    "-c",
                    "from pathlib import Path;Path('/tmp/finish').touch()",
                    check=False,
                )
                docker("wait", meter, timeout=15, check=False)
                report["meter"] = json.loads(
                    docker("logs", meter, check=False).stdout.strip().splitlines()[-1]
                )
            except Exception:
                pass
        ok = True
        for name in reversed(containers):
            if docker("container", "inspect", name, check=False).returncode == 0:
                ok &= docker("rm", "-f", name, check=False).returncode == 0
        for name in vols.values():
            ok &= docker("volume", "rm", name, check=False).returncode == 0
        report["cleanup_ok"] = ok
        report["passed"] &= ok
        report_path = out / "report.json"
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
        print(report_path, flush=True)
        print(json.dumps(report, ensure_ascii=False), flush=True)
    return int(not report["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
