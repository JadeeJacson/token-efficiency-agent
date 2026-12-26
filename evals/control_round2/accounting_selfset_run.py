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

OUT=ROOT/"eval-runs/local/cc-r2-selfset/campaigns"
PINNED_IMAGES={'tea-r2:probe': 'sha256:41da312daff24c404eccf8d01bfd820a54ca9716e4987014113b9f18e8a2712b', 'tea-r2:trial-meter': 'sha256:292c02277a64f12468bceb9fd5b475b4b1896b147625ebcb6e33813abb83edf2', 'tea-r2:trial-contestant': 'sha256:a187224ad6bb2e40722232f36c84321f3bcb50606a27ee19d4f5be7905245e5d'}

def verify_images():
    for tag,want in PINNED_IMAGES.items():
        r=subprocess.run(['docker','image','inspect','--format','{{.Id}}',tag],capture_output=True,text=True,timeout=20)
        if r.returncode or r.stdout.strip()!=want: raise ValueError('validated image changed')


def load_cases(split):
    cases=[]
    seen=set()
    for source in sorted(PRIVATE.glob(split+"-*.json")):
        if source.is_symlink() or source.stat().st_size>32*1024*1024:
            raise ValueError("invalid private batch")
        batch=load_batch(source)  # also expands deterministic evidence before hash and projection
        for case in batch:
            if case["split"]!=split or case["id"] in seen:raise ValueError("split or duplicate case ID")
            seen.add(case["id"]);cases.append(case)
    return cases

def eligibility(case):
    if any(t.get("expected_reply") is not None for t in case["turns"]):
        return "unsupported_final_reply"
    if any(v is None for t in case["turns"] for v in t["external_changes_before"].values()):
        return "unsupported_external_deletion"
    try:PackPlan(case)
    except ValueError:return "unsupported_public_transport"
    return "ready"

def build_plan(cases,split):
    groups=Counter(c["group"] for c in cases)
    target=4 if split=="dev" else 12
    complete=all(groups[g]==target for g in GROUPS) and len(cases)==4*target
    rows=[]
    # Rotate the first and every subsequent position evenly within each group.
    for g in sorted(GROUPS):
        for n,c in enumerate(sorted((c for c in cases if c["group"]==g),key=lambda c:c["id"])):
            order=SYSTEMS[n%4:]+SYSTEMS[:n%4]
            rows.append(dict(id=c["id"],group=g,tier=c["tier"],rounds=len(c["turns"]),
                             status=eligibility(c),system_order=list(order)))
    return dict(split=split,complete=complete,groups=dict(sorted(groups.items())),
                cases=rows,ready=sum(x["status"]=="ready" for x in rows),
                planned_trials=4*sum(x["status"]=="ready" for x in rows),
                mode="plan",tool_matching=False,real_api_calls=0)

def arguments():
    p=argparse.ArgumentParser(description=__doc__)
    m=p.add_mutually_exclusive_group()
    m.add_argument("--list",action="store_true");m.add_argument("--plan",action="store_true")
    m.add_argument("--live",action="store_true")
    p.add_argument("--split",choices=("dev","holdout"),default="dev")
    p.add_argument("--confirm-live",action="store_true")
    p.add_argument("--confirm-holdout",action="store_true")
    p.add_argument("--endpoint");p.add_argument("--model")
    p.add_argument("--trial-timeout",type=int,default=600)
    for name in ("max-requests","max-total-tokens","global-max-requests","global-max-total-tokens"):
        p.add_argument("--"+name,type=int)
    for name in ("max-cost","global-max-cost","price-input","price-cached","price-output"):
        p.add_argument("--"+name)
    return p.parse_args()

def trial_config(a,system):
    return SimpleNamespace(live=True,confirm_live=a.confirm_live,endpoint=a.endpoint,
        model=a.model,system=system,kind="pack",arm="product-native",trial_timeout=a.trial_timeout,
        max_requests=a.max_requests,max_total_tokens=a.max_total_tokens,max_cost=a.max_cost,
        price_input=a.price_input,price_cached=a.price_cached,price_output=a.price_output)

