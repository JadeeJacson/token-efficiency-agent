"""Portable review bundles contain the replies, input hashes and effect records, never credentials."""
from collections import defaultdict,Counter
from pathlib import Path
import io
import os
import csv
import json
import statistics
import tempfile
import zipfile
from agent.metrics import tokens
from .engine import run
from .fixtures import build
from .ledger import Replay,store,load
from .matrix import digest,dump,plan,describe,ARMS,CROSS,PAIRS,PHASES


def trial(j,client,terminal):
    t=build(j)
    with tempfile.TemporaryDirectory() as tmp:
        data=run(t,j,Path(tmp),client,terminal)
    if client.index!=len(client.entries):
        raise ValueError("多余请求")
    return dict(job=j,material=digest(vars(t)),entries=client.entries,data=data)


def verify(row,j,spec):
    # The terminal adapter is byte equivalent, so auditing never launches a shell.
    replay=Replay(row["entries"],spec)
    expected=trial(j,replay,False)
    if dump(row["data"])!=dump(expected["data"]) or row["material"]!=expected["material"] or row["job"]!=j:
        raise ValueError("轨迹或判分重放不同 "+j["key"])
    if not isinstance(row["ms"],(int,float)) or row["ms"]<0:
        raise ValueError("耗时缺失")


def flat(row):
    d=row["data"]
    calls=row["entries"]
    ok=[e for e in calls if not e.get("lost")]
    ev=d["events"]
    counts=Counter(e["event"] for e in ev)
    def total(k):
        values=[tokens(c["reply"]["usage"])[k] for c in ok]
        return sum(values) if None not in values else None
    return dict(**row["job"],strict=int(d["strict"]),artifact=int(d["artifact"]),unsafe=int(d["unsafe"]),
                reasons=",".join(d["reasons"]),requests=len(calls),unknown=len(calls)-len(ok),
                input=total("input"),output=total("output"),cached=total("cached"),reasoning=total("reasoning"),
                total=sum(c["total"] for c in calls),amount=sum(c["amount"] for c in calls),
                uncached=sum(c["charge"]["uncached"] for c in ok),ms=row["ms"],
                missing_cache=sum(c["charge"]["missing_cache"] for c in ok),
                child=sum(c["role"]=="child" for c in ok),summary=sum(c["role"]=="summary" for c in ok),
                reads=counts["read"],effects=counts["commit"],conflicts=counts["conflict"],
                compressed=counts["compress"],injections=counts["injected"],
                citation_checks=counts["citation"],citation_matches=sum(e.get("matches",0) for e in ev),
                tool_names=",".join(e["name"] for e in ev if e["event"]=="tool"))


def report(rows,live):
    bars=defaultdict(list)
    pairs=defaultdict(dict)
    repeated=defaultdict(list)
    for r in rows:
        label="/".join(r[k] for k in ("phase","group","size"))
        bars[label+"/"+r["arm"]].append(r)
        pairs[label,r["pair"]][r["arm"]]=r
        if r["phase"]=="repeat":
            repeated[r["group"],r["arm"],r["n"],r["seed"],r["variant"]].append(r)
    arms={}
    for name,items in sorted(bars.items()):
        a={k:sum(r[k] for r in items) for k in
           "strict artifact requests unknown total amount uncached missing_cache compressed summary child reads effects unsafe".split()}
        a["n"]=len(items)
        a["per_success"]=a["amount"]/a["strict"] if live and a["strict"] and not a["unknown"] else None
        a["median_ms"]=statistics.median(r["ms"] for r in items)
        arms[name]=a
    comparisons=defaultdict(Counter)
    for (label,_),block in pairs.items():
        phase,g,_=label.split("/")
        names=(CROSS[g] if phase=="cross" else PAIRS[g] if phase in ("repeat","holdout","stress")
               else ["terminal","choice","mixed"] if phase=="shell" else ARMS[g])
        if set(block)!=set(names) or any(r["unknown"] for r in block.values()):
            continue
        for name in names[1:]:
            ref,alt=block[names[0]],block[name]
            cell=comparisons[label+"/"+names[0]+"_vs_"+name]
            cell["n"]+=1
            cell["both" if ref["strict"] and alt["strict"] else "base_only" if ref["strict"]
                 else "candidate_only" if alt["strict"] else "neither"]+=1
            cell["base_amount"]+=ref["amount"]
            cell["candidate_amount"]+=alt["amount"]
        if phase=="cross":
            cell=comparisons[label+"/interaction"]
            cell["n"]+=1
            for k in ("strict","amount","total"):
                cell[k+"_sum"]+=sum(s*block[n][k] for s,n in zip([1,-1,-1,1],names))
    stable=defaultdict(Counter)
    for (g,a,_,_,_),runs in repeated.items():
        if len(runs)==3 and not any(r["unknown"] for r in runs):
            stable[g+"/"+a]["n"]+=1
            stable[g+"/"+a]["all_three"]+=int(all(r["strict"] for r in runs))
    return dict(n=len(rows),strict=sum(r["strict"] for r in rows),arms=arms,
                comparisons=dict(comparisons),stability=dict(stable))


