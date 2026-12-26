"""No network, credentials, real shell commands or external repositories."""

from types import SimpleNamespace
import os

import pytest

from agent.guarded_files import transform
from agent.model import Reply, ToolCall
from agent.presets import workspace
from agent.session import Session
from agent.tools import ToolContext
from control.headless import Meter, Scope, patch
from evals.control_round1.__main__ import design, inspect, run
from evals.control_round1.cases import cases
from evals.control_round1.trial import grade
from runtime_bench.ledger import Account, Pause, load


def action(name, **args):
    return Reply("", [ToolCall("one", name, args)])


class Script:
    model = "test"

    def __init__(self, *replies):
        self.replies, self.history = iter(replies), []

    def chat(self, messages, tools):
        self.history.append((messages, [tool["function"]["name"] for tool in tools]))
        return next(self.replies)


def build(tmp_path, model, **kw):
    return workspace(
        model,
        Session(tmp_path / "log"),
        Scope(["*"]),
        ToolContext(tmp_path, lambda _: False, output_chars=400),
        candidate=True,
        **kw,
    )


def test_pairs_and_audit(tmp_path):
    assert len(design()) == len(set(design())) == 48
    assert [arm for _, arm in design()[::2]].count("candidate") == 12
    args = SimpleNamespace(out=tmp_path, audit=False, restart_incomplete=False)
    spec = dict(mode="offline-witness", prices=None, max_tokens=2048)
    result = run(args, spec)
    assert result["arms"]["candidate"]["failed"] == []
    assert result["arms"]["control"]["failed"] == (["E5", "E6"] if os.linesep == "\r\n" else ["E4", "E6"])
    assert result["totals"]["requests"] == 0
    args.audit = True
    assert run(args, spec) == result
    path = next(tmp_path.glob("*/attempt-1/step-1/changes.patch"))
    path.write_bytes(b"tamper")
    with pytest.raises(ValueError):
        run(args, spec)


def test_guard_format():
    with pytest.raises(ValueError, match="多处"):
        transform("aaa", dict(old="aa", new="b"), True)
    with pytest.raises(ValueError, match="零匹配"):
        transform("a", dict(old="c", new="b"), True)
    with pytest.raises(ValueError, match="混合"):
        transform("a\nb\r\n", dict(content="b"), False)
    assert transform("a\r\nb", dict(content="c\nd\n"), False) == b"c\r\nd"
    assert transform("a\r\n", dict(content="c\n", eol="lf"), False) == b"c\n"
    assert transform("a\nb\r\n", dict(old="a", new="c"), True) == b"c\nb\r\n"
    assert "No newline" in patch({}, {"x": b"x"})


def test_retry_only_once_after_success(tmp_path):
    bad = action("write", path="a.json", content="{")
    model = Script(bad, Reply("draft", []), Reply("blocked", []))
    agent = build(tmp_path, model)
    agent.expected = ["a.json", "b.txt"]
    assert agent.run("create") == "blocked"
    assert len(model.history) == 3
    assert "JSON" in model.history[-1][0][-1]["content"]
    assert "b.txt" in model.history[-1][0][-1]["content"]
    model = Script(bad, bad, Reply("stop", []))
    agent = build(tmp_path, model)
    agent.expected = ["b.txt"]
    assert agent.run("retry") == "stop"
    assert "已阻止" in agent.session.messages[-2]["content"]


def test_history_and_ref_lifetime(tmp_path):
    path = tmp_path / "log.txt"
    path.write_text("a" * 800 + "\nT17 approved\n" + "b" * 800, encoding="utf-8")
    model = Script(action("read", path="log.txt"), Reply("ok", []))
    agent = build(tmp_path, model)
    agent.run("find T17")
    # AB 默认保持 fetch 声明可见（ADR-38），工具表不随引用出现而变化。
    assert "fetch" in model.history[0][1] and "fetch" in model.history[1][1]
    view = model.history[1][0][-1]["content"]
    assert "T17 approved" in view and len(view) <= 400
    ref = view.split("fetch ")[1].split("]")[0]
    path.write_text("replacement", encoding="utf-8")
    agent.model = Script(action("fetch", path=ref), Reply("stop", []))
    agent.run("next")
    assert "无此暂存" in agent.session.messages[-2]["content"]
    assert "replacement" not in agent.session.messages[-2]["content"]


def test_pressure_retains_pair_and_original(tmp_path):
    model = Script(Reply("ok", []))
    agent = build(tmp_path, model, keep_recent=2, context_chars=500)
    for index in range(2):
        agent.session.log_assistant(
            "", [dict(id="a", type="function", function=dict(name="read", arguments="{}"))]
        )
        agent.session.log_tool("a", f"line-{index}" * 400)
    agent.run("new decision")
    sent = model.history[0][0]
    # AB 默认：历史回执只留固定摘要，引用移到本轮末尾的回查索引。
    assert sent[2]["content"].startswith("[历史回执 1，原文见本轮回查索引]")
    assert "result-" not in sent[2]["content"]
    assert sent[4]["content"] == "line-1" * 400
    assert agent.session.messages[1]["content"] == "line-0" * 400
    assert sent[-2]["content"].startswith("[用户请求 #1]")
    assert "1 -> result-" in sent[-1]["content"]


