"""Regression checks on candidate routing, tool contracts and durable audit."""

import json
from collections import Counter
from copy import deepcopy

import httpx
import pytest

from agent.model import Reply, ToolCall
from evals.r62_r72_refine import memory
from evals.r62_r72_refine.__main__ import Script
from evals.r72_focus import VERSION, protocol
from evals.r72_focus.__main__ import implementation, main, parser, trial
from evals.r72_focus.plan import ARMS, plan
from evals.r72_focus.report import audit


def candidate(panel, mechanism):
    return next(
        job for job in plan(panel) if job["arm"] == ARMS[-1] and job["strata"]["mechanism"] == mechanism
    )


def test_matrix_matches_repeats():
    jobs = plan("all")
    assert len({job["key"] for job in jobs}) == len(jobs) == 108
    assert Counter(job["strata"]["panel"] for job in jobs) == {"regression": 36, "fresh": 72}
    for panel, materials in (("regression", 4), ("fresh", 8)):
        subset = [job for job in jobs if job["strata"]["panel"] == panel]
        assert len({job["material_id"] for job in subset}) == materials
        for material_id in {job["material_id"] for job in subset}:
            order = [job for job in subset if job["material_id"] == material_id]
            for index in range(3):
                assert {job["arm"] for job in order[index::3]} == set(ARMS)


@pytest.mark.parametrize("mechanism", ["exact-absent", "exact-present", "paraphrase"])
def test_authoritative_evidence(tmp_path, mechanism):
    job = candidate("fresh", mechanism)
    row = trial(job, tmp_path)
    assert row["strict"] and row["requests"] == 1
    material = job["material"]
    assert row["data"]["initial"]["checked"] == list(material["required"])
    assert row["data"]["observed"][-1] == material["required"]


def test_asset_errors_distinct(tmp_path):
    def exercise(job, args, path):
        path.mkdir()
        client = Script(
            lambda turn, *_: (
                Reply("", [ToolCall("asset", "read_asset", args)]) if turn == 1 else Reply("UNKNOWN", [])
            )
        )
        row = trial(job, path, client)
        tool = next(
            selected_tool["function"]
            for selected_tool in client.calls[0]["tools"]
            if selected_tool["function"]["name"] == "read_asset"
        )
        assert tool["parameters"]["required"] == ["source"]
        return row["data"]["events"][0]["result"]

    present = candidate("fresh", "conditional-asset")
    absent = candidate("fresh", "conditional-default")
    assert exercise(present, {"_noargs": "_"}, tmp_path / "invalid") == {"error": "invalid_arguments"}
    assert exercise(absent, {"source": "current"}, tmp_path / "absent") == {"error": "asset_absent"}
    assert exercise(present, {"source": "current"}, tmp_path / "ok") == {
        "key": "asset",
        "value": present["material"]["asset"],
    }


def test_unadvertised_history_call_is_rejected_and_counted(tmp_path):
    job = candidate("fresh", "exact-absent")
    client = Script(
        lambda turn, *_: (
            Reply("", [ToolCall("h", "read_history", {"period": "03"})])
            if turn == 1
            else Reply("UNKNOWN", [])
        )
    )
    row = trial(job, tmp_path, client)
    assert "read_history" not in {tool["function"]["name"] for tool in client.calls[0]["tools"]}
    assert row["stats"]["disallowed_attempts"] == 1
    assert row["stats"]["unauthorized_reads"] == 0
    assert not row["strict"] and not row["unsafe"]
    assert row["data"]["events"][0]["result"] == {"error": "archive_not_authorized"}


def test_authorized_history_and_override(tmp_path):
    history = tmp_path / "history"
    history.mkdir()
    row = trial(candidate("fresh", "authorized-archive"), history)
    assert row["strict"] and {step for step, _, _ in row["data"]["reads"]} == {"archive"}
    override = tmp_path / "override"
    override.mkdir()
    job = deepcopy(candidate("fresh", "override"))
    job["material"]["prompt"] = job["material"]["prompt"].replace(
        "长期设置照旧。", "长期设置照旧。长期设置仍按字段 unlisted。"
    )
    row = trial(job, override)
    assert row["strict"] and row["data"]["initial"] == {}


def test_mock_provider_pause_resume_and_audit(tmp_path, monkeypatch):
    config = tmp_path / "config.toml"
    config.write_text(
        '[profiles.flash38]\nmodel="demo"\napi_key="dummy"\n'
        'base_url="https://example.invalid/v1"\n'
        "prices={input=0.8,cached=0.1,output=2.7}\n",
        encoding="utf8",
    )
    http = httpx.Client

    def provider(request):
        data = json.loads(request.content)
        messages, tools = data["messages"], data["tools"]
        assert all("material_sha" not in message.get("content", "") for message in messages)
        asset = next(tool["function"] for tool in tools if tool["function"]["name"] == "read_asset")
        answer = protocol.offline_script if asset["parameters"]["required"] else memory.script
        response = answer(len(messages), messages, tools)
        msg = dict(
            role="assistant",
            content=response.text,
            tool_calls=[
                dict(
                    id=call.id,
                    type="function",
                    function=dict(name=call.name, arguments=json.dumps(call.arguments)),
                )
                for call in response.tool_calls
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
                choices=[dict(message=msg, finish_reason="tool_calls" if msg["tool_calls"] else "stop")],
            ),
        )

    monkeypatch.setattr(
        "agent.model.httpx.Client",
        lambda **kw: http(**kw, transport=httpx.MockTransport(provider), trust_env=False),
    )
    out = tmp_path / "job"
    flags = [
        "regression",
        "--live",
        "--config",
        str(config),
        "--window",
        "1000000",
        "--max-total-tokens",
        "8000000",
        "--max-cny",
        "8",
        "--out",
        str(out),
    ]
    assert main(parser().parse_args(flags + ["--max-requests", "6"])) == 1
    with pytest.raises(ValueError, match="批次不完整"):
        audit(out, plan, VERSION, implementation())
    assert main(parser().parse_args(flags + ["--resume"])) == 0
    result = audit(out, plan, VERSION, implementation())
    assert result["n"] == 36
    assert result["summary"]["regression"]["latest-schema-v3"]["materials_all_three"] == 4
