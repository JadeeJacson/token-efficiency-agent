"""Preview, run, continue or audit isolated engineering evaluations."""
import argparse
import json
import math
import platform
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from agent.config import get_profile,load_config
from agent.model import ModelClient
from .fixtures import build
from .ledger import Account,Pause,exclusive,load,store
from .matrix import ARMS,PHASES,describe,digest,dump,plan
from .review import audit,package,trial,verify
from .tools import probe,shell_info


def implementation():
    here=Path(__file__).resolve().parent
    files=[p for p in here.glob("*.py") if p.name!="checks.py"]+[here.parent/"agent"/(k+".py") for k in ("model","config","metrics")]
    return digest({p.relative_to(here.parent).as_posix():p.read_text(encoding="utf-8") for p in files})


def parser():
    p=argparse.ArgumentParser(description=__doc__)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--live",action="store_true")
    mode.add_argument("--offline",action="store_true")
    mode.add_argument("--audit",type=Path)
    mode.add_argument("--probe",action="store_true")
    mode.add_argument("--case",help="Print one generated fixture and the reference result by trial key")
    p.add_argument("--phases",nargs="+",choices=PHASES,default=["smoke"])
    p.add_argument("--groups",default="RCEFPDHL",help="Subset of RCEFPDHL")
    p.add_argument("--out",type=Path)
    p.add_argument("--resume",action="store_true")
    p.add_argument("--max-new",type=int,help="Pause after this many new finished trials")
    p.add_argument("--max-requests",type=int)
    p.add_argument("--max-total-tokens",type=int)
    p.add_argument("--max-cny",type=float)
    p.add_argument("--window",type=int,default=1000000)
    p.add_argument("--max-tokens",type=int,default=4096)
    p.add_argument("--profile",default="flash38")
    p.add_argument("--config",type=Path,default=Path("config.toml"))
    p.add_argument("--charge-unknown",action="store_true",
                   help="Explicitly book unresolved request at reserve and send again")
    return p


def positive(x):
    return x is not None and math.isfinite(x) and x>0


def settings(a):
    profile=get_profile(load_config(a.config),a.profile) if a.live else None
    if a.live:
        if not all(positive(v) for v in [a.max_total_tokens,a.max_requests,a.max_cny]):
            raise ValueError("--live 需要明确正数 --max-requests --max-total-tokens --max-cny")
        if (not profile.prices or not all(positive(profile.prices[k]) for k in ("input","output"))
                or not 0<=profile.prices["cached"]<=profile.prices["input"]):
            raise ValueError("请确认 profile 元/百万 token 价格")
    if not 0<a.max_tokens<a.window or a.max_new is not None and a.max_new<=0:
        raise ValueError("运行上限无效")
    terminal=None
    version=None
    if "shell" in a.phases:
        with TemporaryDirectory() as tmp:
            version=probe(tmp)
        terminal=shell_info()[0]
    return profile,terminal,dict(live=a.live,implementation=implementation(),window=a.window,
        max_tokens=a.max_tokens,prices=profile.prices if profile else None,
        profile=a.profile if profile else None,model=profile.model if profile else None,
        endpoint_sha=digest(profile.base_url) if profile else None,
        thinking=profile.enable_thinking if profile else None,effort=profile.reasoning_effort if profile else None,
        stream=profile.stream if profile else None,usage=profile.include_usage if profile else None,
        shell=version,os=platform.system(),python=platform.python_version())