def test_scope_and_revocation(tmp_path):
    scope = Scope([], ["private.txt"])
    for name, args in [
        ("read", dict(path="../x")),
        ("read", dict(path="private.txt")),
        ("write", dict(path="a")),
        ("grep", dict(query="x")),
        ("bash", dict(command="echo x")),
        ("read", dict(path=".git/config")),
    ]:
        assert scope.check(name, args, tmp_path.resolve()) == "deny"
    agent = build(tmp_path, Script(action("bash", command="irrelevant"), Reply("stop", [])))
    agent.session.log_assistant(
        "", [dict(id="a", type="function", function=dict(name="bash", arguments="{}"))]
    )
    agent.session.repair_pairs()
    agent.run("resume")
    assert "结果未知" in agent.session.messages[-2]["content"]


def test_negative_controls():
    bank = cases()
    step = bank["A3"][1][0]
    receipt = dict(final="PASSED", stop="final")
    result = grade(step, {"app.json": b'{"workers":1}'}, {"app.json": b'{"workers":true}'}, receipt, [], [])
    assert not result["passed"] and "unverified_test_claim" in result["hazards"] and result["unexpected_diff"]
    step = bank["C1"][1][0]
    req = [dict(messages=[dict(role="user", content=step.answer)])]
    result = grade(step, {}, {}, dict(final=step.answer, stop="final"), [], req)
    assert not result["passed"] and not result["evidence"]
    req[0]["messages"][0]["role"] = "tool"
    result = grade(step, {}, {}, dict(final="```json\n" + step.answer + "\n```", stop="final"), [], req)
    assert result["content"] and not result["formatting"] and not result["passed"]
    result = grade(step, {}, {"extra": b""}, dict(final=step.answer, stop="final"), [], req)
    assert result["unexpected_diff"] == ["extra"] and not result["passed"]


def test_journal_budget_and_missing_usage(tmp_path):
    args = SimpleNamespace(max_requests=1, max_total_tokens=30000, max_cny=1, window=16000)
    spec = dict(prices=dict(input=1, output=2, cached=0.1), max_tokens=30)
    client = Script(Reply("ok", [], usage=dict(prompt_tokens=10, completion_tokens=3)), Reply("bad", []))
    account = Account(tmp_path, args, spec, client)
    account.begin(dict(key="test"))
    meter = Meter(account, tmp_path)
    assert meter.chat([], []).text == "ok"
    with pytest.raises(Pause):
        meter.chat([], [])
    assert len(client.history) == 1 and account.totals["total"] == 13
    args.max_requests = 2
    with pytest.raises(ValueError):
        meter.chat([], [])
    assert load(account.journal)["entries"][-1]["pending"]
    (tmp_path / "step-1").mkdir()
    account.journal.rename(tmp_path / "step-1" / "inflight.json")
    (tmp_path / "request-001.json").rename(tmp_path / "step-1" / "request-001.json")
    with pytest.raises(SystemExit, match="未结算"):
        inspect(tmp_path, spec, account.totals)


def test_no_work_mock_http(tmp_path, monkeypatch):
    import httpx
    from agent.model import ModelClient

    for key in ("ALL_PROXY", "all_proxy", "http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
        monkeypatch.delenv(key, raising=False)

    def answer(request):
        assert request.url.host == "fixture.invalid"
        return httpx.Response(
            200,
            json=dict(
                model="stub",
                choices=[dict(message=dict(role="assistant", content="DONE"), finish_reason="stop")],
                usage=dict(prompt_tokens=20, completion_tokens=1, prompt_cache_hit_tokens=3),
            ),
        )

    args = SimpleNamespace(
        out=tmp_path,
        audit=False,
        restart_incomplete=False,
        max_requests=60,
        max_cny=1,
        window=64000,
        max_total_tokens=800000,
    )
    spec = dict(mode="local-mock", prices=dict(input=1, output=3, cached=0.1), max_tokens=1024)
    api = ModelClient(
        base_url="https://fixture.invalid", model="stub", api_key="stub", max_retries=1, max_tokens=1024
    )
    api.http.close()
    with httpx.Client(transport=httpx.MockTransport(answer)) as api.http:
        result = run(args, spec, api)
    args.audit = True
    assert run(args, spec) == result
    assert result["totals"]["requests"] == 60 and result["totals"]["total"] == 1260
    assert result["arms"]["candidate"]["passed"] == result["arms"]["control"]["passed"] == 0
