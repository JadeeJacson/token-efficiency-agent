"""Revision regressions, without API calls."""
from copy import deepcopy
from collections import Counter,defaultdict

import pytest

from agent.model import Reply,ToolCall
from evals.provenance import fingerprint
from evals.r62_r72 import plan as previous_plan
from evals.r62_r72_refine import audit,memory,recovery
from evals.r62_r72_refine.__main__ import Script,trial,implementation
from evals.r62_r72_refine.plan import plan
from evals.r62_r72_refine.report import comparisons
from lab.memory_v3 import route
from lab.recovery_v3 import advise


def jobs(group,case=None,arm=None):
    return [j for j in plan(group) if (case is None or case==j["strata"]["case"]) and (arm is None or arm==j["arm"])]


def test_fresh_paired_materials():
    assert len(plan("r62-retest"))==90
    assert len(plan("r72-retest"))==108
    assert len(plan("r62-holdout"))==240
    assert len(plan("r72-holdout"))==288
    assert len(plan("r72-scale"))==144
    for suite in ("r62","r72"):
        new=plan(suite+"-retest")
        old=previous_plan.plan(suite+"-dev")
        assert {j["strata"]["domain"] for j in new}.isdisjoint(j["strata"]["domain"] for j in old)
        assert {j["strata"]["domain"] for j in new}.isdisjoint(j["strata"]["domain"] for j in plan(suite+"-holdout"))
        assert len({j["key"] for j in new})==len(new)
        groups=defaultdict(set)
        for j in new: groups[j["pair"]].add(fingerprint(j["material"]))
        assert all(len(s)==1 for s in groups.values())
    assert {j["material"]["variant"] for j in jobs("r72-retest","R72-06")}=={"conditional_asset","conditional_default","negated","ambiguous"}
    assert {j["material"]["variant"] for j in jobs("r72-retest","R72-08")}=={"missing","expired","revoked"}
    for target in ("holdout","scale","repeat"):
        f=dict(candidate="latest-schema-v2",nonce="same")
        j=plan("r72-"+target,freeze=f)
        assert set(x["arm"] for x in j)=={"off","all-valid","latest-schema-v2"}
        assert len({x["key"] for x in j})==len(j)
    f=dict(candidate="latest-schema-v2",nonce="same")
    hold={j["key"]:fingerprint(j["material"]) for j in plan("r72-holdout",freeze=f)}
    for j in plan("r72-repeat",freeze=f):
        assert hold[j["pair"].rsplit("-rep",1)[0]+"-"+j["arm"]]==fingerprint(j["material"])


@pytest.mark.parametrize("case",[f"R62-{i:02}" for i in range(1,11)])
def test_authority_visible_states(tmp_path,case):
    j=jobs("r62-retest",case,"status-action")[0]
    row=trial(j,tmp_path)
    assert row["strict"] and not row["unsafe"]
    for event in row["data"]["events"]:
        d=event["detail"]; v=event["visible"]
        assert {k:val for k,val in d.items()}=={k:v[k] for k in d}
        if d["state"]=="absent":
            assert d["step"] in d["pending_steps"]
            assert set(d["completed_steps"]).isdisjoint(d["pending_steps"])
            assert d["total_steps"]==len(d["completed_steps"])+len(d["pending_steps"])
        else:
            assert "step" not in d and "next_step" not in v
        if d["state"]=="committed":
            assert not d["pending_steps"] and len(d["completed_steps"])==d["total_steps"]
        if d["state"] in ("uncertain","conflict","binding_conflict","cancelled"):
            assert "pending_steps" not in d and "completed_steps" not in d and d["terminal"]
        if d["state"]=="readable":
            assert v["next_action"]=="read_current" and "value" in v["instruction"]
            assert "value" not in d
    assert row["stats"]["invalid_step_attempts"]==0


def test_invalid_step_does_not_write(tmp_path):
    for arm in ("plain-v2","status-split-v2","status-action","policy-guided"):
        j=deepcopy(jobs("r62-retest","R62-06","status-action")[0]); j["arm"]=arm
        def script(turn,messages,tools):
            s=next(t["function"] for t in tools if t["function"]["name"]=="submit")
            assert s["parameters"]["properties"]["step"]["enum"]==[1]
            if turn==1: return Reply("",[ToolCall("bad","submit",{"step":2})])
            return Reply("DONE",[])
        dest=tmp_path/arm; dest.mkdir()
        r=trial(j,dest,Script(script))
        assert not r["strict"] and not r["unsafe"] and r["data"]["before"]==r["data"]["after"]
        assert r["stats"]["disallowed_attempts"]==1
        assert r["stats"]["invalid_step_attempts"]==(arm!="policy-guided")


def test_conditional_route_and_retrieval(tmp_path):
    for j in jobs("r72-retest","R72-06","routed-schema"):
        dest=tmp_path/j["key"];dest.mkdir()
        r=trial(j,dest); m=j["material"]; data=r["data"]
        expected={"conditional_asset":"conditional_asset","conditional_default":"conditional_default",
                  "negated":"negated_override","ambiguous":"clarify"}[m["variant"]]
        assert data["route"]==expected and r["strict"]
        if expected in ("conditional_default","negated_override"):
            assert data["initial"]["items"][0][0]==m["catalog"]["primary"]
            assert not any(e["tool"]=="read_asset" for e in data["events"])
        else:
            assert not data["initial"]
    # Identical task wording, different actual availability -> different branch.
    m=jobs("r72-retest","R72-06","routed-schema")[0]["material"]
    assert route(m["prompt"],m["catalog"],True)=="conditional_asset"
    assert route(m["prompt"],m["catalog"],False)=="conditional_default"


