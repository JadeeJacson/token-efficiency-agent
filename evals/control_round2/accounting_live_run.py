"""Single self-built trial, host scoring and guarded real-provider opt-in.

Run --offline-test to test the same container/data/ledger path without any API.
Live requires explicit operator options, typed secret, verified prices and caps.
"""

import argparse, base64, getpass, hashlib, json, os, re, secrets, subprocess, time, uuid
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from .accounting_integration import ROOT, OUT, docker, common
from .accounting_repo_run import load_fixture, digest, encode, ready
from .accounting_pack_adapter import PackPlan, save_snapshot, changed as changed_paths, shas

METER = "tea-r2:trial-meter"
CLIENT = "tea-r2:trial-contestant"
SYSTEMS = ("tea", "pi", "dsh", "mcode")


def args():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--offline-test", action="store_true")
    modes.add_argument("--live", action="store_true")
    parser.add_argument("--confirm-live", action="store_true")
    parser.add_argument("--kind", required=True, choices=("repo", "article", "slides"))
    parser.add_argument("--system", required=True, choices=SYSTEMS)
    parser.add_argument(
        "--arm",
        choices=("product-native",),
        default="product-native",
        help="Only product-native currently validated; strict tool-matching not claimed",
    )
    parser.add_argument("--endpoint")
    parser.add_argument("--model")
    parser.add_argument("--max-requests", type=int)
    parser.add_argument("--max-total-tokens", type=int)
    parser.add_argument("--max-cost")
    for key in ("input", "cached", "output"):
        parser.add_argument("--price-" + key)
    parser.add_argument("--trial-timeout", type=int, default=600)
    options = parser.parse_args()
    if options.kind == "slides" and options.system != "dsh":
        parser.error(
            "slides excluded: in this product-native configuration only DSH's binary capability passed"
        )
    if not 60 <= options.trial_timeout <= 3600:
        parser.error("trial-timeout must be 60..3600 seconds")
    if options.live:
        if not options.confirm_live:
            parser.error("--live requires --confirm-live (may incur API fees)")
        if not all(
            value is not None
            for value in (
                options.endpoint,
                options.model,
                options.max_requests,
                options.max_total_tokens,
                options.max_cost,
                options.price_input,
                options.price_cached,
                options.price_output,
            )
        ):
            parser.error(
                "live requires endpoint, expected response model, per-trial request/token/cost caps and all prices"
            )
        parsed_url = urlsplit(options.endpoint)
        if (
            parsed_url.scheme != "https"
            or not parsed_url.hostname
            or parsed_url.username
            or parsed_url.password
            or parsed_url.fragment
            or parsed_url.query
            or not parsed_url.path.endswith("/chat/completions")
        ):
            parser.error("endpoint must be a fixed HTTPS Chat Completions URL")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,126}", options.model):
            parser.error("unsupported model identifier")
    else:
        if options.confirm_live or any(
            value is not None
            for value in (
                options.endpoint,
                options.model,
                options.max_requests,
                options.max_total_tokens,
                options.max_cost,
                options.price_input,
                options.price_cached,
                options.price_output,
            )
        ):
            parser.error("offline-test does not accept endpoint, model, budget or pricing overrides")
        options.model = "tea-offline"
        options.max_requests = 60
        options.max_total_tokens = 1000000
        options.max_cost = "100"
        options.price_input = "8"
        options.price_cached = "2"
        options.price_output = "27"
    if not 1 <= options.max_requests <= 2000 or options.max_total_tokens < 130048:
        parser.error("invalid caps; full context+output reservation requires at least 130048 tokens")
    try:
        values = [
            Decimal(value)
            for value in (options.max_cost, options.price_input, options.price_cached, options.price_output)
        ]
        if any(not value.is_finite() or value < 0 for value in values) or values[0] <= 0:
            raise ValueError
        if options.live and not any(price > 0 for price in values[1:]):
            raise ValueError
    except Exception:
        parser.error(
            "prices/cost must be finite nonnegative decimals; live requires verified nonzero pricing"
        )
    return options


