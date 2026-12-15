import csv
import json
import sys
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import httpx
import pytest

from agent.config import Profile, get_profile, load_config
from agent.model import Reply
from lab.decision import Arm, decision, designs, grade, request, run_one, selected
from lab.hard import hard, make
from lab.model_batch import collect
from lab.model_review import compare
from lab.model_score import charge, contrast
from lab.models import load, main


def independent(task, seed):
    project = task["query"].split("。")[0].split()[1]
    ledger = task["files"]["ledger.csv"]
    items = {}
    for row in sorted(csv.DictReader(ledger.splitlines()), key=lambda r: int(r["rev"])):
        if row["project"] == project:
            items[row["id"]] = row
    assert sorted(int(r["row"]) for r in items.values()) == task["evidence"]
    valid = [r for r in items.values() if r["state"] != "void"]
    if task["group"] == "clearing":
        amounts = {}
        for r in valid:
            units = min(9+seed%5, max(int(r["cost"])-int(r["refund"]), 0))
            cents = Decimal(units*int(r["value"]))*Decimal("0.93")
            amounts[r["id"]] = int(cents.quantize(1, rounding=ROUND_HALF_UP))
        return dict(amounts=amounts, total=sum(amounts.values()))
    limit = int(task["query"].split("不超过 ")[1].split("。")[0])
    viable = []
    for mask in range(1, 1 << len(valid)):
        group = [r for i,r in enumerate(valid) if mask & (1 << i)]
        if task["group"] == "portfolio":
            if len(group) != 4 or len({r["kind"] for r in group}) != 3:
                continue
        else:
            times = [n for r in group for n in range(int(r["start"]), int(r["end"]))]
            if len(group) > 5 or len(set(times)) < len(times):
                continue
        cost = sum(int(r["cost"]) for r in group)
        if cost <= limit:
            viable.append(dict(cost=cost, value=sum(int(r["value"]) for r in group),
                               ids=sorted(r["id"] for r in group)))
    return min(viable, key=lambda x: (-x["value"], x["cost"], x["ids"]))


def test_oracle_and_split():
    seen = {"dev": set(), "test": set()}
    for task in hard(16):
        seen[task["split"]].add(task["files"]["ledger.csv"])
        answer = independent(task, int(task["id"].split("-")[-1]))
        assert grade(task, Reply(json.dumps(answer), [], finish_reason="stop"))[0]
        assert not grade(task, Reply(json.dumps(answer), [], finish_reason="length"))[0]
        assert not grade(task, Reply('{"cost":1,'+json.dumps(answer)[1:], [], finish_reason="stop"))[0]
    assert not seen["dev"] & seen["test"]


def test_team_and_fallback():
    task = make("calendar", 0)
    profiles = {m:Profile(m, "", m, "") for m in ("flash","max")}
    sent = []
    def fake(p, body):
        sent.append(body)
        result = ["calendar", json.dumps(task["evidence"]), task["outputs"]["answer.json"]]
        return Reply(result[len(sent)-1], [], finish_reason="stop")
    row = run_one(task, Arm("max", helper="both"), profiles, 8192, fake)
    assert row["passed"] and row["diagnostics"]["recall"] == row["diagnostics"]["precision"] == 1
    assert [b["model"] for b in sent] == ["flash","flash","max"]
    assert [b["enable_thinking"] for b in sent] == [False,False,True]
    assert sent[-1]["messages"][1]["content"].count("\n") == 11
    assert task["outputs"]["answer.json"] not in json.dumps(sent, ensure_ascii=False)
    for bad in ("[]", "[0]", "[true]", "[301]", "[1,1]", "oops"):
        assert selected(task, bad)[1]["fallback"]
    assert selected(task, "[1]")[1]["recall"] < 1


def test_effort_cache_cost():
    assert len(designs("low")["thinking"]) == 8
    p = get_profile({"profiles":{"a":{"base_url":"http://localhost","model":"m","reasoning_effort":"xhigh"}}},"a")
    assert p.reasoning_effort == "xhigh"
    assert "reasoning_effort" not in request("m","off",[],128)
    assert len(designs("low")["budget"]) == 18
    free = request("m", "", [], 128)
    assert free["enable_thinking"] is True and "reasoning_effort" not in free and "thinking_budget" not in free
    assert designs("low", 512)["compare"]["flash"].budget == 512
    body = request("m","low",[],128,budget=256)
    assert body["thinking_budget"] == 256 and "reasoning_effort" not in body
    assert body["enable_thinking"] is True
    for arm in designs("low")["budget"].values():
        sent = request(arm.model, arm.effort, [], 128, arm.budget)
        assert "reasoning_effort" not in sent
        assert sent.get("thinking_budget") == arm.budget


def test_budget_reaches_live_transport():
    # 只测 request() 抓不到漏传：预算必须出现在 run_one 实际发出的请求体里。
    seen = []

    def fake(profile, body):
        seen.append(body)
        return Reply(text='{"ids": [], "total": 0, "rows": []}', tool_calls=[], finish_reason="stop",
                     usage={}, ms=1, first_ms=1)

    arm = Arm("flash", "", budget=320)
    run_one(make("portfolio", 0), arm, {"flash": Profile("flash", "http://x", "m", "k")}, 8192,
           transport=fake)
    assert seen and seen[-1]["thinking_budget"] == 320
    assert "reasoning_effort" not in seen[-1]
    plain = []
    run_one(make("calendar", 0), Arm("flash", "medium"),
            {"flash": Profile("flash", "http://x", "m", "k")}, 8192,
            transport=lambda p, b: (plain.append(b),
                                    Reply(text='{"ids": [], "total": 0, "rows": []}', tool_calls=[],
                                          finish_reason="stop", usage={}, ms=1, first_ms=1))[1])
    assert "thinking_budget" not in plain[-1] and plain[-1]["reasoning_effort"] == "medium"


