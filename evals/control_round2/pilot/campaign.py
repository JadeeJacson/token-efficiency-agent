"""Four-CLI Selfset pilot. Setup and checks never contact a model provider."""
import argparse
import getpass
import json
import os
import re
import sys
import warnings
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

from . import CASES, load
from .native import Native, precheck, grade_test, OPERATION_FIELDS, TEA_FLAGS
from .runtime import WORK, Runtime, environment, install, sha

BATCH = WORK / "runs/campaigns/pilot"
ENVIRONMENT = WORK / "environment.json"
RECEIPT = WORK / "preflight.json"
ENDPOINT = "https://maas.qianwenaiapi.com/compatible-mode/v1/chat/completions"
EXPORTS = ("coverage.json", "trials.csv", "summary.csv", "pairs.csv", "cache.csv",
           "requests.csv", "issues.csv", "rounds.csv", "usage.csv", "versions.json")


def write(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", "utf8")
    temp.replace(path)


def batch_path(rt):
    key = rt.plan.get("selection_sha256")
    prefix = "tea-only-" if getattr(rt, "tea_only", False) else "dev-"
    return BATCH.with_name(prefix + key) if key else BATCH


def receipt_path(rt):
    key = rt.plan.get("selection_sha256")
    prefix = "tea-only-preflight-" if getattr(rt, "tea_only", False) else "preflight-"
    return WORK / (prefix + key + ".json") if key else RECEIPT


def config(budget, plan=None):
    requests, tokens = 960, 24000000
    if plan and plan.get("selection_sha256"):
        requests = plan["planned_trials"] * 80
        tokens = sum(len(r["system_order"]) * (3600000 if r["group"].startswith("context_")
                     else 1200000) for r in plan["cases"])
    return SimpleNamespace(endpoint=ENDPOINT, model="qwen3.8-flash", reasoning_effort="low",
                           confirm_live=True, max_output_tokens=12288, max_requests=80,
                           trial_timeout=1200, max_cost="1", price_input="0.8", price_cached="0.1",
                           price_output="2.7", max_total_tokens=1200000, context_total_tokens=3600000,
                           global_max_cost=str(budget), global_max_requests=requests,
                           global_max_total_tokens=tokens)


def check(rt, env):
    if receipt_path(rt).exists():
        write(receipt_path(rt), dict(environment=env, capabilities={}))
    checks = {}
    for cid in rt.cases:
        result = rt.core.selftest(rt.cases[cid], test_runner=lambda files, script:
                                  grade_test(rt.core, files, script))
        print(cid, "reference turns", len(result["turns"]), "negatives rejected",
              sum(t["negatives"] for t in result["turns"]), flush=True)
    for system in rt.systems:
        print("Offline native probe", system, flush=True)
        checks[system] = rt.audit.capability(system, 12288)
        if not checks[system]["ok"]:
            raise ValueError(f"Offline probe failed: {checks[system]}")
    write(receipt_path(rt), dict(environment=env, capabilities=checks))
    print("Offline probes passed. No provider requests.")


def schedule(plan):
    return [(row["id"], system) for row in plan["cases"] for system in row["system_order"]]


def read_journal(path, header):
    if not path.exists():
        return []
    raw = path.read_bytes()
    if not raw.endswith(b"\n"):
        raise ValueError("Truncated journal. Audit before continuing.")
    events = [json.loads(line) for line in raw.splitlines()]
    if events[0] != header:
        raise ValueError("Frozen run config changed. Do not resume with different inputs.")
    return events[1:]


def account(rt, row, quota):
    # A complete report may have been written just before host interruption.
    folder = WORK / "runs/trials" / row["trial"]
    report = folder / "report.json"
    if not report.is_file():
        raise ValueError(f"Unfinished trial {folder.name}. Audit its private journal.jsonl. No replay.")
    raw = report.read_bytes()
    data = json.loads(raw)
    journal = (folder / "journal.jsonl").read_bytes()
    if (data["case_id"] != row["case"] or data["system"] != row["system"]
            or data["journal_sha256"] != sha(journal)
            or data["meter"]["audit"]["journal_sha256"] != sha(journal)):
        raise ValueError("Report or ledger mismatch")
    audit = rt.native.meter.inspect_journal(folder / "journal.jsonl")
    if (data["mode"] != "live" or audit != data["meter"]["audit"] or audit["requires_audit"]
            or audit["unresolved"] or audit["settled"] != audit["requests"]):
        raise ValueError("Unsettled billing. Check the private journal before continuing.")
    usage = audit["requests"], audit["known_tokens"], Decimal(audit["known_amount"])
    if any(v > cap for v, cap in zip(usage, quota)):
        raise ValueError("Trial exceeded reservation")
    meter = data["meter"]
    if (not usage[0] or data.get("error") or not data.get("cleanup_ok")
            or meter.get("reservation_exceeded") or not meter.get("strict_output_cap")
            or meter.get("configured_output_cap") != 12288):
        raise ValueError(f"Infrastructure or accounting failure in {folder.name}. Audit before continuing.")
    record = dict(row, event="settled", usage=list(map(str, usage)), passed=bool(data["passed"]),
                  report_path=f'{folder.name}/report.json', report_sha256=sha(raw))
    return record, data, [json.loads(line) for line in journal.splitlines()]


def export(rt, header, completed, status):
    # Use a fresh directory so stale CSVs never enter the allowlisted ZIP.
    with TemporaryDirectory(dir=batch_path(rt).parent) as temp:
        dest = Path(temp)
        journal = dest / "campaign.jsonl"
        rounds, usage = [], []
        rt.host.journal_write(journal, header)
        for row, report, events in completed:
            rt.host.journal_write(journal, dict(row, event="pending"))
            rt.host.journal_write(journal, row)
            key = dict(case=row["case"], system=row["system"])
            for t in report["rounds"]:
                counts = {k: t.get("operations", {}).get(k) for k in OPERATION_FIELDS} if rt.tea_only else {}
                rounds.append(dict(**key, **counts, turn=t["round"], status=t["status"], client_ms=t["client_ms"],
                                   write_scope=t.get("write_scope"), issues="|".join(
                                       i.split(":")[0] for i in t.get("issues", []))))
            kinds = {e["seq"]: e["kind"] for e in events if e["event"] == "pending"}
            for e in events:
                if e["event"] == "settled":
                    usage.append(dict(**key, seq=e["seq"], kind=kinds[e["seq"]], **e["usage"],
                                      amount=e["amount"], ms=e["ms"]))
        if status == "audit_required":
            rt.host.journal_write(journal, dict(event="pending"))
        rt.host.journal_write(journal, dict(event="stop", status=status))
        rt.summary.summarize(dest)
        rt.summary.save(dest, "rounds.csv", rounds)
        rt.summary.save(dest, "usage.csv", usage)
        write(dest / "versions.json", {k: header[k] for k in
              ("environment", "model", "prices", "reasoning_effort", "max_output_tokens", "plan")})
        with ZipFile(dest / "results.zip", "w", ZIP_DEFLATED) as z:
            for name in EXPORTS:
                if (dest / name).exists():
                    z.write(dest / name, name)
                    (dest / name).replace(batch_path(rt) / name)
        (dest / "results.zip").replace(batch_path(rt) / "results.zip")
    print(batch_path(rt) / "results.zip")


def key_input():
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        value = os.environ.pop("TEA_PILOT_API_KEY", "") or getpass.getpass("Qwen API key: ")
    if not value.strip() or "\n" in value or "\r" in value:
        raise ValueError("Missing or invalid API key")
    return value


def campaign(rt, header, budget, *, report_only=False, stop_after=None):
    batch_path(rt).mkdir(parents=True, exist_ok=True)
    journal = batch_path(rt) / "campaign.jsonl"
    events = read_journal(journal, header)
    if not journal.exists():
        if report_only:
            raise ValueError("No live campaign")
        rt.host.journal_write(journal, header)
    a = config(budget, rt.plan)
    queue = schedule(rt.plan)
    completed, spent, key = [], Decimal(0), None
    for index, (cid, system) in enumerate(queue):
        local = rt.host.for_group(a, rt.cases[cid]["group"])
        quota, _ = rt.host.limits(local)
        ident = dict(case=cid, system=system)
        if events:
            started = events.pop(0)
            if (started.get("event") != "started" or any(started[k] != v for k, v in ident.items())
                    or not re.fullmatch(r"tea-r2-trial-[0-9a-f]{32}", started["trial"])):
                raise ValueError("Journal order changed")
        else:
            if report_only or (stop_after and list(rt.cases).index(cid) > list(rt.cases).index(stop_after)):
                break
            width = len(rt.plan["cases"][0]["system_order"])
            remaining = width - index % width
            if spent + remaining * quota[2] > budget:
                print("Insufficient group reservation. Spent", spent, "need", remaining * quota[2])
                break
            key = key or key_input()
            print(f"[{index+1}/{len(queue)}] {cid} {system}  settled CNY {spent}", flush=True)

            def begin(path):
                nonlocal started
                started = dict(event="started", **ident, trial=path.name,
                               budget=str(budget), reservation=list(map(str, quota)))
                rt.host.journal_write(journal, started)

            rt.native.trial(rt.host.trial_config(local, system), case=rt.cases[cid],
                            grader=rt.native.grade, secret_provider=lambda: key,
                            quiet=True, trial_started=begin)
        try:
            record, report, bills = account(rt, started, quota)
        except (KeyError, ValueError, OSError):
            export(rt, header, completed, "audit_required")
            raise
        if events:
            if events.pop(0) != record:
                raise ValueError("Stored settlement changed")
        elif not report_only:
            rt.host.journal_write(journal, record)
        completed.append((record, report, bills))
        spent += Decimal(record["usage"][2])
        if (any(t["status"] == "cli_failed" and t.get("client_reason") not in ("requests", "tokens", "cny")
                for t in report["rounds"]) and not any(e.get("reason") == "budget" for e in bills)
                or any(e["event"] == "stop" and e.get("reason") != "budget" for e in bills)):
            export(rt, header, completed, "infrastructure_stop")
            raise ValueError("CLI or provider failure. Review the last report before further runs.")
    if events:
        raise ValueError("Unexpected trailing journal events")
    print("Settled", len(completed), "of", len(queue), "CNY", spent)
    export(rt, header, completed, "complete" if len(completed) == len(queue) else "paused")


def main():
    if not __debug__:
        raise ValueError("The isolated runner requires Python without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "setup", "check", "live", "report"), nargs="?", default="plan")
    parser.add_argument("--pack", type=Path, help="Original cloud handoff ZIP, outside the checkout")
    parser.add_argument("--selection", type=Path, help="Host-only Dev selection JSON; requires --pack")
    parser.add_argument("--tea-only", action="store_true", help="Run the efficient TEA candidate alone on a frozen selection")
    parser.add_argument("--budget", type=Decimal, help="Campaign CNY cap, including already settled trials")
    parser.add_argument("--confirm-live", action="store_true")
    parser.add_argument("--stop-after", help="Pause after this case")
    args = parser.parse_args()
    selection = None
    if args.selection:
        if not args.pack:
            parser.error("--selection requires --pack")
        selection = json.loads(args.selection.read_bytes())
        if not isinstance(selection, dict) or not selection.get("cases"):
            parser.error("Invalid Dev selection")
    ids = list(CASES) if selection is None else [c["id"] for c in selection["cases"]]
    if args.tea_only and (selection is None or len(ids) < 4):
        parser.error("--tea-only requires a frozen selection of at least four cases (release budget floor)")
    max_cost = len(ids) if args.tea_only else 4 * len(ids)
    if args.stop_after and args.stop_after not in ids:
        parser.error("Unknown stop case")
    if args.action == "live":
        if not args.confirm_live or args.budget is None or not args.budget.is_finite() or not 4 <= args.budget <= max_cost:
            parser.error(f"Live mode requires --confirm-live and --budget 4..{max_cost} CNY")
    elif args.confirm_live or args.budget is not None or args.stop_after:
        parser.error("Run options are only available in live mode")
    if args.action == "plan" and selection is None:
        for cid in CASES:
            print(cid, len(load(cid).public_turns), "turns")
        print("12 trials, 44 turns max. qwen3.8-flash low. CNY 1 per trial, reserve 4 per case.")
        return
    if not args.pack:
        parser.error("--pack is required")
    if not sys.platform.startswith("linux"):
        parser.error("Use a non-root Linux x86_64 sandbox with Bubblewrap")
    import fcntl
    os.umask(0o077)
    WORK.mkdir(parents=True, exist_ok=True)
    with (WORK / "lock").open("a") as lock, TemporaryDirectory(dir=WORK) as temp:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rt = Runtime(args.pack, Path(temp), selection, tea_only=args.tea_only)
        if selection is None:
            for cid in CASES:
                load(cid)
        if rt.tea_only:
            # The frozen release checks the highest per-trial reservation against
            # global caps. Reject incompatible selections before any paid trial.
            cfg = config(args.budget or max_cost, rt.plan)
            for group in {r["group"] for r in rt.plan["cases"]}:
                rt.host.limits(rt.host.for_group(cfg, group))
        if args.action == "plan":
            cfg = config(max_cost, rt.plan)
            print(json.dumps(dict(plan=rt.plan, rounds=sum(r["rounds"] * len(r["system_order"])
                             for r in rt.plan["cases"]), requests=cfg.global_max_requests,
                             tokens=cfg.global_max_total_tokens, cny=max_cost), indent=2))
            return
        if args.action != "report":
            precheck()
        if args.action == "setup" and not (batch_path(rt) / "campaign.jsonl").exists():
            if not ENVIRONMENT.exists():
                install()
            write(ENVIRONMENT, environment())
        if not ENVIRONMENT.is_file():
            parser.error("Run setup first")
        env = json.loads(ENVIRONMENT.read_bytes())
        rt.native = Native(rt)
        if args.action != "report" and env != environment():
            raise ValueError("Installation changed. Use the original checkout for this campaign.")
        if rt.tea_only:
            env["tea_flags"] = TEA_FLAGS
        if args.action == "setup":
            print("Installed", env)
            return
        if args.action == "check":
            check(rt, env)
            return
        if not receipt_path(rt).exists():
            parser.error("Run check before starting a campaign")
        receipt = json.loads(receipt_path(rt).read_bytes())
        capabilities = receipt["capabilities"]
        if receipt["environment"] != env or not all(capabilities.get(s, {}).get("ok") for s in rt.systems):
            raise ValueError("Missing or mismatched probes")
        cfg = config(args.budget, rt.plan)
        header = dict(event="header", environment=env, plan=rt.plan,
                      capabilities={s: {"delete": capabilities[s]["delete"]} for s in rt.systems},
                      private_pack_sha256=rt.freeze["pack_sha256"], endpoint_sha256=sha(ENDPOINT.encode()),
                      model=cfg.model, reasoning_effort=cfg.reasoning_effort, max_output_tokens=cfg.max_output_tokens,
                      prices={k: getattr(cfg, "price_" + k) for k in ("input", "cached", "output")})
        campaign(rt, header, args.budget or Decimal(max_cost), report_only=args.action == "report",
                 stop_after=args.stop_after)


if __name__ == "__main__":
    main()
