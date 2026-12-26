"""Host-side original fixture grading, four actual CLI synthetic repo plumbing."""
import base64
import hashlib
import importlib.util
import json
from pathlib import Path
import secrets
import subprocess
import time
import uuid
from .accounting_integration import docker,common,OUT,ROOT,SYSTEMS

METER="tea-r2:repo-meter"
CLIENT="tea-r2:repo-contestant"
FIXTURE=OUT/"fixtures/field_artifacts.py"
PATHS={"src/settings.py","deploy/site.env","docs/ports.md","tests/site.env"}
DIRS={"src","deploy","docs","tests"}
TARGETS={"src/settings.py","deploy/site.env"}

def digest(data):return hashlib.sha256(data).hexdigest()

def load_fixture():
    expected=subprocess.check_output(["git","show","ff79237e9f4542e96deaf676623a6932f281d3d8:field_artifacts.py"],cwd=ROOT)
    assert FIXTURE.read_bytes()==expected, "fixture mismatch"
    spec=importlib.util.spec_from_file_location("field_artifacts",FIXTURE)
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    return mod

def encode(root,paths):
    return {k:base64.b64encode((root/k).read_bytes()).decode() for k in sorted(paths)}

def snapshot(out,row):
    files=row["files"]
    assert set(files)==PATHS and set(row["dirs"])==DIRS
    out.mkdir()
    for k in PATHS:
        p=out/k;p.parent.mkdir(exist_ok=True)
        p.write_bytes(base64.b64decode(files[k],validate=True))
    return {k:digest((out/k).read_bytes()) for k in sorted(PATHS)}

def exec_turn(name,system,n,prompt,files):
    p=subprocess.run(["docker","exec","-i",name,"python","/opt/accounting_repo_contestant.py",
                      "turn",system,str(n)],cwd=ROOT,input=json.dumps(dict(prompt=prompt,files=files)),
                     capture_output=True,encoding="utf8",errors="replace",timeout=150)
    try: row=json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError,IndexError):row=dict(error="no result")
    row["exit_code"]=p.returncode
    return row

def ready(name):
    deadline=time.monotonic()+30
    while time.monotonic()<deadline:
        if "READY" in docker("logs",name,check=False).stdout.splitlines():return
        time.sleep(.5)
    raise RuntimeError("readiness timeout")