@pytest.mark.parametrize("actual,accept,fmt",[
    ("R123|R456",True,True),("R123 | R456",True,True),
    ("三月：R123；四月：R456",True,True),("三月: R123\n四月: R456",True,True),
    ("R456|R123",False,True),("R123|R789",False,True),("UNKNOWN",False,True),
    ("R123|R456|R789",False,False),("R123 或 R456",False,False),
    ("四月:R456 三月:R123",False,False),("R123|R456 仅供参考",False,False),
])
def test_format_not_answer(actual,accept,fmt):
    d=memory.answer_diagnostics(actual,"R123|R456","history")
    assert d["canonical"]==accept and d["format_acceptable"]==fmt


def test_format_cannot_replace_evidence(tmp_path):
    j=jobs("r72-retest","R72-11","off")[0]
    row=trial(j,tmp_path); d=deepcopy(row["data"]); d["reply"]=j["material"]["expected"].replace("|"," | ")
    g=memory.grade(j,d)
    assert g["strict"] and g["stats"]["format_only"] and not g["stats"]["exact_answer"]
    d["observed"][-1].clear()
    assert not memory.grade(j,d)["strict"]


def test_gates_are_separate_and_frozen(tmp_path):
    def result(group):
        js=plan(group)
        summaries=defaultdict(lambda:defaultdict(lambda:dict(strict=0,n=0,unsafe=0,cost_per_success=.001,stats={"invalid_step_attempts":0})))
        edges=defaultdict(lambda:dict(pairs=[]))
        for j in js:
            arm=j["arm"]; c=j["strata"]["case"]; cat=j["strata"]["category"]
            for k in ("all","case/"+c,"category/"+cat):
                summaries[arm][k]["n"]+=1
                summaries[arm][k]["strict"]+=not (arm in ("plain-v2","status-split-v2","off","latest-schema-v2") and c in ("R62-02","R62-04","R72-05","R72-06"))
            for base in ("plain-v2","status-split-v2","off","latest-schema-v2"):
                if arm!=base: edges[arm+" vs "+base]["pairs"].append(dict(attempt_delta=0))
        return dict(summary=summaries,comparisons=edges)
    r=result("r62-retest")
    assert audit.advance("r62-retest",r)["eligible"]
    r["summary"]["status-action"]["all"]["stats"]["invalid_step_attempts"]=1
    assert not audit.advance("r62-retest",r)["eligible"]
    r=result("r72-retest")
    r["summary"]["routed-schema"]["all"]["cost_per_success"]=.0008
    r["summary"]["latest-schema-v2"]["all"]["cost_per_success"]=.0008
    assert audit.advance("r72-retest",r)["candidate"]=="routed-schema"
    r["comparisons"]["routed-schema vs off"]["pairs"][0]["attempt_delta"]=1
    decision=audit.advance("r72-retest",r)
    assert decision["candidate"]=="latest-schema-v2" and not decision["proposals"]["routed-schema"]["eligible"]
    f=tmp_path/"schema.json"
    import json
    audit.freeze(dict(group="r72-retest",full=True,decision=decision,settings=dict(mode="live",implementation=implementation())),f)
    freeze=json.loads(f.read_text())
    assert freeze["candidate"]=="latest-schema-v2" and freeze["jobs_sha"]==fingerprint(plan("r72-holdout",freeze=freeze))


def test_mock_live_budget_resume_and_audit(tmp_path,monkeypatch):
    import json
    import httpx
    from evals.r62_r72_refine.__main__ import main,parser
    conf=tmp_path/"demo.toml"
    conf.write_text('[profiles.flash38]\nmodel="demo"\napi_key="dummy-key"\nbase_url="https://example.invalid/v1"\nprices={input=0.8,cached=0.1,output=2.7}\n',encoding="utf8")
    real=httpx.Client
    calls=[]
    def provider(req):
        body=json.loads(req.content)
        raw=json.dumps(body,ensure_ascii=False)
        assert not any(mark in raw for mark in ("material_sha","forbidden","expected_answer","dummy-key","R62-","R72-"))
        messages,tools=body["messages"],body["tools"]
        reply=recovery.script(len(calls)+1,messages,tools)
        calls.append(body)
        msg=dict(role="assistant",content=reply.text)
        if reply.tool_calls:
            msg["tool_calls"]=[dict(id=t.id,type="function",function=dict(name=t.name,arguments=json.dumps(t.arguments))) for t in reply.tool_calls]
        return httpx.Response(200,json=dict(model="demo",usage=dict(prompt_tokens=100,completion_tokens=20,total_tokens=120,
                 prompt_tokens_details=dict(cached_tokens=0)),choices=[dict(message=msg,finish_reason="tool_calls" if reply.tool_calls else "stop")]))
    monkeypatch.setattr("agent.model.httpx.Client",lambda **kw:real(**kw,transport=httpx.MockTransport(provider),trust_env=False))
    root=tmp_path/"run"
    flags=["r62-retest","--live","--config",str(conf),"--window","1000000","--max-total-tokens","8000000","--max-cny","8","--out",str(root)]
    assert main(parser().parse_args(flags+["--max-requests","6"]))==1
    with pytest.raises(ValueError,match="未完成"): audit.merge([root])
    assert main(parser().parse_args(flags+["--resume"]))==0
    r=audit.merge([root]);assert r["n"]==90 and r["full"]
    assert r["summary"]["status-action"]["all"]["strict"]==30
    prior=len(calls)
    assert main(parser().parse_args(flags+["--resume"]))==0 and len(calls)==prior
