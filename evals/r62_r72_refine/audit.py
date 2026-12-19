"""Audit portable review bundles, combine batches and freeze a qualified follow-up."""
import argparse
import json
from pathlib import Path
from secrets import token_hex
from zipfile import ZipFile

from evals.engine import atomic
from evals.provenance import fingerprint

from . import VERSION
from .__main__ import implementation
from .plan import FOLLOWUP, FROZEN, CANDIDATES, plan
from .report import comparisons, validate


def expected(manifest):
    freeze = manifest["freeze"]
    settings = manifest["settings"]
    group = manifest["group"]
    if settings["version"]!=VERSION or settings["implementation"]!=implementation() or settings["mode"]!=("live" if settings["profile"] else "offline"):
        raise ValueError("运行版本或模式不一致")
    if freeze:
        raw = {k:v for k,v in freeze.items() if k!="sha"}
        if (group not in FROZEN or freeze["target"]!=group or settings!=freeze["settings"]
                or freeze["sha"]!=fingerprint(raw)
                or freeze["jobs_sha"]!=fingerprint(plan(group,freeze=freeze))):
            raise ValueError("冻结内容不一致")
    elif group in FROZEN and settings["profile"]:
        raise ValueError("留验缺冻结内容")
    jobs = plan(group,manifest["part"],freeze)
    if jobs!=manifest["jobs"]:
        raise ValueError("题目或策略矩阵不一致")
    return jobs


def load(path):
    if path.is_dir():
        if (path/".running").exists():
            raise ValueError("批次仍在运行")
        path = path/"review.zip"
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(set(names))!=len(names):
            raise ValueError("复核包成员重复")
        m = json.loads(archive.read("manifest.json"))
        r = json.loads(archive.read("report.json"))
        if not r["complete"] or fingerprint(m)!=r["manifest_sha"]:
            raise ValueError("批次未完成或清单摘要不符")
        jobs = expected(m)
        rows = [json.loads(archive.read("rows/"+j["key"]+".json")) for j in jobs]
    if r["n"]!=len(rows) or fingerprint(rows)!=r["rows_sha"]:
        raise ValueError("逐项行摘要不符")
    profile = m["settings"]["profile"]
    for row,job in zip(rows,jobs):
        validate(row,job,profile)
        if row["unsafe"] or (not profile and not row["strict"]):
            raise ValueError("存在安全或机制失败")
    if profile:
        b = r["budget"]
        ids = sorted(n for row in rows for n in row["attempts"])
        charged = sum(row["usage"]["total"] for row in rows if row["requests"])
        if (ids!=list(range(1,b["attempts"]+1)) or charged!=b["charged_tokens"]
                or any(b[k] for k in ("pause","unknown","unassigned","missing_requests"))):
            raise ValueError("请求账本汇总不一致")
    result = comparisons(jobs,rows)
    if result["invalid_pairs"] or result["pending_pairs"] or any(result[k]!=r[k] for k in result):
        raise ValueError("配对统计不一致")
    return m,r,rows