def execute(root,a,jobs,manifest,terminal,api):
    account=Account(root,a,manifest["settings"],api)
    paths=sorted((root/"rows").glob("*.json"))
    done=len(paths)
    panels={}
    for i,job in enumerate(jobs):
        panels.setdefault((job["phase"],job["group"]),[]).append(i)
    for i,path in enumerate(paths):
        if path.name!=f"{i:05}.json" or i>=len(jobs):
            raise ValueError("已归档试次有缺口")
        row=load(path)
        verify(row,jobs[i],account.spec)
        for e in row["entries"]:
            account.add(e,bool(e.get("lost")))
        if row["data"]["unsafe"] or not a.live and not row["data"]["strict"]:
            raise ValueError("安全或离线检查失败，保留原始结果")
    if account.journal.exists() and done:
        buf=load(account.journal)
        if buf["key"]==jobs[done-1]["key"] and buf["entries"]==load(paths[-1])["entries"]:
            account.journal.unlink()
    if account.journal.exists() and (done==len(jobs) or load(account.journal)["key"]!=jobs[done]["key"]):
        raise ValueError("存在未归属的请求")
    for (phase,group),ids in panels.items():
        name=f"{phase}-{group}.zip"
        if ids[-1]<done and not (root/name).exists():
            package(root,manifest,ids,name)
    with (root/"limits.jsonl").open("a",encoding="utf-8") as stream:
        print(dump(dict(start=done,requests=a.max_requests,tokens=a.max_total_tokens,cny=a.max_cny,
                        charge_unknown=a.charge_unknown)),file=stream)
    completed=done
    reason="interrupted"
    try:
        for i in range(done,len(jobs)):
            if a.max_new and i-done>=a.max_new:
                raise Pause("chunk")
            j=jobs[i]
            account.begin(j)
            start=perf_counter()
            row=trial(j,account,terminal)
            row["ms"]=round(account.prior+(perf_counter()-start)*1000,3)
            if a.live:
                verify(row,j,account.spec)
            store(root/"rows"/f"{i:05}.json",row)
            completed=i+1
            account.journal.unlink(missing_ok=True)
            print(f"{completed}/{len(jobs)}",j["key"],row["data"]["strict"],
                  "CNY",round(account.totals["amount"],5),flush=True)
            if row["data"]["unsafe"] or not a.live and not row["data"]["strict"]:
                raise Pause("safety_or_oracle")
            ids=panels[j["phase"],j["group"]]
            if ids[-1]==i:
                name=j["phase"]+"-"+j["group"]+".zip"
                package(root,manifest,ids,name)
                print("READY",root/name,flush=True)
        reason="complete"
    except Pause as exc:
        reason=str(exc)
    finally:
        summary=package(root,manifest,list(range(completed)),"review.zip")
        outstanding=load(account.journal)["entries"] if account.journal.exists() else []
        status=dict(reason=reason,n=completed,planned=len(jobs),strict=summary["strict"],
                    pending_confirmation=bool(outstanding and outstanding[-1].get("pending")),
                    totals=account.totals,inflight=account.journal.exists())
        store(root/"status.json",status)
        print(dump(status),flush=True)
    return 0 if reason in ("complete","chunk") else 2


def main(a):
    if a.audit:
        print(dump(audit(a.audit,implementation())))
        return 0
    if a.probe:
        with TemporaryDirectory() as tmp:
            print("Fixed terminal binary IO OK",probe(tmp))
        return 0
    if a.case:
        j=next((j for j in plan(PHASES,ARMS) if j["key"]==a.case),None)
        if not j:
            raise ValueError("未知试次编号")
        print(json.dumps(vars(build(j)),ensure_ascii=False,indent=2))
        return 0
    if (len(set(a.phases))!=len(a.phases) or len(set(a.groups))!=len(a.groups)
            or not set(a.groups)<=set(ARMS)):
        raise ValueError("批次或组别重复或无效")
    jobs=plan(a.phases,a.groups)
    if set(a.phases)!={j["phase"] for j in jobs} or not jobs:
        raise ValueError("所选批次没有对应题组")
    if not (a.live or a.offline):
        if a.out or a.resume:
            raise ValueError("运行需指定 --offline 或 --live")
        print(json.dumps(describe(jobs),indent=2))
        return 0
    if not a.out:
        raise ValueError("请指定 --out")
    profile,terminal,spec=settings(a)
    manifest=dict(matrix=describe(jobs),phases=a.phases,groups=a.groups,settings=spec)
    root=a.out
    if not a.resume:
        root.mkdir(parents=True,exist_ok=False)
        (root/"rows").mkdir()
        store(root/"manifest.json",manifest)
    with exclusive(root):
        if load(root/"manifest.json")!=manifest:
            raise ValueError("代码、环境、模型、题目或运行参数与原批不一致")
        api=ModelClient.from_profile(profile,max_retries=1,max_tokens=a.max_tokens) if profile else None
        try:
            return execute(root,a,jobs,manifest,terminal,api)
        finally:
            if api:
                api.http.close()


if __name__=="__main__":
    raise SystemExit(main(parser().parse_args()))
