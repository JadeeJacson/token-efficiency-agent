"""Single self-built trial, host scoring and guarded real-provider opt-in.

Run --offline-test to test the same container/data/ledger path without any API.
Live requires explicit operator options, typed secret, verified prices and caps.
"""
import argparse,base64,getpass,hashlib,json,os,re,secrets,subprocess,time,uuid
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from .accounting_integration import ROOT,OUT,docker,common
from .accounting_repo_run import load_fixture,digest,encode,ready
from .accounting_pack_adapter import PackPlan,save_snapshot,changed as changed_paths,shas

METER="tea-r2:trial-meter"
CLIENT="tea-r2:trial-contestant"
SYSTEMS=("tea","pi","dsh","mcode")
def args():
    p=argparse.ArgumentParser(description=__doc__)
    modes=p.add_mutually_exclusive_group(required=True)
    modes.add_argument("--offline-test",action="store_true")
    modes.add_argument("--live",action="store_true")
    p.add_argument("--confirm-live",action="store_true")
    p.add_argument("--kind",required=True,choices=("repo","article","slides"))
    p.add_argument("--system",required=True,choices=SYSTEMS)
    p.add_argument("--arm",choices=("product-native",),default="product-native",
                   help="Only product-native currently validated; strict tool-matching not claimed")
    p.add_argument("--endpoint")
    p.add_argument("--model")
    p.add_argument("--max-requests",type=int)
    p.add_argument("--max-total-tokens",type=int)
    p.add_argument("--max-cost")
    for k in ("input","cached","output"):p.add_argument("--price-"+k)
    p.add_argument("--trial-timeout",type=int,default=600)
    a=p.parse_args()
    if a.kind=="slides" and a.system!="dsh":
        p.error("slides excluded: in this product-native configuration only DSH's binary capability passed")
    if not 60<=a.trial_timeout<=3600:p.error("trial-timeout must be 60..3600 seconds")
    if a.live:
        if not a.confirm_live:p.error("--live requires --confirm-live (may incur API fees)")
        if not all(v is not None for v in (a.endpoint,a.model,a.max_requests,a.max_total_tokens,a.max_cost,
                                           a.price_input,a.price_cached,a.price_output)):
            p.error("live requires endpoint, expected response model, per-trial request/token/cost caps and all prices")
        u=urlsplit(a.endpoint)
        if u.scheme!="https" or not u.hostname or u.username or u.password or u.fragment or u.query or not u.path.endswith("/chat/completions"):
            p.error("endpoint must be a fixed HTTPS Chat Completions URL")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,126}",a.model):p.error("unsupported model identifier")
    else:
        if a.confirm_live or any(v is not None for v in (a.endpoint,a.model,a.max_requests,a.max_total_tokens,a.max_cost,
                                                        a.price_input,a.price_cached,a.price_output)):
            p.error("offline-test does not accept endpoint, model, budget or pricing overrides")
        a.model="tea-offline";a.max_requests=60;a.max_total_tokens=1000000;a.max_cost="100"
        a.price_input="8";a.price_cached="2";a.price_output="27"
    if not 1<=a.max_requests<=2000 or a.max_total_tokens<130048:
        p.error("invalid caps; full context+output reservation requires at least 130048 tokens")
    try:
        values=[Decimal(v) for v in (a.max_cost,a.price_input,a.price_cached,a.price_output)]
        if any(not x.is_finite() or x<0 for x in values) or values[0]<=0:
            raise ValueError
        if a.live and not any(x>0 for x in values[1:]):
            raise ValueError
    except Exception:p.error("prices/cost must be finite nonnegative decimals; live requires verified nonzero pricing")
    return a

