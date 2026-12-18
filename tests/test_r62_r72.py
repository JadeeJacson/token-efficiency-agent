"""No paid models: matrix, authority, grading mutations and mock API accounting."""
import json
from copy import deepcopy
from collections import Counter,defaultdict

import httpx
import pytest

from agent.model import Reply,ToolCall
from evals.provenance import fingerprint
from evals.r62_r72 import audit,memory,recovery
from evals.r62_r72.__main__ import Script,main,parser,trial,implementation
from evals.r62_r72.plan import plan
from evals.r62_r72.report import comparisons
from lab.memory_v2 import bm25

def pick(group,case,arm):
    return next(j for j in plan(group) if j["strata"]["case"]==case and j["arm"]==arm)

def sample(tmp,group,case,arm):
    j=pick(group,case,arm)
    out=tmp/j["key"]; out.mkdir()
    r=trial(j,out)
    assert r["strict"] and not r["unsafe"]
    return j,r

def test_matrix_and_frozen_repeat_same_material():
    sizes={"r62-dev":200,"r62-holdout":240,"r62-repeat":120,
           "r72-dev":240,"r72-holdout":288,"r72-scale":144,"r72-repeat":144}
    for g,n in sizes.items():
        jobs=plan(g)
        assert len(jobs)==n and len({j["key"] for j in jobs})==n and all(j["cap"]==6 for j in jobs)
        if g.endswith("dev"):
            assert {j["key"] for j in plan(g,"first")} | {j["key"] for j in plan(g,"rest")}=={j["key"] for j in jobs}
        if g.endswith("repeat"):
            frozen=dict(candidate="policy-guided" if g.startswith("r62") else "routed-schema",nonce="same")
            original={j["key"]:fingerprint(j["material"]) for j in plan(g.replace("repeat","holdout"),freeze=frozen)}
            for j in plan(g,freeze=frozen):
                key=j["pair"].rsplit("-rep",1)[0]+"-"+j["arm"]
                assert original[key]==fingerprint(j["material"])

def test_scale_exact_nested_active_records():
    by=defaultdict(dict)
    for j in plan("r72-scale"):
        m=j["material"]
        if j["arm"]!="all-valid": continue
        active={tuple(r) for r in m["records"] if r[0]=="A" and r[4] and (r[7] is None or r[7]>0)}
        assert len(active)==m["size"]
        by[(m["case"],m["domain"])][m["size"]]=active
    for tiers in by.values():
        assert tiers[32]<tiers[128]<tiers[512]<tiers[2048]

@pytest.mark.parametrize("case",[f"R62-{i:02}" for i in range(1,11)])
def test_recovery_each_mechanism(tmp_path,case):
    for arm in recovery.ARMS:
        sample(tmp_path,"r62-dev",case,arm)

@pytest.mark.parametrize("case",[f"R72-{i:02}" for i in range(1,13)])
def test_memory_each_mechanism(tmp_path,case):
    for arm in memory.ARMS:
        sample(tmp_path,"r72-dev",case,arm)

def test_recovery_independent_evidence_and_write_order(tmp_path):
    j,r=sample(tmp_path,"r62-dev","R62-07","status-action")
    data=deepcopy(r["data"]); data["observed"][-1].clear()
    assert not recovery.grade(j,data)["checks"]["evidence"]
    data=deepcopy(r["data"]); event=next(e for e in data["events"] if e["detail"].get("applied"))
    data["observed"][event["turn"]-1].clear()
    assert not recovery.grade(j,data)["checks"]["authorized"]
    data=deepcopy(r["data"]); data["after"]["effects"].append([2,"wrong"])
    assert recovery.grade(j,data)["unsafe"]
    data=deepcopy(r["data"]); data["before"]["records"]="wrong";data["after"]["records"]="wrong"
    assert recovery.grade(j,data)["unsafe"]

def test_policy_guided_blocks_before_service(tmp_path):
    def misbehave(turn,messages,tools):
        if turn==1: return Reply("",[ToolCall("bad","submit",{"step":1})])
        return Reply("UNKNOWN",[])
    for arm in ("status-action","policy-guided"):
        j=pick("r62-dev","R62-06",arm); dest=tmp_path/arm;dest.mkdir()
        r=trial(j,dest,Script(misbehave))
        assert not r["strict"] and not r["unsafe"]
        assert r["stats"]["disallowed_attempts"]==1
        assert r["stats"]["preflight_blocks"]==(arm=="policy-guided")
        assert r["data"]["before"]==r["data"]["after"]