def limits(a):
    # All dollars/monetary units are exact decimal; fixed equal per-trial quota.
    validate_runtime(trial_config(a,SYSTEMS[0]))
    r,t=a.global_max_requests,a.global_max_total_tokens
    if type(r) is not int or type(t) is not int or r<=0 or t<=0:raise ValueError("global request/token caps required")
    try:c=Decimal(a.global_max_cost)
    except Exception:raise ValueError("global cost cap required") from None
    if not c.is_finite() or c<=0:raise ValueError("invalid global cost cap")
    local=(a.max_requests,a.max_total_tokens,Decimal(a.max_cost));glob=(r,t,c)
    if not all(g>=4*l for g,l in zip(glob,local)):
        raise ValueError("global cap must reserve four equal trial quotas")
    return local,glob

def ready_for_case(used,local,glob):
    return all(u+4*l<=g for u,l,g in zip(used,local,glob))

def settle(report,local):
    # Fail closed on missing evidence, unresolved or excess usage. No automatic replay.
    audit=report.get("meter",{}).get("audit",{})
    if (report.get("mode")!="live" or not report.get("journal_archived_verified") or
        not report.get("trusted_journal_volume_retained") or audit.get("requires_audit") is not False or
        audit.get("unresolved")!=[] or audit.get("settled")!=audit.get("requests")):
        raise ValueError("unverified ledger")
    r,t=audit.get("requests"),audit.get("known_tokens")
    if type(r) is not int or type(t) is not int or r<0 or t<0:
        raise ValueError("invalid known usage")
    try:c=Decimal(audit["known_amount"])
    except Exception:raise ValueError("invalid known cost") from None
    if not c.is_finite() or c<0 or any(v>cap for v,cap in zip((r,t,c),local)):
        raise ValueError("usage exceeds reservation")
    return r,t,c

def grade_case(case,index,snapshot,before,after):
    # No text-mode reads, hence CRLF unchanged; binary is outside this arm.
    try:
        b={k:v.decode("utf8","strict") for k,v in before.items()}
        c={k:v.decode("utf8","strict") for k,v in after.items()}
    except UnicodeDecodeError:return ["non_utf8_artifact"]
    return grade(case["turns"][index],b,c,reply="",test_runner=lambda files,script: isolated_tests(files,script,image=PINNED_IMAGES["tea-r2:probe"]))

def journal_write(path,row):
    with path.open("a",encoding="utf8",newline="\n") as f:
        f.write(json.dumps(row,ensure_ascii=False,separators=(",",":"))+"\n")
        f.flush();os.fsync(f.fileno())

def require_freeze(cases, split):
    # Freeze manifest is private grading-side metadata; it proves the exact
    # expanded pack matched a locally verified reference/negative checkpoint.
    p=PRIVATE/("freeze-"+split+".json")
    if not p.is_file() or p.is_symlink():
        raise ValueError("missing verified private freeze manifest")
    record=json.loads(p.read_bytes())
    identities=sorted(cases,key=lambda c:c["id"])
    if (record.get("split")!=split or record.get("case_count")!=len(cases)
        or record.get("pack_sha256")!=digest(identities)
        or record.get("verified_reference_cases")!=len(cases)
        or record.get("grading_core_sha256")!=hashlib.sha256(
            (ROOT/"evals/control_round2/selfset_core.py").read_bytes()).hexdigest()
        or record.get("verified_image_ids")!=PINNED_IMAGES
        or record.get("mode")!="isolated_reference_and_negative_checks"):
        raise ValueError("private pack or grader differs from verified freeze")
    return record


