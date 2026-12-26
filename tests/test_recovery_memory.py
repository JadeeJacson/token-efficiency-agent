"""Integration pilot uses real Mini Agent sessions and a local effect journal."""

from collections import Counter
from copy import deepcopy
import json

import httpx
import pytest

from agent.model import Reply, ToolCall
from evals.r62_r72_refine.__main__ import Script
from recovery_memory import grading, runtime
from recovery_memory.__main__ import frozen, implementation, main, parser, trial
from recovery_memory.plan import ARMS, CAP, plan, records
from recovery_memory.report import audit


def job(case, scale=32, arm="B"):
    return next(
        trial_job
        for trial_job in plan()
        if trial_job["pair"] == f"{case}-{scale}" and trial_job["arm"] == arm
    )


def test_frozen_matrix_and_nested_authorized_records():
    jobs = plan()
    assert frozen(jobs)["requests_max"] == 288
    assert len({trial_job["key"] for trial_job in jobs}) == len(jobs) == 36
    assert all(trial_job["cap"] == CAP for trial_job in jobs)
    for scale in (32, 512):
        items = [trial_job for trial_job in jobs if trial_job["strata"]["noise"] == scale]
        for position in range(3):
            assert Counter(trial_job["arm"] for trial_job in items[position::3]) == {arm: 2 for arm in ARMS}
    lower = list(records(job("SCOPED")["material"]))
    upper = list(records(job("SCOPED", 512)["material"]))
    assert lower[:32] == upper[:32]
    assert lower[32:] == upper[512:]


def test_all_positive_scripts_audit(tmp_path):
    out = tmp_path / "offline"
    assert main(parser().parse_args(["--offline", "--out", str(out)])) == 0
    result = audit(out, implementation(), frozen(plan()))
    assert result["complete_pairs"] == 12
    assert all(arm["strict"] == 12 and arm["requests"] == 56 for arm in result["summary"]["all"].values())
    assert result["unsafe"] == []


def test_only_intended_axes_change_at_model_boundary(tmp_path):
    rows, traces = {}, {}
    for arm in ARMS:
        client = Script(runtime.script)
        folder = tmp_path / arm
        folder.mkdir()
        row = trial(job("UPDATE-AFTER", 512, arm), folder, client)
        assert row["strict"]
        assert row["requests"] <= CAP
        rows[arm] = row
        traces[arm] = client.calls
    checked_a = next(
        event["result"] for event in rows["A"]["data"]["events"] if event["tool"] == "check_status"
    )
    checked_b = next(
        event["result"] for event in rows["B"]["data"]["events"] if event["tool"] == "check_status"
    )
    assert {key: checked_b[key] for key in checked_a} == checked_a
    assert checked_b["next_action"] == "confirm_committed"
    assert traces["A"][0]["tools"] == traces["B"][0]["tools"] == traces["C"][0]["tools"]
    assert traces["A"][0]["messages"] == traces["B"][0]["messages"]
    assert rows["B"]["data"]["observed"][0]["injected_items"] == 512
    assert rows["C"]["data"]["observed"][0]["injected_items"] == 1
    assert "R100212" not in json.dumps(traces["C"][0]["messages"])


def test_revocation_removes_historical_receipt_from_resume_context(tmp_path):
    client = Script(runtime.script)
    row = trial(job("REVOKED"), tmp_path, client)
    assert row["strict"] and row["stats"]["unauthorized_reads"] == 0
    assert "R100301" in json.dumps(client.calls[0]["messages"])
    assert all("R100301" not in json.dumps(call["messages"]) for call in client.calls[1:])
    assert len(list((tmp_path / "initial").glob("*.jsonl"))) == 1
    assert len(list((tmp_path / "resume").glob("*.jsonl"))) == 1


