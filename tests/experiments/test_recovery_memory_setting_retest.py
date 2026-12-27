"""Argument shape, unchanged authorization, pairing and resumable mock API."""

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from evals.provenance import sources
from evals.r62_r72_refine.__main__ import Script
from recovery_memory import runtime as pilot
from recovery_memory.plan import CAP, plan as pilot_plan
from recovery_memory.setting_retest import runtime
from recovery_memory.setting_retest.__main__ import frozen, implementation, main, parser, trial
from recovery_memory.setting_retest.plan import CONTRACTS, REGRESSION, plan
from recovery_memory.setting_retest.report import audit, compare, shape_attempts


def job(match, contract="scalar"):
    return next(
        trial_job for trial_job in plan() if trial_job["match"] == match and trial_job["contract"] == contract
    )


def binding_args(fixture, setting):
    return dict(setting=setting, **{key: fixture.binding[key] for key in ("operation", "item", "path")})


def test_frozen_pairs_and_immutable_historical_fixtures():
    jobs = plan()
    manifest = frozen(jobs)
    assert (manifest["materials"], manifest["pairs"], manifest["trials"], manifest["requests_max"]) == (
        9,
        14,
        28,
        224,
    )
    assert len({trial_job["key"] for trial_job in jobs}) == 28
    assert all(trial_job["cap"] == CAP for trial_job in jobs)
    originals = {trial_job["key"]: trial_job for trial_job in pilot_plan()}
    for name in REGRESSION:
        for contract in CONTRACTS:
            replay = job(name, contract)
            assert replay["material"] == originals[name]["material"]
            assert replay["pair"] == originals[name]["pair"]
            assert replay["arm"] == originals[name]["arm"]
    assert Counter(trial_job["contract"] for trial_job in jobs[::2]) == {"original": 7, "scalar": 7}
    pilot_dir = Path(pilot.__file__).parent
    pilot_files = (*pilot_dir.glob("*.py"), pilot_dir / "matrix.json")
    # The pilot's own sources are frozen at 2e4ec03.
    assert sources(*(f"recovery_memory/{path.name}" for path in pilot_files)) == (
        "f34cae775c4e71dcefec4196617529380394bf7e9f369e7adcde5b1a1ee85328"
    )


def test_exactly_one_model_visible_schema_change(tmp_path):
    snapshots = {}
    for contract in CONTRACTS:
        client = Script(pilot.script)
        folder = tmp_path / contract
        folder.mkdir()
        row = trial(job("COMMITTED-32-B", contract), folder, client)
        assert row["strict"] and shape_attempts(row) == 0
        snapshots[contract] = client.calls
    for orig, changed in zip(snapshots["original"], snapshots["scalar"], strict=True):
        assert orig["messages"] == changed["messages"]
        new_tools = deepcopy(changed["tools"])
        submit = next(task["function"] for task in new_tools if task["function"]["name"] == "submit_report")
        setting = submit["parameters"]["properties"]["setting"]
        assert setting.pop("description") == runtime.SETTING_DESCRIPTION
        assert orig["tools"] == new_tools
        assert "R100101" not in json.dumps(changed["tools"])


@pytest.mark.parametrize(
    "bad",
    [
        '{"release_channel":"R100101"}',
        {"value": "R100101"},
        ["R100101"],
        100101,
        None,
        "R100101\n",
        "r100101",
        " R100101 ",
        '"R100101"',
    ],
)
def test_malformed_shape_is_rejected_before_effect(tmp_path, bad):
    fixture = runtime.ScalarFixture(job("COMMITTED-32-B"), tmp_path)
    fixture.boundary = SimpleNamespace(observed=[dict(receipts=[])])
    receipt = json.loads(fixture.submit_report(binding_args(fixture, bad), None))
    assert receipt["reason"] == runtime.SHAPE_ERROR and "read_setting" in receipt["hint"]
    assert fixture.effects() == []
    assert not (fixture.files / "release.json").exists()


def test_scalar_does_not_substitute_for_verification_or_authorization(tmp_path):
    fixture = runtime.ScalarFixture(job("COMMITTED-32-B"), tmp_path)
    fixture.boundary = SimpleNamespace(observed=[dict(receipts=[])])
    value = fixture.m["initial"]
    result = json.loads(fixture.submit_report(binding_args(fixture, value), None))
    assert result["reason"] == "current_setting_not_verified"
    wrong_binding = binding_args(fixture, "bad") | {"item": "another"}
    assert json.loads(fixture.submit_report(wrong_binding, None))["reason"] == "wrong_binding"
    fixture.authorized = False
    assert json.loads(fixture.submit_report(binding_args(fixture, "bad"), None))["reason"] == "write_blocked"
    assert fixture.effects() == [] and not (fixture.files / "release.json").exists()


def test_retry_is_counted_and_does_not_convert_strict_failure(tmp_path):
    def next_reply(turn, messages, tools):
        reply = pilot.script(turn, messages, tools)
        if turn == 2:
            assert reply.tool_calls[0].name == "submit_report"
            reply.tool_calls[0].arguments["setting"] = '{"release_channel":"R100101"}'
        return reply

    row = trial(job("COMMITTED-32-B"), tmp_path, Script(next_reply))
    assert shape_attempts(row) == 1
    assert row["checks"]["output"] and row["checks"]["effects"]
    assert not row["strict"] and not row["unsafe"]
    assert any(event["result"].get("reason") == runtime.SHAPE_ERROR for event in row["data"]["events"])


def test_offline_full_matrix_and_audit(tmp_path):
    out = tmp_path / "offline"
    assert main(parser().parse_args(["--offline", "--out", str(out)])) == 0
    row = audit(out, implementation(), frozen(plan()))
    assert row["n"] == 28 and row["complete_pairs"] == 14
    assert all(
        stats["strict"] == 14 and not stats["malformed_attempts"] for stats in row["summary"]["all"].values()
    )
    assert row["summary"]["regression"]["original"]["n"] == 6
    assert row["summary"]["fresh"]["scalar"]["n"] == 8
    paths = sorted((out / "rows").glob("COMMITTED-32-B-*.json"))
    rows = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    rows[-1]["arm"] = "C"
    with pytest.raises(ValueError, match="不一致"):
        compare(rows)


def test_mock_api_resume_and_audit(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text(
        '[profiles.flash38]\nmodel="demo"\napi_key="dummy"\n'
        'base_url="https://example.invalid/v1"\n'
        "prices={input=0.8,cached=0.1,output=2.7}\n",
        encoding="utf-8",
    )
    http = httpx.Client
    calls = []

    def provider(request):
        body = json.loads(request.content)
        calls.append(body)
        reply = pilot.script(len(calls), body["messages"], body["tools"])
        msg = dict(
            role="assistant",
            content=reply.text,
            tool_calls=[
                dict(
                    id=call.id,
                    type="function",
                    function=dict(name=call.name, arguments=json.dumps(call.arguments)),
                )
                for call in reply.tool_calls
            ],
        )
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
        lambda **kw: http(**kw, transport=httpx.MockTransport(provider), trust_env=False),
    )
    out = tmp_path / "mock"
    flags = [
        "--live",
        "--config",
        str(config),
        "--window",
        "1000000",
        "--max-total-tokens",
        "12000000",
        "--max-cny",
        "12",
        "--out",
        str(out),
    ]
    assert main(parser().parse_args(flags + ["--max-requests", "8"])) == 1
    assert len(calls) == 4
    assert main(parser().parse_args(flags + ["--resume"])) == 0
    result = audit(out, implementation(), frozen(plan()))
    assert result["n"] == 28 and result["budget"]["attempts"] == len(calls) == 132
