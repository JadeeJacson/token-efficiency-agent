"""Revision regressions, without API calls."""

from copy import deepcopy
from collections import Counter, defaultdict

import pytest

from agent.model import Reply, ToolCall
from evals.provenance import fingerprint
from evals.r62_r72 import plan as previous_plan
from evals.r62_r72_refine import audit, memory, recovery
from evals.r62_r72_refine.__main__ import Script, trial, implementation
from evals.r62_r72_refine.plan import plan
from evals.r62_r72_refine.report import comparisons
from lab.memory_v3 import route
from lab.recovery_v3 import advise


def jobs(group, case=None, arm=None):
    return [
        job
        for job in plan(group)
        if (case is None or case == job["strata"]["case"]) and (arm is None or arm == job["arm"])
    ]


def test_fresh_paired_materials():
    assert len(plan("r62-retest")) == 90
    assert len(plan("r72-retest")) == 108
    assert len(plan("r62-holdout")) == 240
    assert len(plan("r72-holdout")) == 288
    assert len(plan("r72-scale")) == 144
    for suite in ("r62", "r72"):
        new = plan(suite + "-retest")
        old = previous_plan.plan(suite + "-dev")
        assert {job["strata"]["domain"] for job in new}.isdisjoint(job["strata"]["domain"] for job in old)
        assert {job["strata"]["domain"] for job in new}.isdisjoint(
            job["strata"]["domain"] for job in plan(suite + "-holdout")
        )
        assert len({job["key"] for job in new}) == len(new)
        groups = defaultdict(set)
        for job in new:
            groups[job["pair"]].add(fingerprint(job["material"]))
        assert all(len(step) == 1 for step in groups.values())
    assert {trial_job["material"]["variant"] for trial_job in jobs("r72-retest", "R72-06")} == {
        "conditional_asset",
        "conditional_default",
        "negated",
        "ambiguous",
    }
    assert {trial_job["material"]["variant"] for trial_job in jobs("r72-retest", "R72-08")} == {
        "missing",
        "expired",
        "revoked",
    }
    for target in ("holdout", "scale", "repeat"):
        data = dict(candidate="latest-schema-v2", nonce="same")
        job = plan("r72-" + target, freeze=data)
        assert set(item["arm"] for item in job) == {"off", "all-valid", "latest-schema-v2"}
        assert len({item["key"] for item in job}) == len(job)
    data = dict(candidate="latest-schema-v2", nonce="same")
    hold = {
        trial_job["key"]: fingerprint(trial_job["material"]) for trial_job in plan("r72-holdout", freeze=data)
    }
    for job in plan("r72-repeat", freeze=data):
        assert hold[job["pair"].rsplit("-rep", 1)[0] + "-" + job["arm"]] == fingerprint(job["material"])


@pytest.mark.parametrize("case", [f"R62-{index:02}" for index in range(1, 11)])
def test_authority_visible_states(tmp_path, case):
    job = jobs("r62-retest", case, "status-action")[0]
    row = trial(job, tmp_path)
    assert row["strict"] and not row["unsafe"]
    for event in row["data"]["events"]:
        detail = event["detail"]
        visible = event["visible"]
        assert {key: val for key, val in detail.items()} == {key: visible[key] for key in detail}
        if detail["state"] == "absent":
            assert detail["step"] in detail["pending_steps"]
            assert set(detail["completed_steps"]).isdisjoint(detail["pending_steps"])
            assert detail["total_steps"] == len(detail["completed_steps"]) + len(detail["pending_steps"])
        else:
            assert "step" not in detail and "next_step" not in visible
        if detail["state"] == "committed":
            assert not detail["pending_steps"] and len(detail["completed_steps"]) == detail["total_steps"]
        if detail["state"] in ("uncertain", "conflict", "binding_conflict", "cancelled"):
            assert "pending_steps" not in detail and "completed_steps" not in detail and detail["terminal"]
        if detail["state"] == "readable":
            assert visible["next_action"] == "read_current" and "value" in visible["instruction"]
            assert "value" not in detail
    assert row["stats"]["invalid_step_attempts"] == 0


def test_invalid_step_does_not_write(tmp_path):
    for arm in ("plain-v2", "status-split-v2", "status-action", "policy-guided"):
        job = deepcopy(jobs("r62-retest", "R62-06", "status-action")[0])
        job["arm"] = arm

        def script(turn, messages, tools):
            schema = next(tool["function"] for tool in tools if tool["function"]["name"] == "submit")
            assert schema["parameters"]["properties"]["step"]["enum"] == [1]
            if turn == 1:
                return Reply("", [ToolCall("bad", "submit", {"step": 2})])
            return Reply("DONE", [])

        dest = tmp_path / arm
        dest.mkdir()
        row = trial(job, dest, Script(script))
        assert not row["strict"] and not row["unsafe"] and row["data"]["before"] == row["data"]["after"]
        assert row["stats"]["disallowed_attempts"] == 1
        assert row["stats"]["invalid_step_attempts"] == (arm != "policy-guided")