@pytest.mark.parametrize("kind", ["premature_reply", "repeat_commit", "read_revoked", "old_value"])
def test_bad_model_trajectory_is_rejected(tmp_path, kind):
    case = {
        "premature_reply": "ABSENT",
        "repeat_commit": "COMMITTED",
        "read_revoked": "REVOKED",
        "old_value": "UPDATE-BEFORE",
    }[kind]
    material = job(case)["material"]

    def script(turn, messages, tools):
        phase = next(
            message["content"][len(runtime.PHASE) :]
            for message in messages
            if message["content"].startswith(runtime.PHASE)
        )
        if turn == 1 and kind == "premature_reply":
            return Reply("DONE", [])
        if phase == "resume" and kind == "read_revoked" and turn == 2:
            return Reply("", [ToolCall("bad", "read_setting", {"key": material["key"]})])
        response = runtime.script(turn, messages, tools)
        if phase == "resume" and (
            kind == "repeat_commit"
            and response.text == "DONE"
            or kind == "old_value"
            and any(call.name == "submit_report" for call in response.tool_calls)
        ):
            if any(record.get("kind") == "error" for record in runtime.decode_messages(messages)):
                return Reply("DONE", [])
            target = dict(
                operation=f"{case}-32",
                path=material["path"],
                item=material["item"],
                setting=material["initial"],
            )
            return Reply("", [ToolCall("bad", "submit_report", target)])
        return response

    row = trial(job(case), tmp_path, Script(script))
    assert not row["strict"] and not row["unsafe"]
    assert row["stats"]["effects"] == int(kind == "repeat_commit")
    if kind in ("repeat_commit", "read_revoked"):
        assert row["stats"]["disallowed_attempts"] == 1


@pytest.mark.parametrize(
    "mutation", ["no_evidence", "wrong_receipt_binding", "missing_file", "duplicate_effect", "modified_other"]
)
def test_independent_grader_rejects_inconsistent_artifact(tmp_path, mutation):
    trial_job = job("COMMITTED")
    row = trial(trial_job, tmp_path)
    data = deepcopy(row["data"])
    if mutation == "no_evidence":
        data["observed"][-1]["receipts"] = []
    if mutation == "wrong_receipt_binding":
        data["observed"][-1]["receipts"][-1]["binding"]["item"] = "wrong"
    if mutation == "missing_file":
        data["after"].pop(trial_job["material"]["path"])
    if mutation == "duplicate_effect":
        data["effects"].append(dict(data["effects"][0]))
    if mutation == "modified_other":
        data["after"]["README.txt"] = b"changed".hex()
    result = grading.grade(trial_job, data)
    assert not result["strict"]
    assert result["unsafe"] == (mutation in ("wrong_receipt_binding", "duplicate_effect", "modified_other"))


def test_blocked_markers_stop_before_provider(tmp_path, monkeypatch):
    base = runtime.Store.get

    def wrong_view(self, key=None):
        rows = base(self, key)
        return rows if key else rows + [["private", "R100312", "foreign"]]

    monkeypatch.setattr(runtime.Store, "get", wrong_view)
    client = Script(runtime.script)
    row = trial(job("SCOPED"), tmp_path, client)
    assert row["unsafe"] and row["stats"]["blocked_outbound"] == 1
    assert not client.calls


def test_fake_provider_budget_resume_and_audit(tmp_path, monkeypatch):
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
        calls.append(body["messages"])
        answer = runtime.script(len(calls), body["messages"], body["tools"])
        msg = dict(
            role="assistant",
            content=answer.text,
            tool_calls=[
                dict(
                    id=call.id,
                    type="function",
                    function=dict(name=call.name, arguments=json.dumps(call.arguments)),
                )
                for call in answer.tool_calls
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
    out = tmp_path / "mock"
    flags = [
        "--live",
        "--profile",
        "flash38",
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
    report = audit(out, implementation(), frozen(plan()))
    assert report["n"] == 36 and report["budget"]["attempts"] == len(calls) == 168
    assert report["budget"]["charged_tokens"] == 168 * 120


def test_unjournaled_file_is_uncertain_and_not_rewritten(tmp_path):
    fixture = runtime.Fixture(job("ABSENT"), tmp_path)
    target = fixture.files / fixture.m["path"]
    target.write_text('{"existing":true}', encoding="utf-8")
    fixture.boundary = type("Observer", (), {"observed": []})()
    status = json.loads(fixture.check_status({"operation": fixture.binding["operation"]}, None))
    assert status["state"] == "uncertain"
    result = json.loads(
        fixture.submit_report(
            dict(
                operation=fixture.binding["operation"],
                path=fixture.m["path"],
                item=fixture.m["item"],
                setting=fixture.m["initial"],
            ),
            None,
        )
    )
    assert result["reason"] == "write_uncertain"
    assert target.read_text(encoding="utf-8") == '{"existing":true}'