def test_cli_rejects_effort_with_budget(tmp_path, monkeypatch):
    for extra in (("--study", "compare", "--effort", "low", "--budget", "512"),
                  ("--study", "budget", "--budget", "512"),
                  ("--study", "budget", "--effort", "low")):
        monkeypatch.setattr(sys, "argv", ["models", "--out", str(tmp_path / "x"), "--seeds", "1", *extra])
        with pytest.raises(SystemExit):
            main()
    for layout in ("stable", "dynamic"):
        a,b = [decision(make("calendar", n),Arm("max",layout=layout))[1]["content"] for n in (0,1)]
        assert (a[:8000] == b[:8000]) == (layout == "stable")
    rates = {"m":{"input":10,"output":20,"cached":2}}
    c = dict(requested="m", tokens=dict(input=100,output=50,cached=60))
    assert charge(c,rates) == pytest.approx(1520/1e6)
    c["tokens"]["cached"] = None
    assert charge(c,rates) is None
    assert contrast([dict(id="a",passed=False)]*3,[dict(id="a",passed=True)]*3,{"a":"t"}) == dict(
        improved=1,regressed=0,delta_pp=100,blocks=1,bootstrap95_pp=None)


def invoke(monkeypatch, root, *more):
    monkeypatch.setattr(sys, "argv", ["models","--out",str(root),"--group","portfolio","--seeds","1",*more])
    main()


@pytest.mark.parametrize("study", ["compare","thinking","agent","cache","team"])
def test_transport_resume_batch(tmp_path, monkeypatch, study):
    task = make("portfolio",0)
    answer = task["outputs"]["answer.json"]
    sent = []
    def response(body, msg):
        return dict(model=body["model"], usage=dict(prompt_tokens=50,completion_tokens=10),
                    choices=[dict(message=msg, finish_reason="tool_calls" if msg.get("tool_calls") else "stop")])
    def provider(self, request, *args, **kwargs):
        body = json.loads(request.content)
        sent.append(body)
        msg = dict(content=answer)
        if body["max_tokens"] == 48:
            msg["content"] = "portfolio"
        elif body["max_tokens"] == 512:
            msg["content"] = json.dumps(task["evidence"])
        elif "tools" in body:
            count = sum(m["role"] == "tool" for m in body["messages"])
            if count < 2:
                name, params = ("read",dict(path="ledger.csv")) if not count else (
                    "write",dict(path="answer.json",content=answer))
                msg = dict(content="",tool_calls=[dict(id=str(count), type="function",
                           function=dict(name=name,arguments=json.dumps(params)))])
            else:
                msg["content"] = "done"
        return httpx.Response(200, request=request, json=response(body,msg))
    monkeypatch.setattr(httpx.Client,"send",provider)
    monkeypatch.setenv("DASHSCOPE_API_KEY","test-only-key")
    monkeypatch.setenv("DASHSCOPE_BASE_URL","http://localhost/v1")
    live = tmp_path/"live"
    invoke(monkeypatch,live,"--study",study,"--live")
    n = len(sent)
    invoke(monkeypatch,live,"--study",study,"--live","--resume")
    assert len(sent) == n
    from evals.archive import archive, verify
    copy = archive(live, study, tmp_path / "exports")
    verify(copy)
    assert len(list((copy / "results").glob("*.json"))) == len(load(live/"manifest.json")["jobs"])
    if study == "agent":
        assert len(list(copy.glob("agent/*/traces/*.jsonl"))) == 6
    summary = load(live/"summary.json")
    assert all(s["passed"] == 1 for s in summary["arms"].values())
    assert "test-only-key" not in (live/"manifest.json").read_text(encoding="utf-8")
    if study == "agent":
        assert summary["arms"]["max-both"]["tokens"]["total"] == 300
        assert len(list(live.glob("agent/*/traces/*.jsonl"))) == 6
    if study != "compare":
        return
    batch = tmp_path/"batch"
    invoke(monkeypatch,batch,"--batch")
    assert len(sent) == n
    output = tmp_path/"out.jsonl"
    lines = []
    for path in batch.glob("*.jsonl"):
        req = json.loads(path.read_text(encoding="utf-8"))
        data = response(req["body"],dict(content=answer))
        lines.append(json.dumps(dict(custom_id=req["custom_id"],response=dict(status_code=200,body=data))))
    output.write_text("\n".join(reversed(lines)), encoding="utf-8")
    assert collect(batch,[output])["arms"]["max"]["success"] == 1
    verify(archive(batch, "batch", tmp_path / "exports"))
    assert compare(live,batch)["flash"]["delta_pp"] == 0
    with pytest.raises(ValueError):
        collect(batch,[output,output])
    output.write_text(lines[0], encoding="utf-8")
    with pytest.raises(ValueError):
        collect(batch,[output])


def test_no_dependent_batch(tmp_path,monkeypatch):
    with pytest.raises(SystemExit):
        invoke(monkeypatch,tmp_path/"bad","--batch","--study","team")
    assert not (tmp_path/"bad").exists()


def test_example_qwen_profile_defaults_to_medium(monkeypatch):
    # 默认 profile 不设环境变量时也不能落入服务端自然思考。
    monkeypatch.delenv("QWEN_REASONING_EFFORT", raising=False)
    monkeypatch.setenv("QWEN_API_KEY", "dummy-only")
    cfg = load_config(Path(__file__).parents[1] / "config.example.toml")
    assert get_profile(cfg, "qwen").reasoning_effort == "medium"
    monkeypatch.setenv("QWEN_REASONING_EFFORT", "low")
    assert get_profile(cfg, "qwen").reasoning_effort == "low"
