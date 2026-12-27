"""Long-lived isolated repo contestant; accepts only public fixture bytes/prompts."""

import base64
import json
import os
from pathlib import Path
import sys
from http.server import ThreadingHTTPServer

import accounting_meter_client as base
import probe

KIND = os.environ["ARTIFACT_KIND"]
PATHS = ("story.md",) if KIND == "article" else ("brief.pptx",)
TARGETS = PATHS


def isolation():
    forbidden = [
        "/var/run/docker.sock",
        "/opt/tea/field-traces",
        "/opt/tea/eval-runs",
        "/opt/tea/.env",
        "/opt/tea/.git",
        "/opt/accounting_ledger.py",
        "/opt/accounting_repo_meter.py",
        "/opt/accounting_artifact_meter.py",
        "/journal",
        "/tmp/ledger.jsonl",
        "/opt/tea/docs",
        "/opt/tea/evals",
        "/opt/field_artifacts.py",
    ]
    return dict(
        nonroot=os.getuid() == 1000,
        only_loopback=set(os.listdir("/sys/class/net")) == {"lo"},
        root_readonly=bool(os.statvfs("/opt").f_flag & os.ST_RDONLY),
        relay_readonly=bool(os.statvfs("/relay").f_flag & os.ST_RDONLY),
        private_socket=sorted(os.listdir("/relay")) == ["model.sock"] and Path(base.SOCKET).is_socket(),
        no_grading_or_ledger=not any(Path(path).exists() for path in forbidden),
        no_credential_env=not any(
            any(
                secret_marker in key.upper()
                for secret_marker in ("API_KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")
            )
            for key in os.environ
        ),
    )


def serve():
    checks = isolation()
    assert all(checks.values()), checks
    assert (
        base.exchange(dict(model=probe.MODEL, messages=[dict(role="user", content="ping")]), "bad")[0] == 403
    )
    with ThreadingHTTPServer(("127.0.0.1", 18765), base.Handler) as srv:
        print("READY", flush=True)
        srv.serve_forever()


def checked_write(path, data, create):
    file_path = probe.ROOT / path
    assert file_path.resolve().is_relative_to(probe.ROOT.resolve()) and not file_path.is_symlink()
    if create:
        file_path.parent.mkdir(parents=True, exist_ok=True)
    else:
        assert file_path.is_file()
    file_path.write_bytes(base64.b64decode(data, validate=True))


def set_env():
    os.environ.update(
        TEA_MOCK_KEY="offline-only",
        PI_CODING_AGENT_DIR=str(probe.HOME / "pi"),
        DSH_HOME=str(probe.HOME / "dsh"),
        MINIMAX_DATA_DIR=str(probe.HOME / "mm"),
        NO_COLOR="1",
        CI="true",
        PI_SKIP_VERSION_CHECK="1",
    )


def snapshot():
    out = {}
    dirs = []
    for path in probe.ROOT.rglob("*"):
        assert not path.is_symlink()
        name = path.relative_to(probe.ROOT).as_posix()
        if path.is_dir():
            dirs.append(name)
            continue
        assert path.is_file() and path.stat().st_size <= 1024 * 1024
        out[name] = base64.b64encode(path.read_bytes()).decode()
        assert len(out) <= 16
    return dict(files=out, dirs=sorted(dirs))


def turn(system, turn_index, payload):
    prompt = payload["prompt"]
    assert isinstance(prompt, str) and len(prompt) < 4000
    files = payload["files"]
    if turn_index == 0:
        assert set(files) == set(PATHS)
        probe.ROOT.mkdir()
        probe.HOME.mkdir()
        for key, value in files.items():
            checked_write(key, value, True)
        base.configured_prepare(system)
    else:
        assert not files
        set_env()
    if system == "tea":
        run = probe.run

        def repo_run(*cmd):
            cmd = list(cmd)
            pos = cmd.index("--allow-write")
            assert cmd[pos + 1] == "result.txt"
            cmd[pos : pos + 2] = ["--allow-write", TARGETS[0]]
            pos = cmd.index("--max-requests")
            cmd[pos + 1] = "16"
            if turn_index == 1:
                cmd.extend(["--max-tokens", "2048"])
            return run(*cmd)

        probe.run = repo_run
    probe.PROMPTS = [prompt, prompt]
    raw = probe.launch(system, turn_index)
    result = snapshot()
    result["terminal_done"] = "DONE" in raw
    result["unsupported_marker"] = "BINARY_UNSUPPORTED" in raw
    result["failed_marker"] = "BINARY_EDIT_FAILED" in raw
    return result


if __name__ == "__main__":
    if sys.argv[1] == "serve":
        serve()
    else:
        try:
            turn_result = turn(sys.argv[2], int(sys.argv[3]), json.load(sys.stdin))
            print(json.dumps(turn_result), flush=True)
        except Exception as exc:
            print(json.dumps(dict(error=type(exc).__name__)), flush=True)
            raise SystemExit(1)