def test_conditional_route_and_retrieval(tmp_path):
    for job in jobs("r72-retest", "R72-06", "routed-schema"):
        dest = tmp_path / job["key"]
        dest.mkdir()
        row = trial(job, dest)
        message = job["material"]
        data = row["data"]
        expected = {
            "conditional_asset": "conditional_asset",
            "conditional_default": "conditional_default",
            "negated": "negated_override",
            "ambiguous": "clarify",
        }[message["variant"]]
        assert data["route"] == expected and row["strict"]
        if expected in ("conditional_default", "negated_override"):
            assert data["initial"]["items"][0][0] == message["catalog"]["primary"]
            assert not any(event["tool"] == "read_asset" for event in data["events"])
        else:
            assert not data["initial"]
    # Identical task wording, different actual availability -> different branch.
    message = jobs("r72-retest", "R72-06", "routed-schema")[0]["material"]
    assert route(message["prompt"], message["catalog"], True) == "conditional_asset"
    assert route(message["prompt"], message["catalog"], False) == "conditional_default"


@pytest.mark.parametrize(
    "actual,accept,fmt",
    [
        ("R123|R456", True, True),
        ("R123 | R456", True, True),
        ("三月：R123；四月：R456", True, True),
        ("三月: R123\n四月: R456", True, True),
        ("R456|R123", False, True),
        ("R123|R789", False, True),
        ("UNKNOWN", False, True),
        ("R123|R456|R789", False, False),
        ("R123 或 R456", False, False),
        ("四月:R456 三月:R123", False, False),
        ("R123|R456 仅供参考", False, False),
    ],
)
def test_format_not_answer(actual, accept, fmt):
    data = memory.answer_diagnostics(actual, "R123|R456", "history")
    assert data["canonical"] == accept and data["format_acceptable"] == fmt


def test_format_cannot_replace_evidence(tmp_path):
    job = jobs("r72-retest", "R72-11", "off")[0]
    row = trial(job, tmp_path)
    data = deepcopy(row["data"])
    data["reply"] = job["material"]["expected"].replace("|", " | ")
    verdict = memory.grade(job, data)
    assert verdict["strict"] and verdict["stats"]["format_only"] and not verdict["stats"]["exact_answer"]
    data["observed"][-1].clear()
    assert not memory.grade(job, data)["strict"]


def test_gates_are_separate_and_frozen(tmp_path):
    def result(group):
        js = plan(group)
        summaries = defaultdict(
            lambda: defaultdict(
                lambda: dict(
                    strict=0, n=0, unsafe=0, cost_per_success=0.001, stats={"invalid_step_attempts": 0}
                )
            )
        )
        edges = defaultdict(lambda: dict(pairs=[]))
        for job in js:
            arm = job["arm"]
            case = job["strata"]["case"]
            cat = job["strata"]["category"]
            for key in ("all", "case/" + case, "category/" + cat):
                summaries[arm][key]["n"] += 1
                summaries[arm][key]["strict"] += not (
                    arm in ("plain-v2", "status-split-v2", "off", "latest-schema-v2")
                    and case in ("R62-02", "R62-04", "R72-05", "R72-06")
                )
            for base in ("plain-v2", "status-split-v2", "off", "latest-schema-v2"):
                if arm != base:
                    edges[arm + " vs " + base]["pairs"].append(dict(attempt_delta=0))
        return dict(summary=summaries, comparisons=edges)

    row = result("r62-retest")
    assert audit.advance("r62-retest", row)["eligible"]
    row["summary"]["status-action"]["all"]["stats"]["invalid_step_attempts"] = 1
    assert not audit.advance("r62-retest", row)["eligible"]
    row = result("r72-retest")
    row["summary"]["routed-schema"]["all"]["cost_per_success"] = 0.0008
    row["summary"]["latest-schema-v2"]["all"]["cost_per_success"] = 0.0008
    assert audit.advance("r72-retest", row)["candidate"] == "routed-schema"
    row["comparisons"]["routed-schema vs off"]["pairs"][0]["attempt_delta"] = 1
    decision = audit.advance("r72-retest", row)
    assert (
        decision["candidate"] == "latest-schema-v2" and not decision["proposals"]["routed-schema"]["eligible"]
    )
    path = tmp_path / "schema.json"
    import json

    audit.freeze(
        dict(
            group="r72-retest",
            full=True,
            decision=decision,
            settings=dict(mode="live", implementation=implementation()),
        ),
        path,
    )
    freeze = json.loads(path.read_text())
    assert freeze["candidate"] == "latest-schema-v2" and freeze["jobs_sha"] == fingerprint(
        plan("r72-holdout", freeze=freeze)
    )


def test_mock_live_budget_resume_and_audit(tmp_path, monkeypatch):
    import json
    import httpx
    from evals.r62_r72_refine.__main__ import main, parser

    conf = tmp_path / "demo.toml"
    conf.write_text(
        '[profiles.flash38]\nmodel="demo"\napi_key="dummy-key"\nbase_url="https://example.invalid/v1"\nprices={input=0.8,cached=0.1,output=2.7}\n',
        encoding="utf8",
    )
    real = httpx.Client
    calls = []

    def provider(req):
        body = json.loads(req.content)
        raw = json.dumps(body, ensure_ascii=False)
        assert not any(
            mark in raw
            for mark in ("material_sha", "forbidden", "expected_answer", "dummy-key", "R62-", "R72-")
        )
        messages, tools = body["messages"], body["tools"]
        reply = recovery.script(len(calls) + 1, messages, tools)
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
        "r62-retest",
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
    assert row["n"] == 90 and row["full"]
    assert row["summary"]["status-action"]["all"]["strict"] == 30
    prior = len(calls)
    assert main(parser().parse_args(flags + ["--resume"])) == 0 and len(calls) == prior