def validate_runtime(a):
    """Guard the callable as well as the interactive CLI before Docker/key input."""
    if type(a.live) is not bool or type(a.confirm_live) is not bool:
        raise ValueError("explicit mode required")
    if a.system not in SYSTEMS or a.arm != "product-native":
        raise ValueError("unsupported system/arm")
    if a.kind not in ("repo", "article", "slides", "pack"):
        raise ValueError("unsupported trial kind")
    if a.kind == "slides" and a.system != "dsh":
        raise ValueError("unsupported binary capability")
    if type(a.trial_timeout) is not int or not 60 <= a.trial_timeout <= 3600:
        raise ValueError("invalid trial timeout")
    if type(a.max_requests) is not int or not 1 <= a.max_requests <= 2000:
        raise ValueError("invalid request cap")
    if type(a.max_total_tokens) is not int or a.max_total_tokens < 130048:
        raise ValueError("insufficient full-context reservation")
    try:
        values = [Decimal(v) for v in (a.max_cost,a.price_input,a.price_cached,a.price_output)]
    except Exception:
        raise ValueError("invalid costs") from None
    if any(not x.is_finite() or x < 0 for x in values) or values[0] <= 0:
        raise ValueError("invalid price/cost")
    if a.live:
        if a.confirm_live is not True or not isinstance(a.endpoint,str) or not any(x > 0 for x in values[1:]):
            raise ValueError("live opt-in, endpoint, verified prices required")
        try:
            u=urlsplit(a.endpoint)
            port=u.port
        except ValueError:
            raise ValueError("invalid endpoint") from None
        if (u.scheme!="https" or not u.hostname or u.username is not None or u.password is not None
            or u.fragment or u.query or not u.path.endswith("/chat/completions")
            or (port is not None and not 1 <= port <= 65535)
            or any(ord(c)<=32 for c in a.endpoint)):
            raise ValueError("fixed HTTPS Chat Completions URL required")
        if not isinstance(a.model,str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,126}",a.model):
            raise ValueError("invalid model")
    elif a.confirm_live or a.endpoint is not None or a.model!="tea-offline":
        raise ValueError("offline mode cannot use live configuration")


def safe_snapshot(folder,r,files,dirs):
    assert set(r["files"])==files and set(r["dirs"])==dirs
    folder.mkdir()
    for k,v in r["files"].items():
        p=folder/k;p.parent.mkdir(exist_ok=True)
        p.write_bytes(base64.b64decode(v,validate=True))
    return {k:digest((folder/k).read_bytes()) for k in sorted(files)}

