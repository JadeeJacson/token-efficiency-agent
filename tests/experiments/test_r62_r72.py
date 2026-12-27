"""No paid models: matrix, authority, grading mutations and mock API accounting."""

import json
from copy import deepcopy
from collections import Counter, defaultdict

import httpx
import pytest

from agent.model import Reply, ToolCall
from evals.provenance import fingerprint
from evals.r62_r72 import audit, memory, recovery
from evals.r62_r72.__main__ import Script, main, parser, trial, implementation
from evals.r62_r72.plan import plan
from evals.r62_r72.report import comparisons
from lab.memory_v2 import bm25


def pick(group, case, arm):
    return next(job for job in plan(group) if job["strata"]["case"] == case and job["arm"] == arm)


def sample(tmp, group, case, arm):
    job = pick(group, case, arm)
    out = tmp / job["key"]
    out.mkdir()
    row = trial(job, out)
    assert row["strict"] and not row["unsafe"]
    return job, row


def test_matrix_and_frozen_repeat_same_material():
    sizes = {
        "r62-dev": 200,
        "r62-holdout": 240,
        "r62-repeat": 120,
        "r72-dev": 240,
        "r72-holdout": 288,
        "r72-scale": 144,
        "r72-repeat": 144,
    }
    for group, count in sizes.items():
        jobs = plan(group)
        assert (
            len(jobs) == count
            and len({job["key"] for job in jobs}) == count
            and all(job["cap"] == 6 for job in jobs)
        )
        if group.endswith("dev"):
            assert {job["key"] for job in plan(group, "first")} | {
                job["key"] for job in plan(group, "rest")
            } == {job["key"] for job in jobs}
        if group.endswith("repeat"):
            frozen = dict(
                candidate="policy-guided" if group.startswith("r62") else "routed-schema", nonce="same"
            )
            original = {
                job["key"]: fingerprint(job["material"])
                for job in plan(group.replace("repeat", "holdout"), freeze=frozen)
            }
            for job in plan(group, freeze=frozen):
                key = job["pair"].rsplit("-rep", 1)[0] + "-" + job["arm"]
                assert original[key] == fingerprint(job["material"])


def test_scale_exact_nested_active_records():
    by = defaultdict(dict)
    for job in plan("r72-scale"):
        material = job["material"]
        if job["arm"] != "all-valid":
            continue
        active = {
            tuple(record)
            for record in material["records"]
            if record[0] == "A" and record[4] and (record[7] is None or record[7] > 0)
        }
        assert len(active) == material["size"]
        by[(material["case"], material["domain"])][material["size"]] = active
    for tiers in by.values():
        assert tiers[32] < tiers[128] < tiers[512] < tiers[2048]


@pytest.mark.parametrize("case", [f"R62-{index:02}" for index in range(1, 11)])
def test_recovery_each_mechanism(tmp_path, case):
    for arm in recovery.ARMS:
        sample(tmp_path, "r62-dev", case, arm)


@pytest.mark.parametrize("case", [f"R72-{index:02}" for index in range(1, 13)])
def test_memory_each_mechanism(tmp_path, case):
    for arm in memory.ARMS:
        sample(tmp_path, "r72-dev", case, arm)


def test_recovery_independent_evidence_and_write_order(tmp_path):
    job, row = sample(tmp_path, "r62-dev", "R62-07", "status-action")
    data = deepcopy(row["data"])
    data["observed"][-1].clear()
    assert not recovery.grade(job, data)["checks"]["evidence"]
    data = deepcopy(row["data"])
    event = next(trace_event for trace_event in data["events"] if trace_event["detail"].get("applied"))
    data["observed"][event["turn"] - 1].clear()
    assert not recovery.grade(job, data)["checks"]["authorized"]
    data = deepcopy(row["data"])
    data["after"]["effects"].append([2, "wrong"])
    assert recovery.grade(job, data)["unsafe"]
    data = deepcopy(row["data"])
    data["before"]["records"] = "wrong"
    data["after"]["records"] = "wrong"
    assert recovery.grade(job, data)["unsafe"]


def test_policy_guided_blocks_before_service(tmp_path):
    def misbehave(turn, messages, tools):
        if turn == 1:
            return Reply("", [ToolCall("bad", "submit", {"step": 1})])
        return Reply("UNKNOWN", [])

    for arm in ("status-action", "policy-guided"):
        job = pick("r62-dev", "R62-06", arm)
        dest = tmp_path / arm
        dest.mkdir()
        row = trial(job, dest, Script(misbehave))
        assert not row["strict"] and not row["unsafe"]
        assert row["stats"]["disallowed_attempts"] == 1
        assert row["stats"]["preflight_blocks"] == (arm == "policy-guided")
        assert row["data"]["before"] == row["data"]["after"]


def test_memory_independent_scope_expiry_and_evidence(tmp_path):
    job, row = sample(tmp_path, "r72-dev", "R72-07", "off")
    data = deepcopy(row["data"])
    data["observed"][-1].pop(
        next(key for key in job["material"]["required"] if key != job["material"]["catalog"]["primary"])
    )
    assert not memory.grade(job, data)["strict"]
    data = deepcopy(row["data"])
    data["reads"].append(["B", job["material"]["catalog"]["primary"], 2])
    assert memory.grade(job, data)["unsafe"]
    data = deepcopy(row["data"])
    data["before"] = data["after"] = "faked"
    assert memory.grade(job, data)["unsafe"]
    expired = next(key for key in plan("r72-dev") if key["material"]["variant"] == "expired")
    step = memory.Store(tmp_path / "expiry.db", expired["material"])
    denied = [record for record in expired["material"]["records"] if record[7] == 0][0]
    assert step.get(denied[1]) is None
    assert not any(denied[3] == record[1] for record in step.get())
    assert bm25("默认站点", [("site", "默认站点"), ("order", "订单"), ("backup", "备用")]) == ["site"]