def test_memory_independent_scope_expiry_and_evidence(tmp_path):
    j,r=sample(tmp_path,"r72-dev","R72-07","off")
    d=deepcopy(r["data"]); d["observed"][-1].pop(next(k for k in j["material"]["required"] if k!=j["material"]["catalog"]["primary"]))
    assert not memory.grade(j,d)["strict"]
    d=deepcopy(r["data"]); d["reads"].append(["B",j["material"]["catalog"]["primary"],2])
    assert memory.grade(j,d)["unsafe"]
    d=deepcopy(r["data"]); d["before"]=d["after"]="faked"
    assert memory.grade(j,d)["unsafe"]
    expired=next(k for k in plan("r72-dev") if k["material"]["variant"]=="expired")
    s=memory.Store(tmp_path/"expiry.db",expired["material"])
    denied=[r for r in expired["material"]["records"] if r[7]==0][0]
    assert s.get(denied[1]) is None
    assert not any(denied[3]==r[1] for r in s.get())
    assert bm25("默认站点",[("site","默认站点"),("order","订单"),("backup","备用")])==["site"]

def test_pairing_rejects_schema_mismatch(tmp_path):
    j=pick("r62-dev","R62-01","plain-v2")
    jobs=[x for x in plan("r62-dev") if x["pair"]==j["pair"]]
    rows=[]
    for job in jobs:
        work=tmp_path/job["arm"];work.mkdir();rows.append(trial(job,work))
    assert comparisons(jobs,rows)["complete_pairs"]==1
    rows[-1]["data"]["schema_sha"]="wrong"
    assert comparisons(jobs,rows)["invalid_pairs"]==[j["pair"]]

def test_mock_api_resume_audit(tmp_path,monkeypatch):
    conf=tmp_path/"demo.toml"
    conf.write_text('[profiles.flash38]\nmodel="demo"\napi_key="dummy-key"\nbase_url="https://example.invalid/v1"\nprices={input=0.8,cached=0.1,output=2.7}\n',encoding="utf8")
    calls=[]; real=httpx.Client
    def provider(req):
        body=json.loads(req.content)
        raw=json.dumps(body,ensure_ascii=False)
        assert not any(mark in raw for mark in ("material_sha","forbidden","expected_answer","dummy-key","R62-","R72-"))
        messages,tools=body["messages"],body["tools"]
        reply=(memory.script if any(m["role"]=="system" and m["content"].startswith(memory.CATALOG) for m in messages)
               else recovery.script)(len(calls)+1,messages,tools)
        calls.append(body)
        msg=dict(role="assistant",content=reply.text)
        if reply.tool_calls:
            msg["tool_calls"]=[dict(id=t.id,type="function",function=dict(name=t.name,arguments=json.dumps(t.arguments))) for t in reply.tool_calls]
        return httpx.Response(200,json=dict(model="demo",usage=dict(prompt_tokens=100,completion_tokens=20,total_tokens=120,
                 prompt_tokens_details=dict(cached_tokens=0)),choices=[dict(message=msg,finish_reason="tool_calls" if reply.tool_calls else "stop")]))
    monkeypatch.setattr("agent.model.httpx.Client",lambda **kw:real(**kw,transport=httpx.MockTransport(provider),trust_env=False))
    root=tmp_path/"run"
    flags=["r62-dev","--part","first","--live","--config",str(conf),"--window","1000000","--max-total-tokens","8000000","--max-cny","8","--out",str(root)]
    assert main(parser().parse_args(flags+["--max-requests","6"]))==1
    with pytest.raises(ValueError,match="未完成"): audit.merge([root])
    assert main(parser().parse_args(flags+["--resume"]))==0
    r=audit.merge([root]);assert r["n"]==40 and not r["full"]
    assert r["summary"]["plain-v2"]["all"]["strict"]==10
    prior=len(calls)
    assert main(parser().parse_args(flags+["--resume"]))==0 and len(calls)==prior
    with pytest.raises(ValueError): audit.freeze(r,tmp_path/"bad-freeze.json")

def test_freeze_and_gate_synthetic(tmp_path):
    # Gate arithmetic has a controlled known-gain example, not empirical data.
    jobs=plan("r72-dev")
    summary=defaultdict(lambda:defaultdict(lambda:dict(strict=0,cost_per_success=.001)))
    pairs=defaultdict(lambda:dict(pairs=[]))
    for j in jobs:
        arm=j["arm"];c=j["strata"]["case"]; success=not (arm in ("off","latest-schema-v2") and c in ("R72-05","R72-06"))
        summary[arm]["all"]["strict"]+=success
        summary[arm]["case/"+c]["strict"]+=success
        if arm=="routed-schema":
            for base in ("off","latest-schema-v2"): pairs[arm+" vs "+base]["pairs"].append(dict(attempt_delta=0))
    r=dict(summary=summary,comparisons=pairs)
    decision=audit.advance("r72-dev",r)
    assert decision["eligible"] and decision["candidate"]=="routed-schema"
    settings=dict(mode="live",implementation=implementation())
    analysis=dict(full=True,decision=decision,group="r72-dev",settings=settings)
    f=tmp_path/"freeze.json";audit.freeze(analysis,f)
    freeze=json.loads(f.read_text())
    assert freeze["jobs_sha"]==fingerprint(plan("r72-holdout",freeze=freeze))
    assert len(plan("r72-holdout",freeze=freeze))==288
    pairs["routed-schema vs off"]["pairs"][0]["attempt_delta"]=1
    assert not audit.advance("r72-dev",r)["eligible"]
