"""Material-level balanced plans and frozen repeat panels."""
from . import memory,recovery

SEEDS={g:None for g in ("r62-dev","r62-holdout","r62-repeat","r72-dev","r72-holdout","r72-scale","r72-repeat")}
FOLLOWUP={"r62-dev":"r62-holdout","r72-dev":"r72-holdout","r72-holdout":"r72-scale"}
FROZEN=frozenset(g for g in SEEDS if not g.endswith("dev"))
CANDIDATES={"r62":("status-action","policy-guided"),"r72":("routed-schema",)}
PARTS=("all","first","rest","32","128","512","2048")

def plan(group,part="all",freeze=None):
    suite,split=group.split("-")
    if part!="all" and not (split=="dev" and part in ("first","rest") or split=="scale" and part in ("32","128","512","2048")):
        raise ValueError("part not valid for group")
    f=freeze or {}; nonce=f.get("nonce","offline")
    candidate=f.get("candidate",CANDIDATES[suite][0])
    if candidate not in CANDIDATES[suite]: raise ValueError("invalid candidate")
    module=recovery if suite=="r62" else memory
    arms=module.ARMS if split=="dev" else (("plain-v2","status-split-v2",candidate) if suite=="r62" else
                                        ("off","all-valid",candidate) if split=="scale" else ("off","latest-schema-v2",candidate))
    materials=module.materials("holdout" if split=="repeat" else split,nonce)
    jobs=[]
    for m in materials:
        n=int(m["case"].split("-")[-1]); seed=m["seed"]; noise=m["noise"]
        domain_index=seed-1
        first=domain_index==(n-1)%5
        if split=="dev" and part!="all" and (part=="first")!=first: continue
        if split=="scale" and part!="all" and noise!=int(part): continue
        if split=="repeat" and domain_index not in ((n-1)%8,(n+2)%8): continue
        original=f"{m['case']}-{m['domain']}-n{noise}"
        for rep in (1,2) if split=="repeat" else (0,):
            pair=original+f"-rep{rep}" if rep else original
            rotate=(n+seed+noise+rep)%len(arms)
            for arm in arms[rotate:]+arms[:rotate]:
                jobs.append(dict(key=f"{pair}-{arm}",pair=pair,arm=arm,cap=6,point="R6.2" if suite=="r62" else "R7.2",
                                 strata=dict(case=m["case"],domain=m["domain"],category=m["category"],noise=noise,
                                             repeat=rep,variant=m.get("variant",m.get("kind",""))),material=m))
    return jobs