def run_trial(a, *, case=None, grader=None, synthetic_fixture=None, secret_provider=None, quiet=False, trial_started=None):
    """Host callback receives (private case, zero-based turn index, artifact
    folder, before/after byte maps); return list of issues. Keep grader outside
    contestant and independently sandbox any private executable tests.
    """
    validate_runtime(a)
    if secret_provider is not None and (not a.live or not callable(secret_provider)):
        raise ValueError("trusted secret provider only for opted-in live trial")
    if a.live and case is not None and synthetic_fixture is not None:
        raise ValueError("synthetic oracle never used in live mode")
    if (a.kind == "pack") != (case is not None):
        raise ValueError("pack kind and private case must be provided together")
    if case is not None and any(t.get("expected_reply") is not None for t in case["turns"]):
        raise ValueError("expected_reply unsupported: normalized final reply not verified across CLIs")
    plan=PackPlan(case) if case is not None else None
    if plan is not None and not callable(grader):raise ValueError("external grader callback required")
    if plan is not None and not a.live and synthetic_fixture not in ("repo","article","slides"):
        raise ValueError("offline pack smoke requires a known public demo oracle")
    fixture=load_fixture() if plan is None else None
    kind="pack" if plan else a.kind
    prompts=[t[0] for t in plan.public_turns] if plan else fixture.REQUESTS[a.kind]
    rounds=len(prompts)
    tag="tea-r2-trial-"+uuid.uuid4().hex
    out=OUT/"trials"/tag;out.mkdir(parents=True,exist_ok=False)
    report=dict(mode="live" if a.live else "offline-test",kind=kind,system=a.system,arm=a.arm,
                passed=False,manual_review=bool(plan) or a.kind!="repo",tool_matching=False)
    if plan:report["case_id"]=plan.case_id
    public=dict(kind=kind,system=a.system,model=a.model,max_requests=a.max_requests,
                max_total_tokens=a.max_total_tokens,max_cost=a.max_cost,
                prices={k:getattr(a,"price_"+k) for k in ("input","cached","output")},
                trial_timeout=a.trial_timeout)
    report["public_config"]=public
    report["source_sha256"]={p.name:digest(p.read_bytes()) for p in sorted((ROOT/"evals/control_round2").glob("accounting_*")) if p.is_file()}
    if a.live:report["endpoint_sha256"]=digest(a.endpoint.encode())
    socket_vol=tag+"-socket";journal_vol=tag+"-journal"
    containers=[];vols=[];proc=None;meter=tag+"-meter";client=tag+"-client"
    logs=out/"meter-sanitized.log";start=time.monotonic()
    # Persist volume name before any real request, for crash recovery audit.
    report["journal_volume"]=journal_vol
    (out/"started.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf8")
    if trial_started is not None:
        trial_started(out, journal_vol)
    nonce=secrets.token_hex(32)
    try:
        for vol in (socket_vol,journal_vol):
            if docker("volume","inspect",vol,check=False).returncode==0:raise RuntimeError("volume collision")
            docker("volume","create",vol);vols.append(vol)
        common_args=common(meter)
        if a.live:
            common_args[common_args.index("--network")+1]="bridge"
        docker("run","-d",*common_args,"--mount",f"type=volume,source={socket_vol},target=/trialrelay",
               "--mount",f"type=volume,source={journal_vol},target=/journal",METER)
        containers.append(meter)
        secret=(secret_provider() if secret_provider else getpass.getpass("API key (not stored): ")) if a.live else None
        if a.live and (not isinstance(secret,str) or not secret or "\r" in secret or "\n" in secret):raise RuntimeError("invalid key")
        config=dict(public,nonce=nonce,mode=report["mode"],endpoint=a.endpoint,key=secret,
                    live_confirmed=a.confirm_live,public_prompts=None if a.live else prompts,synthetic_fixture=synthetic_fixture)
        with logs.open("wb") as fp:
            proc=subprocess.Popen(["docker","exec","-i",meter,"python","/opt/accounting_live_meter.py"],
                       cwd=ROOT,stdin=subprocess.PIPE,stdout=fp,stderr=subprocess.DEVNULL)
            proc.stdin.write((json.dumps(config)+"\n").encode());proc.stdin.flush();proc.stdin.close()
        config["key"]=None;secret=None
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            if "READY" in logs.read_text("utf8",errors="replace").splitlines():break
            if proc.poll() is not None:raise RuntimeError("meter exited before ready")
            time.sleep(.3)
        else:raise RuntimeError("meter readiness timeout")
        docker("run","-d",*common(client),"--mount",f"type=volume,source={socket_vol},target=/relay,readonly",
               "-e",f"RELAY_NONCE={nonce}","-e","TRIAL_PUBLIC_CONFIG="+json.dumps(public),CLIENT)
        containers.append(client);ready(client)
        report["rounds"]=[]
        if plan:
            previous=None
            for n in range(rounds):
                before,payload=plan.prepare_round(n,out/f"before{n+1}",previous)
                left=int(a.trial_timeout-(time.monotonic()-start))
                if left<=0:raise RuntimeError("wall-time budget")
                p=subprocess.run(["docker","exec","-i",client,"python","/opt/accounting_live_client.py",
                                  "turn",a.system,str(n)],cwd=ROOT,input=json.dumps(payload),
                                 capture_output=True,encoding="utf8",errors="replace",timeout=left)
                try:row=json.loads(p.stdout.strip().splitlines()[-1])
                except Exception:row=dict(error="no result")
                result=dict(round=n+1,exit_code=p.returncode);report["rounds"].append(result)
                if p.returncode or "files" not in row:
                    result["status"]="cli_failed";break
                snap=out/f"step{n+1}"
                after=save_snapshot(snap,row)
                scope=changed_paths(before,after)
                issues=grader(case,n,snap,before,after)
                if not isinstance(issues,list) or any(type(x) is not str for x in issues):
                    raise ValueError("grader must return issue labels")
                result.update(changed=sorted(scope),write_scope=scope<=set(payload["allowed_paths"]),
                              issues=issues,sha256=shas(after))
                if issues or not result["write_scope"]:
                    result["status"]="artifact_failed";break
                result["status"]="passed";previous=snap
        else:
            initial=out/"initial";fixture.init(a.kind,initial)
            files={p.relative_to(initial).as_posix() for p in initial.rglob("*") if p.is_file()}
            dirs={p.relative_to(initial).as_posix() for p in initial.rglob("*") if p.is_dir()}
            allowed={"src/settings.py","deploy/site.env"} if a.kind=="repo" else files
            before={k:digest((initial/k).read_bytes()) for k in files}
            payload_files=encode(initial,files);prompt=fixture.REQUESTS[a.kind][0]
            report["rounds"]=[]
            for n in (0,1):
                left=int(a.trial_timeout-(time.monotonic()-start))
                if left<=0:raise RuntimeError("wall-time budget")
                p=subprocess.run(["docker","exec","-i",client,"python","/opt/accounting_live_client.py",
                                  "turn",a.system,str(n)],cwd=ROOT,input=json.dumps(dict(prompt=prompt,files=payload_files)),
                                 capture_output=True,encoding="utf8",errors="replace",timeout=left)
                try:row=json.loads(p.stdout.strip().splitlines()[-1])
                except Exception:row=dict(error="no result")
                result=dict(round=n+1,exit_code=p.returncode)
                report["rounds"].append(result)
                if p.returncode or "files" not in row:
                    result["status"]="cli_failed";break
                # The final text is not required to include the word DONE.
                snap=out/f"step{n+1}"
                after=safe_snapshot(snap,row,files,dirs)
                changed={k for k in files if after[k]!=before[k]}
                issues=fixture.check(a.kind,snap,n+1)
                result.update(changed=sorted(changed),write_scope=changed<=allowed,issues=issues,sha256=after)
                if issues or not result["write_scope"]:
                    result["status"]="artifact_failed";break
                result["status"]="passed"
                if n==0:
                    # Keep round-one evidence immutable; only public advance
                    # bytes (if any) sent into existing contestant on round two.
                    advanced=out/"advanced";advanced.mkdir()
                    for k in files:
                        path=advanced/k;path.parent.mkdir(exist_ok=True)
                        path.write_bytes((snap/k).read_bytes())
                    prompt=fixture.advance(a.kind,advanced)
                    before={k:digest((advanced/k).read_bytes()) for k in files}
                    changes={k for k in files if before[k]!=after[k]}
                    assert changes==({"deploy/site.env"} if a.kind=="repo" else set())
                    payload_files=encode(advanced,changes)
            report["artifact_pass"]=len(report["rounds"])==2 and all(r["status"]=="passed" for r in report["rounds"])
        report["artifact_pass"]=len(report["rounds"])==rounds and all(r["status"]=="passed" for r in report["rounds"])
    except Exception as exc:
        report["error"]=type(exc).__name__
        # No exception text: process errors could include credentials/private data.
    finally:
        if meter in containers:
            try:
                docker("exec",meter,"python","-c","from pathlib import Path;Path('/tmp/finish').touch()",check=False)
                if proc is not None:proc.wait(timeout=20)
                lines=logs.read_text("utf8").splitlines()
                if len(lines)>1:report["meter"]=json.loads(lines[-1])
                j=docker("exec",meter,"python","-c","from pathlib import Path;print(Path('/journal/ledger.jsonl').read_text(),end='')",check=False)
                if j.returncode==0:
                    path=out/"journal.jsonl";path.write_bytes(j.stdout.replace("\r\n","\n").encode())
                    report["journal_sha256"]=digest(path.read_bytes())
                    report["journal_archived_verified"]=report.get("meter",{}).get("audit",{}).get("journal_sha256")==report["journal_sha256"]
            except Exception:pass
        ok=True
        for name in reversed(containers):
            if docker("container","inspect",name,check=False).returncode==0:ok &= docker("rm","-f",name,check=False).returncode==0
        for vol in vols:
            if vol==journal_vol and a.live:
                # Never auto-delete a live paid journal, even on success.
                report["trusted_journal_volume_retained"]=True
                continue
            ok &= docker("volume","rm",vol,check=False).returncode==0
        report["cleanup_ok"]=ok
        report["passed"]=bool(report.get("artifact_pass") and report.get("journal_archived_verified")
            and report.get("meter",{}).get("strict_2048") and not report.get("meter",{}).get("stop_detected")
            and not report.get("meter",{}).get("audit",{}).get("requires_audit") and ok)
        p=out/"report.json";p.write_text(json.dumps(report,indent=2)+"\n",encoding="utf8")
        if not quiet:print(p);print(json.dumps(report,ensure_ascii=False))
    report["report_path"]=str(p)
    return report

def main():
    return int(not run_trial(args())["passed"])

if __name__=="__main__":raise SystemExit(main())