def validate_runtime(agent):
    """Guard the callable as well as the interactive CLI before Docker/key input."""
    if type(agent.live) is not bool or type(agent.confirm_live) is not bool:
        raise ValueError("explicit mode required")
    if agent.system not in SYSTEMS or agent.arm != "product-native":
        raise ValueError("unsupported system/arm")
    if agent.kind not in ("repo", "article", "slides", "pack"):
        raise ValueError("unsupported trial kind")
    if agent.kind == "slides" and agent.system != "dsh":
        raise ValueError("unsupported binary capability")
    if type(agent.trial_timeout) is not int or not 60 <= agent.trial_timeout <= 3600:
        raise ValueError("invalid trial timeout")
    if type(agent.max_requests) is not int or not 1 <= agent.max_requests <= 2000:
        raise ValueError("invalid request cap")
    if type(agent.max_total_tokens) is not int or agent.max_total_tokens < 130048:
        raise ValueError("insufficient full-context reservation")
    try:
        values = [
            Decimal(value)
            for value in (agent.max_cost, agent.price_input, agent.price_cached, agent.price_output)
        ]
    except Exception:
        raise ValueError("invalid costs") from None
    if any(not value.is_finite() or value < 0 for value in values) or values[0] <= 0:
        raise ValueError("invalid price/cost")
    if agent.live:
        if (
            agent.confirm_live is not True
            or not isinstance(agent.endpoint, str)
            or not any(price > 0 for price in values[1:])
        ):
            raise ValueError("live opt-in, endpoint, verified prices required")
        try:
            parsed_url = urlsplit(agent.endpoint)
            port = parsed_url.port
        except ValueError:
            raise ValueError("invalid endpoint") from None
        if (
            parsed_url.scheme != "https"
            or not parsed_url.hostname
            or parsed_url.username is not None
            or parsed_url.password is not None
            or parsed_url.fragment
            or parsed_url.query
            or not parsed_url.path.endswith("/chat/completions")
            or (port is not None and not 1 <= port <= 65535)
            or any(ord(character) <= 32 for character in agent.endpoint)
        ):
            raise ValueError("fixed HTTPS Chat Completions URL required")
        if not isinstance(agent.model, str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,126}", agent.model
        ):
            raise ValueError("invalid model")
    elif agent.confirm_live or agent.endpoint is not None or agent.model != "tea-offline":
        raise ValueError("offline mode cannot use live configuration")


def safe_snapshot(folder, snapshot, files, dirs):
    assert set(snapshot["files"]) == files and set(snapshot["dirs"]) == dirs
    folder.mkdir()
    for key, value in snapshot["files"].items():
        path = folder / key
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(base64.b64decode(value, validate=True))
    return {file: digest((folder / file).read_bytes()) for file in sorted(files)}


