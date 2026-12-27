"""Guarded selfset campaign launcher. Default plan: no API, no Docker, no answers."""

import argparse
from collections import Counter
from decimal import Decimal
import getpass
import hashlib
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace
import uuid

from .accounting_live_run import run_trial, validate_runtime, SYSTEMS
from .accounting_pack_adapter import PackPlan
from .selfset_core import PRIVATE, ROOT, GROUPS, validate_case, grade, digest, load_batch, isolated_tests

OUT = ROOT / "eval-runs/local/cc-r2-selfset/campaigns"
PINNED_IMAGES = {
    "tea-r2:probe": "sha256:41da312daff24c404eccf8d01bfd820a54ca9716e4987014113b9f18e8a2712b",
    "tea-r2:trial-meter": "sha256:292c02277a64f12468bceb9fd5b475b4b1896b147625ebcb6e33813abb83edf2",
    "tea-r2:trial-contestant": "sha256:a187224ad6bb2e40722232f36c84321f3bcb50606a27ee19d4f5be7905245e5d",
}


def verify_images():
    for tag, want in PINNED_IMAGES.items():
        process = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", tag],
            capture_output=True,
            text=True,
            timeout=20,
        )
        if process.returncode or process.stdout.strip() != want:
            raise ValueError("validated image changed")


def load_cases(split):
    cases = []
    seen = set()
    for source in sorted(PRIVATE.glob(split + "-*.json")):
        if source.is_symlink() or source.stat().st_size > 32 * 1024 * 1024:
            raise ValueError("invalid private batch")
        batch = load_batch(source)  # also expands deterministic evidence before hash and projection
        for case in batch:
            if case["split"] != split or case["id"] in seen:
                raise ValueError("split or duplicate case ID")
            seen.add(case["id"])
            cases.append(case)
    return cases


def eligibility(case):
    if any(turn.get("expected_reply") is not None for turn in case["turns"]):
        return "unsupported_final_reply"
    if any(value is None for turn in case["turns"] for value in turn["external_changes_before"].values()):
        return "unsupported_external_deletion"
    try:
        PackPlan(case)
    except ValueError:
        return "unsupported_public_transport"
    return "ready"


def build_plan(cases, split):
    groups = Counter(case["group"] for case in cases)
    target = 4 if split == "dev" else 12
    complete = all(groups[group] == target for group in GROUPS) and len(cases) == 4 * target
    rows = []
    # Rotate the first and every subsequent position evenly within each group.
    for group in sorted(GROUPS):
        for index, case in enumerate(
            sorted(
                (case_data for case_data in cases if case_data["group"] == group),
                key=lambda case_record: case_record["id"],
            )
        ):
            order = SYSTEMS[index % 4 :] + SYSTEMS[: index % 4]
            rows.append(
                dict(
                    id=case["id"],
                    group=group,
                    tier=case["tier"],
                    rounds=len(case["turns"]),
                    status=eligibility(case),
                    system_order=list(order),
                )
            )
    return dict(
        split=split,
        complete=complete,
        groups=dict(sorted(groups.items())),
        cases=rows,
        ready=sum(row["status"] == "ready" for row in rows),
        planned_trials=4 * sum(row["status"] == "ready" for row in rows),
        mode="plan",
        tool_matching=False,
        real_api_calls=0,
    )


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    run_modes = parser.add_mutually_exclusive_group()
    run_modes.add_argument("--list", action="store_true")
    run_modes.add_argument("--plan", action="store_true")
    run_modes.add_argument("--live", action="store_true")
    parser.add_argument("--split", choices=("dev", "holdout"), default="dev")
    parser.add_argument("--confirm-live", action="store_true")
    parser.add_argument("--confirm-holdout", action="store_true")
    parser.add_argument("--endpoint")
    parser.add_argument("--model")
    parser.add_argument("--trial-timeout", type=int, default=600)
    for name in ("max-requests", "max-total-tokens", "global-max-requests", "global-max-total-tokens"):
        parser.add_argument("--" + name, type=int)
    for name in ("max-cost", "global-max-cost", "price-input", "price-cached", "price-output"):
        parser.add_argument("--" + name)
    return parser.parse_args()


def trial_config(agent, system):
    return SimpleNamespace(
        live=True,
        confirm_live=agent.confirm_live,
        endpoint=agent.endpoint,
        model=agent.model,
        system=system,
        kind="pack",
        arm="product-native",
        trial_timeout=agent.trial_timeout,
        max_requests=agent.max_requests,
        max_total_tokens=agent.max_total_tokens,
        max_cost=agent.max_cost,
        price_input=agent.price_input,
        price_cached=agent.price_cached,
        price_output=agent.price_output,
    )