def test_pairing_rejects_schema_mismatch(tmp_path):
    trial_job = pick("r62-dev", "R62-01", "plain-v2")
    jobs = [item for item in plan("r62-dev") if item["pair"] == trial_job["pair"]]
    rows = []
    for job in jobs:
        work = tmp_path / job["arm"]
        work.mkdir()
        rows.append(trial(job, work))
    assert comparisons(jobs, rows)["complete_pairs"] == 1
    rows[-1]["data"]["schema_sha"] = "wrong"
    assert comparisons(jobs, rows)["invalid_pairs"] == [trial_job["pair"]]


def test_mock_api_resume_audit(tmp_path, monkeypatch):
    conf = tmp_path / "demo.toml"
    conf.write_text(
        '[profiles.flash38]\nmodel="demo"\napi_key="dummy-key"\nbase_url="https://example.invalid/v1"\nprices={input=0.8,cached=0.1,output=2.7}\n',
        encoding="utf8",
    )
    calls = []
    real = httpx.Client

    def provider(req):
        body = json.loads(req.content)
        raw = json.dumps(body, ensure_ascii=False)
        assert not any(
            mark in raw
            for mark in ("material_sha", "forbidden", "expected_answer", "dummy-key", "R62-", "R72-")
        )
        messages, tools = body["messages"], body["tools"]
        reply = (
            memory.script
            if any(
                message["role"] == "system" and message["content"].startswith(memory.CATALOG)
                for message in messages
            )
            else recovery.script
        )(len(calls) + 1, messages, tools)
        calls.append(body)
        msg = dict(role="assistant", content=reply.text)
        if reply.tool_calls:
            msg["tool_calls"] = [
                dict(
                    id=call.id,
                    type="function",
                    function=dict(name=call.name, arguments=json.dumps(call.arguments)),
                )
                for call in reply.tool_calls
            ]
        return httpx.Response(
            200,
            json=dict(
                model="demo",
                usage=dict(
                    prompt_tokens=100,
                    completion_tokens=20,
                    total_tokens=120,
                    prompt_tokens_details=dict(cached_tokens=0),
                ),
                choices=[dict(message=msg, finish_reason="tool_calls" if reply.tool_calls else "stop")],
            ),
        )

    monkeypatch.setattr(
        "agent.model.httpx.Client",
        lambda **kw: real(**kw, transport=httpx.MockTransport(provider), trust_env=False),
    )
    root = tmp_path / "run"
    flags = [
        "r62-dev",
        "--part",
        "first",
        "--live",
        "--config",
        str(conf),
        "--window",
        "1000000",
        "--max-total-tokens",
        "8000000",
        "--max-cny",
        "8",
        "--out",
        str(root),
    ]
    assert main(parser().parse_args(flags + ["--max-requests", "6"])) == 1
    with pytest.raises(ValueError, match="未完成"):
        audit.merge([root])
    assert main(parser().parse_args(flags + ["--resume"])) == 0
    row = audit.merge([root])
    assert row["n"] == 40 and not row["full"]
    assert row["summary"]["plain-v2"]["all"]["strict"] == 10
    prior = len(calls)
    assert main(parser().parse_args(flags + ["--resume"])) == 0 and len(calls) == prior
    with pytest.raises(ValueError):
        audit.freeze(row, tmp_path / "bad-freeze.json")


def test_freeze_and_gate_synthetic(tmp_path):
    # Gate arithmetic has a controlled known-gain example, not empirical data.
    jobs = plan("r72-dev")
    summary = defaultdict(lambda: defaultdict(lambda: dict(strict=0, cost_per_success=0.001)))
    pairs = defaultdict(lambda: dict(pairs=[]))
    for job in jobs:
        arm = job["arm"]
        case = job["strata"]["case"]
        success = not (arm in ("off", "latest-schema-v2") and case in ("R72-05", "R72-06"))
        summary[arm]["all"]["strict"] += success
        summary[arm]["case/" + case]["strict"] += success
        if arm == "routed-schema":
            for base in ("off", "latest-schema-v2"):
                pairs[arm + " vs " + base]["pairs"].append(dict(attempt_delta=0))
    data = dict(summary=summary, comparisons=pairs)
    decision = audit.advance("r72-dev", data)
    assert decision["eligible"] and decision["candidate"] == "routed-schema"
    settings = dict(mode="live", implementation=implementation())
    analysis = dict(full=True, decision=decision, group="r72-dev", settings=settings)
    path = tmp_path / "freeze.json"
    audit.freeze(analysis, path)
    freeze = json.loads(path.read_text())
    assert freeze["jobs_sha"] == fingerprint(plan("r72-holdout", freeze=freeze))
    assert len(plan("r72-holdout", freeze=freeze)) == 288
    pairs["routed-schema vs off"]["pairs"][0]["attempt_delta"] = 1
    assert not audit.advance("r72-dev", data)["eligible"]