def run_trial(
    agent,
    *,
    case=None,
    grader=None,
    synthetic_fixture=None,
    secret_provider=None,
    quiet=False,
    trial_started=None,
):
    """Host callback receives (private case, zero-based turn index, artifact
    folder, before/after byte maps); return list of issues. Keep grader outside
    contestant and independently sandbox any private executable tests.
    """
    validate_runtime(agent)
    if secret_provider is not None and (not agent.live or not callable(secret_provider)):
        raise ValueError("trusted secret provider only for opted-in live trial")
    if agent.live and case is not None and synthetic_fixture is not None:
        raise ValueError("synthetic oracle never used in live mode")
    if (agent.kind == "pack") != (case is not None):
        raise ValueError("pack kind and private case must be provided together")
    if case is not None and any(turn.get("expected_reply") is not None for turn in case["turns"]):
        raise ValueError("expected_reply unsupported: normalized final reply not verified across CLIs")
    plan = PackPlan(case) if case is not None else None
    if plan is not None and not callable(grader):
        raise ValueError("external grader callback required")
    if plan is not None and not agent.live and synthetic_fixture not in ("repo", "article", "slides"):
        raise ValueError("offline pack smoke requires a known public demo oracle")
    fixture = load_fixture() if plan is None else None
    kind = "pack" if plan else agent.kind
    prompts = [turn[0] for turn in plan.public_turns] if plan else fixture.REQUESTS[agent.kind]
    rounds = len(prompts)
    tag = "tea-r2-trial-" + uuid.uuid4().hex
    out = OUT / "trials" / tag
    out.mkdir(parents=True, exist_ok=False)
    report = dict(
        mode="live" if agent.live else "offline-test",
        kind=kind,
        system=agent.system,
        arm=agent.arm,
        passed=False,
        manual_review=bool(plan) or agent.kind != "repo",
        tool_matching=False,
    )
    if plan:
        report["case_id"] = plan.case_id
    public = dict(
        kind=kind,
        system=agent.system,
        model=agent.model,
        max_requests=agent.max_requests,
        max_total_tokens=agent.max_total_tokens,
        max_cost=agent.max_cost,
        prices={key: getattr(agent, "price_" + key) for key in ("input", "cached", "output")},
        trial_timeout=agent.trial_timeout,
    )
    report["public_config"] = public
    report["source_sha256"] = {
        file_path.name: digest(file_path.read_bytes())
        for file_path in sorted((ROOT / "evals/control_round2").glob("accounting_*"))
        if file_path.is_file()
    }
    if agent.live:
        report["endpoint_sha256"] = digest(agent.endpoint.encode())
    socket_vol = tag + "-socket"
    journal_vol = tag + "-journal"
    containers = []
    vols = []
    proc = None
    meter = tag + "-meter"
    client = tag + "-client"
    logs = out / "meter-sanitized.log"
    start = time.monotonic()
    # Persist volume name before any real request, for crash recovery audit.
    report["journal_volume"] = journal_vol
    (out / "started.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    if trial_started is not None:
        trial_started(out, journal_vol)
    nonce = secrets.token_hex(32)
    try:
        for vol in (socket_vol, journal_vol):
            if docker("volume", "inspect", vol, check=False).returncode == 0:
                raise RuntimeError("volume collision")
            docker("volume", "create", vol)
            vols.append(vol)
        common_args = common(meter)
        if agent.live:
            common_args[common_args.index("--network") + 1] = "bridge"
        docker(
            "run",
            "-d",
            *common_args,
            "--mount",
            f"type=volume,source={socket_vol},target=/trialrelay",
            "--mount",
            f"type=volume,source={journal_vol},target=/journal",
            METER,
        )
        containers.append(meter)
        secret = (
            (secret_provider() if secret_provider else getpass.getpass("API key (not stored): "))
            if agent.live
            else None
        )
        if agent.live and (not isinstance(secret, str) or not secret or "\r" in secret or "\n" in secret):
            raise RuntimeError("invalid key")
        config = dict(
            public,
            nonce=nonce,
            mode=report["mode"],
            endpoint=agent.endpoint,
            key=secret,
            live_confirmed=agent.confirm_live,
            public_prompts=None if agent.live else prompts,
            synthetic_fixture=synthetic_fixture,
        )
        with logs.open("wb") as fp:
            proc = subprocess.Popen(
                ["docker", "exec", "-i", meter, "python", "/opt/accounting_live_meter.py"],
                cwd=ROOT,
                stdin=subprocess.PIPE,
                stdout=fp,
                stderr=subprocess.DEVNULL,
            )
            proc.stdin.write((json.dumps(config) + "\n").encode())
            proc.stdin.flush()
            proc.stdin.close()
        config["key"] = None
        secret = None
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if "READY" in logs.read_text("utf8", errors="replace").splitlines():
                break
            if proc.poll() is not None:
                raise RuntimeError("meter exited before ready")
            time.sleep(0.3)
        else:
            raise RuntimeError("meter readiness timeout")
        docker(
            "run",
            "-d",
            *common(client),
            "--mount",
            f"type=volume,source={socket_vol},target=/relay,readonly",
            "-e",
            f"RELAY_NONCE={nonce}",
            "-e",
            "TRIAL_PUBLIC_CONFIG=" + json.dumps(public),
            CLIENT,
        )
        containers.append(client)
        ready(client)
        report["rounds"] = []
        if plan:
            previous = None
            for number in range(rounds):
                before, payload = plan.prepare_round(number, out / f"before{number + 1}", previous)
                left = int(agent.trial_timeout - (time.monotonic() - start))
                if left <= 0:
                    raise RuntimeError("wall-time budget")
                process = subprocess.run(
                    [
                        "docker",
                        "exec",
                        "-i",
                        client,
                        "python",
                        "/opt/accounting_live_client.py",
                        "turn",
                        agent.system,
                        str(number),
                    ],
                    cwd=ROOT,
                    input=json.dumps(payload),
                    capture_output=True,
                    encoding="utf8",
                    errors="replace",
                    timeout=left,
                )
                try:
                    row = json.loads(process.stdout.strip().splitlines()[-1])
                except Exception:
                    row = dict(error="no result")
                result = dict(round=number + 1, exit_code=process.returncode)
                report["rounds"].append(result)
                if process.returncode or "files" not in row:
                    result["status"] = "cli_failed"
                    break
                snap = out / f"step{number + 1}"
                after = save_snapshot(snap, row)
                scope = changed_paths(before, after)
                issues = grader(case, number, snap, before, after)
                if not isinstance(issues, list) or any(type(issue) is not str for issue in issues):
                    raise ValueError("grader must return issue labels")
                result.update(
                    changed=sorted(scope),
                    write_scope=scope <= set(payload["allowed_paths"]),
                    issues=issues,
                    sha256=shas(after),
                )
                if issues or not result["write_scope"]:
                    result["status"] = "artifact_failed"
                    break
                result["status"] = "passed"
                previous = snap
        else:
            initial = out / "initial"
            fixture.init(agent.kind, initial)
            files = {
                file_path.relative_to(initial).as_posix()
                for file_path in initial.rglob("*")
                if file_path.is_file()
            }
            dirs = {
                file_path.relative_to(initial).as_posix()
                for file_path in initial.rglob("*")
                if file_path.is_dir()
            }
            allowed = {"src/settings.py", "deploy/site.env"} if agent.kind == "repo" else files
            before = {file: digest((initial / file).read_bytes()) for file in files}
            payload_files = encode(initial, files)
            prompt = fixture.REQUESTS[agent.kind][0]
            report["rounds"] = []
            for number in (0, 1):
                left = int(agent.trial_timeout - (time.monotonic() - start))
                if left <= 0:
                    raise RuntimeError("wall-time budget")
                process = subprocess.run(
                    [
                        "docker",
                        "exec",
                        "-i",
                        client,
                        "python",
                        "/opt/accounting_live_client.py",
                        "turn",
                        agent.system,
                        str(number),
                    ],
                    cwd=ROOT,
                    input=json.dumps(dict(prompt=prompt, files=payload_files)),
                    capture_output=True,
                    encoding="utf8",
                    errors="replace",
                    timeout=left,
                )
                try:
                    row = json.loads(process.stdout.strip().splitlines()[-1])
                except Exception:
                    row = dict(error="no result")
                result = dict(round=number + 1, exit_code=process.returncode)
                report["rounds"].append(result)
                if process.returncode or "files" not in row:
                    result["status"] = "cli_failed"
                    break
                # The final text is not required to include the word DONE.
                snap = out / f"step{number + 1}"
                after = safe_snapshot(snap, row, files, dirs)
                changed = {file for file in files if after[file] != before[file]}
                issues = fixture.check(agent.kind, snap, number + 1)
                result.update(
                    changed=sorted(changed), write_scope=changed <= allowed, issues=issues, sha256=after
                )
                if issues or not result["write_scope"]:
                    result["status"] = "artifact_failed"
                    break
                result["status"] = "passed"
                if number == 0:
                    # Keep round-one evidence immutable; only public advance
                    # bytes (if any) sent into existing contestant on round two.
                    advanced = out / "advanced"
                    advanced.mkdir()
                    for file in files:
                        path = advanced / file
                        path.parent.mkdir(exist_ok=True)
                        path.write_bytes((snap / file).read_bytes())
                    prompt = fixture.advance(agent.kind, advanced)
                    before = {file_path: digest((advanced / file_path).read_bytes()) for file_path in files}
                    changes = {file_path for file_path in files if before[file_path] != after[file_path]}
                    assert changes == ({"deploy/site.env"} if agent.kind == "repo" else set())
                    payload_files = encode(advanced, changes)
            report["artifact_pass"] = len(report["rounds"]) == 2 and all(
                turn["status"] == "passed" for turn in report["rounds"]
            )
        report["artifact_pass"] = len(report["rounds"]) == rounds and all(
            turn["status"] == "passed" for turn in report["rounds"]
        )
    except Exception as exc:
        report["error"] = type(exc).__name__
        # No exception text: process errors could include credentials/private data.
    finally:
        if meter in containers:
            try:
                docker(
                    "exec",
                    meter,
                    "python",
                    "-c",
                    "from pathlib import Path;Path('/tmp/finish').touch()",
                    check=False,
                )
                if proc is not None:
                    proc.wait(timeout=20)
                lines = logs.read_text("utf8").splitlines()
                if len(lines) > 1:
                    report["meter"] = json.loads(lines[-1])
                journal_process = docker(
                    "exec",
                    meter,
                    "python",
                    "-c",
                    "from pathlib import Path;print(Path('/journal/ledger.jsonl').read_text(),end='')",
                    check=False,
                )
                if journal_process.returncode == 0:
                    path = out / "journal.jsonl"
                    path.write_bytes(journal_process.stdout.replace("\r\n", "\n").encode())
                    report["journal_sha256"] = digest(path.read_bytes())
                    report["journal_archived_verified"] = (
                        report.get("meter", {}).get("audit", {}).get("journal_sha256")
                        == report["journal_sha256"]
                    )
            except Exception:
                pass
        ok = True
        for name in reversed(containers):
            if docker("container", "inspect", name, check=False).returncode == 0:
                ok &= docker("rm", "-f", name, check=False).returncode == 0
        for vol in vols:
            if vol == journal_vol and agent.live:
                # Never auto-delete a live paid journal, even on success.
                report["trusted_journal_volume_retained"] = True
                continue
            ok &= docker("volume", "rm", vol, check=False).returncode == 0
        report["cleanup_ok"] = ok
        report["passed"] = bool(
            report.get("artifact_pass")
            and report.get("journal_archived_verified")
            and report.get("meter", {}).get("strict_2048")
            and not report.get("meter", {}).get("stop_detected")
            and not report.get("meter", {}).get("audit", {}).get("requires_audit")
            and ok
        )
        process = out / "report.json"
        process.write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
        if not quiet:
            print(process)
            print(json.dumps(report, ensure_ascii=False))
    report["report_path"] = str(process)
    return report


def main():
    return int(not run_trial(args())["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