def limits(args):
    # All dollars/monetary units are exact decimal; fixed equal per-trial quota.
    validate_runtime(trial_config(args, SYSTEMS[0]))
    request_limit, token_limit = args.global_max_requests, args.global_max_total_tokens
    if (
        type(request_limit) is not int
        or type(token_limit) is not int
        or request_limit <= 0
        or token_limit <= 0
    ):
        raise ValueError("global request/token caps required")
    try:
        cost_limit = Decimal(args.global_max_cost)
    except Exception:
        raise ValueError("global cost cap required") from None
    if not cost_limit.is_finite() or cost_limit <= 0:
        raise ValueError("invalid global cost cap")
    local = (args.max_requests, args.max_total_tokens, Decimal(args.max_cost))
    glob = (request_limit, token_limit, cost_limit)
    if not all(global_cap >= 4 * trial_cap for global_cap, trial_cap in zip(glob, local)):
        raise ValueError("global cap must reserve four equal trial quotas")
    return local, glob


def ready_for_case(used, local, glob):
    return all(
        used_amount + 4 * trial_cap <= global_cap
        for used_amount, trial_cap, global_cap in zip(used, local, glob)
    )


def settle(report, local):
    # Fail closed on missing evidence, unresolved or excess usage. No automatic replay.
    audit = report.get("meter", {}).get("audit", {})
    if (
        report.get("mode") != "live"
        or not report.get("journal_archived_verified")
        or not report.get("trusted_journal_volume_retained")
        or audit.get("requires_audit") is not False
        or audit.get("unresolved") != []
        or audit.get("settled") != audit.get("requests")
    ):
        raise ValueError("unverified ledger")
    request_count, token_count = audit.get("requests"), audit.get("known_tokens")
    if type(request_count) is not int or type(token_count) is not int or request_count < 0 or token_count < 0:
        raise ValueError("invalid known usage")
    try:
        known_cost = Decimal(audit["known_amount"])
    except Exception:
        raise ValueError("invalid known cost") from None
    if (
        not known_cost.is_finite()
        or known_cost < 0
        or any(value > cap for value, cap in zip((request_count, token_count, known_cost), local))
    ):
        raise ValueError("usage exceeds reservation")
    return request_count, token_count, known_cost


def grade_case(case, index, snapshot, before, after):
    # No text-mode reads, hence CRLF unchanged; binary is outside this arm.
    try:
        before_files = {key: value.decode("utf8", "strict") for key, value in before.items()}
        after_files = {key: value.decode("utf8", "strict") for key, value in after.items()}
    except UnicodeDecodeError:
        return ["non_utf8_artifact"]
    return grade(
        case["turns"][index],
        before_files,
        after_files,
        reply="",
        test_runner=lambda files, script: isolated_tests(files, script, image=PINNED_IMAGES["tea-r2:probe"]),
    )


def journal_write(path, row):
    with path.open("a", encoding="utf8", newline="\n") as stream:
        stream.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def require_freeze(cases, split):
    # Freeze manifest is private grading-side metadata; it proves the exact
    # expanded pack matched a locally verified reference/negative checkpoint.
    path = PRIVATE / ("freeze-" + split + ".json")
    if not path.is_file() or path.is_symlink():
        raise ValueError("missing verified private freeze manifest")
    record = json.loads(path.read_bytes())
    identities = sorted(cases, key=lambda case: case["id"])
    if (
        record.get("split") != split
        or record.get("case_count") != len(cases)
        or record.get("pack_sha256") != digest(identities)
        or record.get("verified_reference_cases") != len(cases)
        or record.get("grading_core_sha256")
        != hashlib.sha256((ROOT / "evals/control_round2/selfset_core.py").read_bytes()).hexdigest()
        or record.get("verified_image_ids") != PINNED_IMAGES
        or record.get("mode") != "isolated_reference_and_negative_checks"
    ):
        raise ValueError("private pack or grader differs from verified freeze")
    return record