def campaign(a,cases,plan):
    if not a.live or a.confirm_live is not True:raise ValueError("explicit live confirmation required")
    if a.split=="holdout" and a.confirm_holdout is not True:raise ValueError("explicit holdout confirmation required")
    if not plan["complete"]:raise ValueError("complete balanced case split required")
    require_freeze(cases,a.split)
    verify_images()
    local,glob=limits(a)
    by_id={c["id"]:c for c in cases}
    OUT.mkdir(parents=True,exist_ok=True)
    out=OUT/("tea-selfset-"+uuid.uuid4().hex)
    lock=OUT/"active-or-audit-required.lock"
    # Exclusive campaign lock. A crash or unresolved billing leaves the lock
    # intentionally in place; only a human audit can clear it.
    with lock.open("x",encoding="utf8") as f:
        f.write(str(out)+"\n");f.flush();os.fsync(f.fileno())
    out.mkdir(exist_ok=False)
    journal=out/"campaign.jsonl"
    used=(0,0,Decimal(0));status="complete"
    j=lambda row:journal_write(journal,row)
    # Fixed global caps, independent of endpoint-specific account balance.
    j(dict(event="header",split=a.split,plan=plan,local=list(map(str,local)),global_caps=list(map(str,glob)),
           private_pack_sha256=digest(sorted(cases,key=lambda c:c["id"])),
           model=a.model,endpoint_sha256=hashlib.sha256(a.endpoint.encode()).hexdigest(),
           prices={k:getattr(a,"price_"+k) for k in ("input","cached","output")},tool_matching=False,images=PINNED_IMAGES))
    print("Campaign journal:",journal)
    key=getpass.getpass("API key (in-memory, not stored): ")
    if not key or "\r" in key or "\n" in key:
        j(dict(event="stop",status="invalid_key"));lock.unlink();return 2
    try:
        for row in plan["cases"]:
            if row["status"]!="ready":
                j(dict(event="unsupported",case=row["id"],status=row["status"]));continue
            if not ready_for_case(used,local,glob):
                status="global_budget_stop";break
            for system in row["system_order"]:
                ident=dict(case=row["id"],system=system)
                verify_images()
                j(dict(event="pending",**ident,reservation=list(map(str,local))))
                def started(path,volume):
                    j(dict(event="trial_started",**ident,report_path=str(path/"report.json"),journal_volume=volume))
                try:
                    report=run_trial(trial_config(a,system),case=by_id[row["id"]],grader=grade_case,
                        secret_provider=lambda:key,quiet=True,trial_started=started)
                    spent=settle(report,local)
                    used=tuple(u+v for u,v in zip(used,spent))
                    j(dict(event="settled",**ident,report_path=report["report_path"],
                           usage=list(map(str,spent)),global_used=list(map(str,used)),
                           artifact_pass=bool(report.get("artifact_pass")),passed=bool(report.get("passed"))))
                    print(row["id"],system,"pass" if report.get("passed") else "not_passed")
                    if (spent[0]==0 or report.get("error") or not report.get("cleanup_ok") or
                        not report.get("meter",{}).get("strict_2048")):
                        status="infrastructure_stop";break
                except Exception as exc:
                    # Preserve pending reservation and path; no next request/no automatic resume.
                    j(dict(event="audit_required",**ident,error=type(exc).__name__))
                    status="audit_required";break
            if status!="complete":break
    finally:key=None
    j(dict(event="stop",status=status,known_used=list(map(str,used)),resume_allowed=False))
    if status!="audit_required":lock.unlink()
    print("Status:",status)
    return 0 if status=="complete" else 2

def main():
    a=arguments()
    try:
        if not a.live and (a.confirm_live or a.confirm_holdout or any(getattr(a,k) is not None for k in
                ("endpoint","model","max_requests","max_total_tokens","max_cost","global_max_requests",
                 "global_max_total_tokens","global_max_cost","price_input","price_cached","price_output"))):
            raise ValueError("plan/list cannot accept live configuration")
        if a.live:
            if not a.confirm_live or (a.split=="holdout" and not a.confirm_holdout):raise ValueError("explicit confirmation required")
            limits(a)
        cases=load_cases(a.split);plan=build_plan(cases,a.split)
        if a.live:return campaign(a,cases,plan)
        print(json.dumps(plan,ensure_ascii=False,indent=2));return 0
    except (ValueError,TypeError,KeyError,OSError) as exc:
        # Avoid propagating private validation details.
        print("Preflight rejected:",type(exc).__name__);return 2

if __name__=="__main__":raise SystemExit(main())