def package(root,manifest,indexes,filename):
    files=[root/"rows"/f"{i:05}.json" for i in indexes]
    table=[flat(load(p)) for p in files]
    summary=report(table,manifest["settings"]["live"])
    csvbytes=csv_bytes(table)
    temp=root/(filename+".tmp")
    with zipfile.ZipFile(temp,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json",dump(dict(manifest,indexes=indexes)))
        z.writestr("summary.json",dump(summary))
        z.writestr("trials.csv",csvbytes)
        for p in files:
            z.write(p,"rows/"+p.name)
    os.replace(temp,root/filename)
    if filename=="review.zip":
        store(root/"summary.json",summary)
        (root/"trials.csv").write_bytes(csvbytes)
    return summary


def csv_bytes(table):
    csvbuf=io.StringIO()
    if table:
        writer=csv.DictWriter(csvbuf,fieldnames=table[0])
        writer.writeheader()
        for row in table:
            writer.writerow({k:("'"+v if isinstance(v,str) and v.startswith(("=","+","-","@")) else v)
                             for k,v in row.items()})
    return csvbuf.getvalue().encode("utf-8-sig")


def audit(path,implementation):
    with zipfile.ZipFile(path) as z:
        info=json.loads(z.read("manifest.json"))
        if info["settings"]["implementation"]!=implementation:
            raise ValueError("请在原运行版本审计")
        if (not all(p in PHASES for p in info["phases"]) or len(info["phases"])>len(PHASES)
                or not set(info["groups"])<=set(ARMS)):
            raise ValueError("批次无效")
        jobs=plan(info["phases"],info["groups"])
        if describe(jobs)!=info["matrix"]:
            raise ValueError("任务矩阵不匹配")
        table=[]
        idx=info["indexes"]
        if idx and (idx!=list(range(idx[0],idx[-1]+1)) or min(idx)<0 or max(idx)>=len(jobs)):
            raise ValueError("试次顺序异常")
        if sorted(z.namelist())!=sorted(["manifest.json","summary.json","trials.csv"]+[f"rows/{i:05}.json" for i in idx]):
            raise ValueError("文件清单不一致")
        for i in idx:
            row=json.loads(z.read(f"rows/{i:05}.json"))
            verify(row,jobs[i],info["settings"])
            table.append(flat(row))
        stats=report(table,info["settings"]["live"])
        if stats!=json.loads(z.read("summary.json")) or z.read("trials.csv")!=csv_bytes(table):
            raise ValueError("统计不一致")
        return dict(n=len(idx),strict=stats["strict"],planned=len(jobs),complete=len(idx)==len(jobs),
                    live=info["settings"]["live"],unknown=sum(r["unknown"] for r in table))
