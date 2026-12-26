"""External original article/slides fixture grading against actual CLI mock runs."""
import argparse,base64,hashlib,json,subprocess,secrets,time,uuid
from pathlib import Path
from .accounting_integration import docker,common,OUT,ROOT,SYSTEMS
from .accounting_repo_run import load_fixture,digest,encode,ready

METER="tea-r2:artifact-meter"
CLIENT="tea-r2:artifact-contestant"

def snapshot(root,row,path):
    assert set(row["files"])=={path} and not row["dirs"]
    root.mkdir()
    p=root/path;p.write_bytes(base64.b64decode(row["files"][path],validate=True))
    return digest(p.read_bytes())

def exec_turn(name,system,n,prompt,files):
    p=subprocess.run(["docker","exec","-i",name,"python","/opt/accounting_artifact_contestant.py",
                      "turn",system,str(n)],cwd=ROOT,input=json.dumps(dict(prompt=prompt,files=files)),
                     capture_output=True,encoding="utf8",errors="replace",timeout=160)
    try:r=json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError,IndexError):r=dict(error="no result")
    r["exit_code"]=p.returncode
    return r

def score(fixture,kind,root,step):
    try:return fixture.check(kind,root,step)
    except Exception as e:return ["unreadable:"+type(e).__name__]

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("kind",choices=("article","slides"))
    kind=parser.parse_args().kind
    path="story.md" if kind=="article" else "brief.pptx"
    tag="tea-r2-"+kind+"-"+uuid.uuid4().hex
    out=OUT/"metering"/tag;out.mkdir(parents=True,exist_ok=False)
    report=dict(mode=kind+"-scripted-plumbing",systems={},real_api_calls=0,passed=False)
    vols={};containers=[];meter=tag+"-meter"
    try:
        fixture=load_fixture()
        report["fixture_sha256"]=digest((OUT/"fixtures/field_artifacts.py").read_bytes())
        report["source_sha256"]={k:digest((ROOT/"evals/control_round2"/k).read_bytes()) for k in (
             "accounting_artifact_meter.py","accounting_artifact_contestant.py","accounting_artifact_run.py",
             "accounting_ledger.py","accounting_meter_client.py","accounting_artifact_Dockerfile")}
        initial=out/"initial";fixture.init(kind,initial)
        original=digest((initial/path).read_bytes())
        report["initial_sha256"]=original
        report["images"]={i:docker("image","inspect",i,"--format","{{.Id}}").stdout.strip() for i in (METER,CLIENT)}
        nonces={s:secrets.token_hex(32) for s in SYSTEMS}
        mounts=[]
        for s in SYSTEMS:
            name=tag+"-"+s
            if docker("volume","inspect",name,check=False).returncode==0:raise RuntimeError("volume collision")
            docker("volume","create",name);vols[s]=name
            mounts+=["--mount",f"type=volume,source={name},target=/relay/{s}","-e",f"RELAY_NONCE_{s.upper()}={nonces[s]}"]
        docker("run","-d",*common(meter),*mounts,"-e","ARTIFACT_KIND="+kind,
               "-e","ARTIFACT_PUBLIC_PROMPTS="+json.dumps(fixture.REQUESTS[kind]),METER)
        containers.append(meter);ready(meter)
        for s in SYSTEMS:
            work=out/s;work.mkdir()
            row={};report["systems"][s]=row
            name=tag+"-cli-"+s
            docker("run","-d",*common(name),"--mount",f"type=volume,source={vols[s]},target=/relay,readonly",
                   "-e",f"RELAY_NONCE={nonces[s]}","-e","ARTIFACT_KIND="+kind,CLIENT)
            containers.append(name);ready(name)
            first=exec_turn(name,s,0,fixture.REQUESTS[kind][0],encode(initial,{path}))
            row["first_status"]={k:v for k,v in first.items() if k not in ("files","dirs")}
            row["passed"]=False
            if first.get("exit_code")==0 and "files" in first:
                step1=work/"step1"
                row["first_sha256"]=snapshot(step1,first,path)
                row["first_changed"]=row["first_sha256"]!=original
                row["first_issues"]=score(fixture,kind,step1,1)
                if not row["first_issues"]:
                    advanced=work/"advanced";advanced.mkdir()
                    (advanced/path).write_bytes((step1/path).read_bytes())
                    prompt=fixture.advance(kind,advanced)
                    assert digest((advanced/path).read_bytes())==row["first_sha256"]
                    second=exec_turn(name,s,1,prompt,{})
                    row["second_status"]={k:v for k,v in second.items() if k not in ("files","dirs")}
                    if second.get("exit_code")==0 and "files" in second:
                        step2=work/"step2"
                        row["second_sha256"]=snapshot(step2,second,path)
                        row["second_changed"]=row["second_sha256"]!=row["first_sha256"]
                        row["second_issues"]=score(fixture,kind,step2,2)
                        row["passed"]=not row["second_issues"] and row["second_changed"] and row["first_changed"]
            print(s,row,flush=True)
            docker("rm","-f",name);containers.remove(name)
        docker("exec",meter,"python","-c","from pathlib import Path;Path('/tmp/finish').touch()")
        docker("wait",meter,timeout=30)
        data=json.loads(docker("logs",meter).stdout.strip().splitlines()[-1])
        report["meter"]=data
        report["complete_passes"]=sum(x["passed"] for x in report["systems"].values())
        report["capability_probe_complete"]=len(report["systems"])==4 and data["all_settled"] and data["strict_2048"]
        report["passed"]=report["capability_probe_complete"] and (kind=="slides" or report["complete_passes"]==4)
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