def campaign(agent, cases, plan):
    if not agent.live or agent.confirm_live is not True:
        raise ValueError("explicit live confirmation required")
    if agent.split == "holdout" and agent.confirm_holdout is not True:
        raise ValueError("explicit holdout confirmation required")
    if not plan["complete"]:
        raise ValueError("complete balanced case split required")
    require_freeze(cases, agent.split)
    verify_images()
    local, glob = limits(agent)
    by_id = {case["id"]: case for case in cases}
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / ("tea-selfset-" + uuid.uuid4().hex)
    lock = OUT / "active-or-audit-required.lock"
    # Exclusive campaign lock. A crash or unresolved billing leaves the lock
    # intentionally in place; only a human audit can clear it.
    with lock.open("x", encoding="utf8") as stream:
        stream.write(str(out) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    out.mkdir(exist_ok=False)
    journal = out / "campaign.jsonl"
    used = (0, 0, Decimal(0))
    status = "complete"
    append_journal = lambda row: journal_write(journal, row)
    # Fixed global caps, independent of endpoint-specific account balance.
    append_journal(
        dict(
            event="header",
            split=agent.split,
            plan=plan,
            local=list(map(str, local)),
            global_caps=list(map(str, glob)),
            private_pack_sha256=digest(sorted(cases, key=lambda case: case["id"])),
            model=agent.model,
            endpoint_sha256=hashlib.sha256(agent.endpoint.encode()).hexdigest(),
            prices={field: getattr(agent, "price_" + field) for field in ("input", "cached", "output")},
            tool_matching=False,
            images=PINNED_IMAGES,
        )
    )
    print("Campaign journal:", journal)
    key = getpass.getpass("API key (in-memory, not stored): ")
    if not key or "\r" in key or "\n" in key:
        append_journal(dict(event="stop", status="invalid_key"))
        lock.unlink()
        return 2
    try:
        for row in plan["cases"]:
            if row["status"] != "ready":
                append_journal(dict(event="unsupported", case=row["id"], status=row["status"]))
                continue
            if not ready_for_case(used, local, glob):
                status = "global_budget_stop"
                break
            for system in row["system_order"]:
                ident = dict(case=row["id"], system=system)
                verify_images()
                append_journal(dict(event="pending", **ident, reservation=list(map(str, local))))

                def started(path, volume):
                    append_journal(
                        dict(
                            event="trial_started",
                            **ident,
                            report_path=str(path / "report.json"),
                            journal_volume=volume,
                        )
                    )

                try:
                    report = run_trial(
                        trial_config(agent, system),
                        case=by_id[row["id"]],
                        grader=grade_case,
                        secret_provider=lambda: key,
                        quiet=True,
                        trial_started=started,
                    )
                    spent = settle(report, local)
                    used = tuple(used_amount + value for used_amount, value in zip(used, spent))
                    append_journal(
                        dict(
                            event="settled",
                            **ident,
                            report_path=report["report_path"],
                            usage=list(map(str, spent)),
                            global_used=list(map(str, used)),
                            artifact_pass=bool(report.get("artifact_pass")),
                            passed=bool(report.get("passed")),
                        )
                    )
                    print(row["id"], system, "pass" if report.get("passed") else "not_passed")
                    if (
                        spent[0] == 0
                        or report.get("error")
                        or not report.get("cleanup_ok")
                        or not report.get("meter", {}).get("strict_2048")
                    ):
                        status = "infrastructure_stop"
                        break
                except Exception as exc:
                    # Preserve pending reservation and path; no next request/no automatic resume.
                    append_journal(dict(event="audit_required", **ident, error=type(exc).__name__))
                    status = "audit_required"
                    break
            if status != "complete":
                break
    finally:
        key = None
    append_journal(dict(event="stop", status=status, known_used=list(map(str, used)), resume_allowed=False))
    if status != "audit_required":
        lock.unlink()
    print("Status:", status)
    return 0 if status == "complete" else 2


def main():
    args = arguments()
    try:
        if not args.live and (
            args.confirm_live
            or args.confirm_holdout
            or any(
                getattr(args, key) is not None
                for key in (
                    "endpoint",
                    "model",
                    "max_requests",
                    "max_total_tokens",
                    "max_cost",
                    "global_max_requests",
                    "global_max_total_tokens",
                    "global_max_cost",
                    "price_input",
                    "price_cached",
                    "price_output",
                )
            )
        ):
            raise ValueError("plan/list cannot accept live configuration")
        if args.live:
            if not args.confirm_live or (args.split == "holdout" and not args.confirm_holdout):
                raise ValueError("explicit confirmation required")
            limits(args)
        cases = load_cases(args.split)
        plan = build_plan(cases, args.split)
        if args.live:
            return campaign(args, cases, plan)
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return 0
    except (ValueError, TypeError, KeyError, OSError) as exc:
        # Avoid propagating private validation details.
        print("Preflight rejected:", type(exc).__name__)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