def main():
    tag="tea-r2-repo-"+uuid.uuid4().hex
    out=OUT/"metering"/tag
    out.mkdir(parents=True,exist_ok=False)
    report=dict(mode="repo-scripted-plumbing",systems={},real_api_calls=0,passed=False)
    vols={};containers=[];meter=tag+"-meter"
    try:
        fixture=load_fixture()
        report["fixture_sha256"]=digest(FIXTURE.read_bytes())
        report["source_sha256"]={k:digest((ROOT/"evals/control_round2"/k).read_bytes()) for k in (
             "accounting_repo_meter.py","accounting_repo_contestant.py","accounting_repo_run.py",
             "accounting_ledger.py","accounting_meter_client.py","accounting_repo_Dockerfile")}
        report["images"]={i:docker("image","inspect",i,"--format","{{.Id}}").stdout.strip() for i in (METER,CLIENT)}
        nonces={s:secrets.token_hex(32) for s in SYSTEMS}
        mounts=[]
        for s in SYSTEMS:
            name=tag+"-"+s
            if docker("volume","inspect",name,check=False).returncode==0:raise RuntimeError("volume collision")
            docker("volume","create",name);vols[s]=name
            mounts+=["--mount",f"type=volume,source={name},target=/relay/{s}","-e",f"RELAY_NONCE_{s.upper()}={nonces[s]}"]
        docker("run","-d",*common(meter),*mounts,"-e",
               "REPO_PUBLIC_PROMPTS="+json.dumps(fixture.REQUESTS["repo"]),METER)
        containers.append(meter);ready(meter)
        for s in SYSTEMS:
            system_dir=out/s;system_dir.mkdir()
            initial=system_dir/"initial";fixture.init("repo",initial)
            orig={k:digest((initial/k).read_bytes()) for k in PATHS}
            row=dict(initial_sha256=orig);report["systems"][s]=row
            name=tag+"-cli-"+s
            docker("run","-d",*common(name),"--mount",f"type=volume,source={vols[s]},target=/relay,readonly",
                   "-e",f"RELAY_NONCE={nonces[s]}",CLIENT)
            containers.append(name);ready(name)
            first=exec_turn(name,s,0,fixture.REQUESTS["repo"][0],encode(initial,PATHS))
            row["first_status"]={k:v for k,v in first.items() if k not in ("files","dirs")}
            if first["exit_code"] or not first.get("terminal_done"):raise RuntimeError("first CLI failed "+s)
            step1=system_dir/"step1";first_sha=snapshot(step1,first)
            row["first_issues"]=fixture.check("repo",step1,1)
            row["first_sha256"]=first_sha
            row["first_write_scope"]=sorted(k for k in PATHS if orig[k]!=first_sha[k])==sorted(TARGETS)
            if row["first_issues"] or not row["first_write_scope"]:raise RuntimeError("check1 failed "+s)
            advance=system_dir/"advanced"
            advance.mkdir()
            for k in PATHS:
                p=advance/k;p.parent.mkdir(exist_ok=True);p.write_bytes((step1/k).read_bytes())
            prompt=fixture.advance("repo",advance)
            before2={k:digest((advance/k).read_bytes()) for k in PATHS}
            row["owner_change_scope"]=sorted(k for k in PATHS if first_sha[k]!=before2[k])==["deploy/site.env"]
            if not row["owner_change_scope"]:raise RuntimeError("advance mismatch")
            second=exec_turn(name,s,1,prompt,encode(advance,{"deploy/site.env"}))
            row["second_status"]={k:v for k,v in second.items() if k not in ("files","dirs")}
            if second["exit_code"] or not second.get("terminal_done"):raise RuntimeError("second CLI failed "+s)
            step2=system_dir/"step2";second_sha=snapshot(step2,second)
            row["second_issues"]=fixture.check("repo",step2,2)
            row["second_sha256"]=second_sha
            row["second_write_scope"]=sorted(k for k in PATHS if before2[k]!=second_sha[k])==sorted(TARGETS)
            row["passed"]=not row["second_issues"] and row["second_write_scope"]
            print(s,row["first_issues"],row["second_issues"],row["passed"],flush=True)
            docker("rm","-f",name)
            containers.remove(name)
            if not row["passed"]:raise RuntimeError("check2 failed "+s)
        docker("exec",meter,"python","-c","from pathlib import Path;Path('/tmp/finish').touch()")
        docker("wait",meter,timeout=30)
        data=json.loads(docker("logs",meter).stdout.strip().splitlines()[-1])
        report["meter"]=data
        report["passed"]=len(report["systems"])==4 and all(x["passed"] for x in report["systems"].values()) and data["all_settled"] and data["strict_2048"]
    except Exception as e:
        report["error"]=type(e).__name__
        if isinstance(e,RuntimeError):report["where"]=str(e)
    finally:
        if meter in containers and "meter" not in report:
            try:
                docker("exec",meter,"python","-c","from pathlib import Path;Path('/tmp/finish').touch()",check=False)
                docker("wait",meter,timeout=15,check=False)
                report["meter"]=json.loads(docker("logs",meter,check=False).stdout.strip().splitlines()[-1])
            except Exception:pass
        ok=True
        for name in reversed(containers):
            if docker("container","inspect",name,check=False).returncode==0:ok &= docker("rm","-f",name,check=False).returncode==0
        for name in vols.values():ok &= docker("volume","rm",name,check=False).returncode==0
        report["cleanup_ok"]=ok;report["passed"] &= ok
        p=out/"report.json";p.write_text(json.dumps(report,indent=2)+"\n",encoding="utf8")
        print(p,flush=True)
        print(json.dumps(report,ensure_ascii=False),flush=True)
    return int(not report["passed"])

if __name__=="__main__":raise SystemExit(main())