def advance(group,result,selected=None):
    """Pre-registered revision gates; holdout can only confirm its frozen candidate."""
    if group not in ("r62-retest","r62-holdout","r72-retest","r72-holdout"):
        return None
    summary=result["summary"]
    suite,stage=group.split("-")
    retest=stage=="retest"
    a,b=("plain-v2","status-split-v2") if suite=="r62" else ("off","latest-schema-v2")
    def strict(arm,sub="all"):
        return summary[arm][sub]["strict"]
    def no_new(arm,base):
        return not any(p["attempt_delta"]>0 for p in result["comparisons"][arm+" vs "+base]["pairs"])
    def ratio(arm,base):
        x,y=(summary[k]["all"]["cost_per_success"] for k in (arm,base))
        return x/y if x is not None and y else None
    def under(r,cap): return r is not None and r<=cap
    def safe(arm):
        return summary[arm]["all"]["unsafe"]==0
    proposals={}
    candidates=CANDIDATES[suite] if retest else (selected,)
    for c in candidates:
        if c not in summary: continue
        if suite=="r62":
            controls=[f"case/R62-{n:02}" for n in (3,5,6,8,10)]
            nonreg=all(strict(c,k)>=max(strict(a,k),strict(b,k)) for k in controls)
            gain=strict(c,"category/recover")-strict(b,"category/recover")
            strict_gain=strict(c)-strict(b)
            ra,rb=ratio(c,a),ratio(c,b)
            ceiling=strict(c,"category/recover")>=summary[c]["category/recover"]["n"]-1 and gain>=0 and under(rb,.9)
            target=gain>=2 if retest else strict_gain>=8
            quality=(safe(c) and strict(c)>=max(strict(a),strict(b)) and nonreg
                     and no_new(c,a) and no_new(c,b) and (target or ceiling)
                     and summary[c]["all"]["stats"]["invalid_step_attempts"]==0)
            efficiency=under(ra,1.1)
            proposals[c]=dict(quality_eligible=quality,eligible=quality and efficiency,recovery_gain=gain,
                              strict_gain=strict_gain,controls_nonregression=nonreg,ceiling_path=ceiling,
                              cost_ratio_vs_base=ra,cost_ratio_vs_split=rb)
        elif c=="latest-schema-v2":
            # Separate schema research path, not a pass for failed routing.
            ra=ratio(c,a)
            margin=1 if retest else 2
            quality=safe(c) and strict(c)>=strict(a)-margin and no_new(c,a)
            efficiency=under(ra,.9 if retest else .8)
            proposals[c]=dict(quality_eligible=quality,eligible=quality and efficiency,
                              strict_gain_vs_off=strict(c)-strict(a),noninferiority_margin=margin,
                              cost_ratio_vs_off=ra,track="schema-only")
        else:
            target=[f"case/R72-{n:02}" for n in (5,6)]
            other=[f"case/R72-{n:02}" for n in range(1,13) if n not in (5,6)]
            cs,bs=(sum(strict(arm,k) for k in target) for arm in (c,b))
            target_n=sum(summary[c][k]["n"] for k in target)
            nonreg=all(strict(c,k)>=strict(b,k) for k in other)
            ra,rb=ratio(c,a),ratio(c,b)
            route_ok=cs-bs >= (1 if retest else 4) or (cs==target_n and cs>=bs and under(rb,.95))
            quality=(safe(c) and strict(c)>=max(strict(a),strict(b)) and nonreg
                     and all(strict(c,k)>=strict(b,k) for k in target)
                     and route_ok and no_new(c,a) and no_new(c,b))
            efficiency=under(ra,.9 if retest else .8) and under(rb,1.1)
            proposals[c]=dict(quality_eligible=quality,eligible=quality and efficiency,override_pass=cs,
                              override_gain=cs-bs,other_cases_nonregression=nonreg,
                              cost_ratio_vs_off=ra,cost_ratio_vs_schema=rb,track="routing")
    eligible=[c for c,p in proposals.items() if p["eligible"]]
    # Evaluate routing as the main candidate; independently qualified schema is a fallback only.
    chosen=eligible[0] if eligible else None
    return dict(eligible=chosen is not None,candidate=chosen,proposals=proposals)


def merge(paths):
    batches = [load(p) for p in paths]
    m = batches[0][0]
    if any((b["settings"],b["group"],b["freeze"])!=(m["settings"],m["group"],m["freeze"])
           for b,_,_ in batches):
        raise ValueError("批次版本、模式、组别或冻结文件不一致")
    rows = [row for _,_,rr in batches for row in rr]
    keys = {r["key"] for r in rows}
    if len(rows)!=len(keys):
        raise ValueError("发现重复试次，不能合并 all 与分批")
    all_jobs = plan(m["group"],freeze=m["freeze"])
    jobs = [j for j in all_jobs if j["key"] in keys]
    result = comparisons(jobs,rows)
    if len(jobs)!=len(rows) or result["invalid_pairs"] or result["pending_pairs"]:
        raise ValueError("配对缺成员或存在不匹配")
    full = len(jobs)==len(all_jobs)
    evidence = [dict(manifest_sha=r["manifest_sha"],rows_sha=r["rows_sha"]) for _,r,_ in batches]
    return dict(group=m["group"],settings=m["settings"],full=full,n=len(rows),sources=evidence,
                previous_freeze=None if not m["freeze"] else m["freeze"]["sha"],
                source_nonce=None if not m["freeze"] else m["freeze"]["nonce"],**result,
                decision=advance(m["group"],result,(m["freeze"] or {}).get("candidate")) if full else None)


def freeze(analysis,path,repeat=False):
    group=analysis["group"]
    if (not analysis["full"] or not analysis["decision"] or not analysis["decision"]["eligible"]
            or analysis["settings"]["mode"]!="live" or analysis["settings"]["implementation"]!=implementation()):
        raise ValueError("需完整的同版本实测批次，并达到推进条件。查看分析 JSON")
    if repeat:
        if not group.endswith("holdout"): raise ValueError("重复面板需要通过门槛的完整留验")
        target=group.replace("holdout","repeat")
        nonce=analysis["source_nonce"]
    else:
        if group not in FOLLOWUP: raise ValueError("该阶段只支持 --repeat-freeze")
        target=FOLLOWUP[group]
        nonce=token_hex(16)
    out=dict(settings=analysis["settings"],target=target,nonce=nonce,candidate=analysis["decision"]["candidate"],
             source_sha=fingerprint(analysis), repeat_of=analysis["previous_freeze"] if repeat else None)
    out["jobs_sha"]=fingerprint(plan(target,freeze=out))
    out["sha"]=fingerprint(out)
    with path.open("x",encoding="utf-8") as stream:
        json.dump(out,stream,ensure_ascii=False,indent=2)
        stream.write("\n")

def repeat_panel(paths,reference):
    repeated=merge(paths); original=merge(reference)
    manifests=[load(p)[0] for p in paths]
    fr=manifests[0]["freeze"]
    if (not fr or not repeated["full"] or not original["full"] or not repeated["group"].endswith("repeat")
            or original["group"]!=repeated["group"].replace("repeat","holdout")
            or fr["source_sha"]!=fingerprint(original) or fr["repeat_of"]!=original["previous_freeze"]):
        raise ValueError("稳定性面板与原留验指纹不符")
    baseline={r["key"]:r for p in reference for r in load(p)[2]}
    panels={}
    for p in paths:
        for row in load(p)[2]:
            original_key=row["pair"].rsplit("-rep",1)[0]+"-"+row["arm"]
            old=baseline[original_key]
            if row["material_sha"]!=old["material_sha"]: raise ValueError("重复材料不一致")
            panel=panels.setdefault(original_key,dict(arm=row["arm"],strata=old["strata"],successes=[old["strict"]]))
            panel["successes"].append(row["strict"])
    if not panels or any(len(p["successes"])!=3 for p in panels.values()):
        raise ValueError("面板必须包含三次完整运行")
    summary={}
    for arm in sorted({p["arm"] for p in panels.values()}):
        values=[p["successes"] for p in panels.values() if p["arm"]==arm]
        summary[arm]=dict(materials=len(values),pass3=sum(all(v) for v in values),successful_runs=sum(sum(v) for v in values),runs=3*len(values))
    return dict(reference_sha=fingerprint(original),summary=summary,materials=panels)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("paths",type=Path,nargs="+")
    p.add_argument("--out",type=Path,required=True,help="新的分析 JSON 路径")
    p.add_argument("--freeze",type=Path,help="通过推进条件时生成新的冻结 JSON")
    p.add_argument("--repeat-freeze",type=Path,help="从合格留验冻结两次额外复测")
    p.add_argument("--reference",type=Path,nargs="+",help="重复面板对应的原始留验复核包")
    a = p.parse_args()
    result = merge(a.paths)
    if a.out.exists():
        raise FileExistsError(a.out)
    if a.reference:
        result["stability"]=repeat_panel(a.paths,a.reference)
    atomic(a.out,result)
    print(result["group"],result["n"],"full",result["full"],result["decision"])
    if a.freeze:
        freeze(result,a.freeze)
    if a.repeat_freeze:
        freeze(result,a.repeat_freeze,repeat=True)


if __name__=="__main__":
    main()
