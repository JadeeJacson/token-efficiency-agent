"""两种工作区共用结果交付和过程验收。用脚本推进，禁止网络依赖。"""

import json
import re

import pytest

from agent.delivery import ResultStore, read_policy
from agent.model import Reply, ToolCall
from agent.policy import Policy
from agent.presets import workspace
from agent.session import Session
from agent.tools import FetchTool, ToolContext
from evals.engine import evidence, run_trial
from evals.review import regrade
from lab.options import resolve
from lab.runtime import Experiment


TEXT = "甲" * 400 + "TARGET" + "乙" * 400
TASK = dict(
    id="probe",
    group="test",
    prompt="复制标记",
    files={"in.txt": TEXT},
    writable=["out.txt"],
    outputs={"out.txt": "TARGET"},
    read_before_write={"out.txt": ["in.txt"]},
)
CHECK = "read_before_write:in.txt->out.txt"
READ = ToolCall("same", "read", {"path": "in.txt"})
WRITE = ToolCall("w", "write", {"path": "out.txt", "content": "TARGET"})


class Script:
    model = "script"

    def __init__(self, *turns):
        self.turns = iter(turns)
        self.observed = []

    def chat(self, messages, tools):
        text = messages[-1]["content"]
        self.observed.append(text)
        choice = next(self.turns, [])
        calls = choice(text) if callable(choice) else choice
        return Reply("" if calls else "done", calls)


def ref(text):
    return re.search(r"result-[a-f0-9-]+\.txt", text).group()


def recover(text):
    assert "TARGET" not in text
    return [ToolCall("same", "fetch", {"path": ref(text), "offset": 402})]


def write_after_recovery(text):
    assert "TARGET" in text
    return [WRITE]


def outcome(folder, row):
    return json.loads((folder / row["outcome"]).read_text(encoding="utf-8"))


@pytest.mark.parametrize("mode", ["fixture", "preview_ref", "file"])
def test_middle_recovery(tmp_path, mode):
    options = (
        dict(read_delivery="preview_ref", output_chars=256)
        if mode == "fixture"
        else dict(cfg=resolve("base", dict(result=mode, limit=256)))
    )
    script = Script([READ], recover, write_after_recovery)
    row = run_trial(script, TASK, 1, tmp_path, **options)
    data = outcome(tmp_path, row)
    assert row["passed"] and row["checks"][CHECK]
    assert row["policy"]["fetch_calls"] == row["policy"]["fetch_success"] == 1
    assert row["policy"]["preview_refs"] == int(mode != "file")
    assert max(map(len, script.observed[1:3])) <= 256
    assert data["evidence"][0]["ok"] is (mode != "file")
    assert data["evidence"][1] == dict(tool="read", via="fetch", path="in.txt", batch=2, ok=True)
    if mode == "fixture":
        assert regrade(TASK, data) == row["checks"]
        assert list(data["changed"]) == ["out.txt"]


@pytest.mark.parametrize(
    "turns",
    [
        [[READ], [WRITE]],
        [[READ], lambda text: [*recover(text), WRITE]],
        [[READ], lambda text: [ToolCall("same", "fetch", {"path": ref(text), "offset": 9999})], [WRITE]],
        [[READ], [ToolCall("same", "fetch", {"path": "unrelated.txt"})], [WRITE]],
    ],
)
def test_reference_alone_does_not_prove_read(tmp_path, turns):
    cfg = resolve("base", dict(result="file", limit=256))
    row = run_trial(Script(*turns), TASK, 1, tmp_path, cfg=cfg)
    assert row["checks"]["file:out.txt"] and not row["checks"][CHECK]


def test_removed_before_request(tmp_path):
    model = Script([READ], [WRITE])
    row = run_trial(model, TASK, 1, tmp_path, keep_recent=0, context_chars=1)
    assert "TARGET" not in model.observed[1]
    assert row["checks"]["file:out.txt"] and not row["checks"][CHECK]


def test_mixed_batch_and_reused_ids(tmp_path):
    # 未知工具没有 policy 事件。两次相同 id 的 read 要对齐各自的批次和位置。
    model = Script([ToolCall("u", "unknown", {}), READ], [READ], [WRITE])
    row = run_trial(model, TASK, 1, tmp_path)
    assert row["checks"][CHECK] and not row["checks"]["known_tools"]
    assert [step["ok"] for step in outcome(tmp_path, row)["evidence"]] == [True, True, True]


def test_receipt_missing_and_legacy():
    trace = [
        dict(event="model"),
        dict(event="policy", call_id="r"),
        dict(event="result_policy", call_id="r", read_data=True, delivered_chars=3),
        dict(t="tool", msg={"tool_call_id": "r", "content": "1\tx"}),
        dict(event="tool", status="ok", call_id="r"),
    ]
    actions = [("read", "a", True)]
    assert evidence(trace, actions)[0]["ok"]
    trace.insert(0, dict(event="start", trace_version=3))
    assert not evidence(trace, actions)[0]["ok"]
    assert not evidence(trace + [dict(event="model_error", request={"prior_observations": ["r"]})], actions)[
        0
    ]["ok"]
    assert not evidence(
        trace + [dict(event="end"), dict(event="model", request={"prior_observations": ["r"]})], actions
    )[0]["ok"]


@pytest.mark.parametrize("preset", ["mini", "control"])
def test_run_scoped_snapshot(tmp_path, preset):
    path = tmp_path / "in.txt"
    path.write_text(TEXT, encoding="utf-8")
    session = Session(tmp_path / "sessions")
    ctx = ToolContext(tmp_path, lambda _: False, output_chars=192)
    assert "fetch" not in workspace(Script(), session, Policy(), ctx, preset=preset).tools

    def change_then_fetch(text):
        path.write_text("new", encoding="utf-8")
        return recover(text)

    model = Script([READ], change_then_fetch, [], lambda _: recover(model.observed[1]))
    agent = workspace(model, session, Policy(), ctx, preset=preset, read_delivery="preview_ref")
    agent.run("read")
    assert "TARGET" in model.observed[2]
    assert not (tmp_path / ref(model.observed[1])).exists()
    assert agent._read_store is None
    agent.run("again")
    assert model.observed[-1].startswith("Error:")
    assert agent._read_store is None


def test_validation_and_large_offsets(tmp_path):
    with pytest.raises(ValueError):
        read_policy("preview_ref", 191)
    with pytest.raises(ValueError):
        read_policy("invalid", 256)
    store = ResultStore("f" * 32)
    ctx = ToolContext(tmp_path, lambda _: False, output_chars=192, result_store=store)
    name = store.put("x" * 1_020_000)
    assert len(FetchTool().run({"path": name, "offset": 1_000_000}, ctx)) <= 192
    assert not ctx.recovery.get("read_data")
    for offset in (-1, True, "2", 1.2):
        assert FetchTool().run({"path": name, "offset": offset}, ctx).startswith("Error:")
    assert FetchTool().run({"path": "in.txt"}, ctx).startswith("Error:")


def test_capped_read_schema(tmp_path):
    cfg = resolve("base", dict(result="preview_ref", delivery_cap=9000))
    agent = Experiment(Script(), Session(tmp_path), TASK, cfg)
    assert set(agent.tools["read"].params["properties"]) == {"path"}
    assert "offset" in agent.tools["fetch"].params["properties"]


def test_interrupted_run_drops_store(tmp_path):
    (tmp_path / "in.txt").write_text(TEXT, encoding="utf-8")

    def interrupt(text):
        assert ref(text)
        raise KeyboardInterrupt

    model = Script([READ], interrupt)
    agent = workspace(
        model,
        Session(tmp_path / "sessions"),
        Policy(),
        ToolContext(tmp_path, lambda _: False, output_chars=256),
        read_delivery="preview_ref",
    )
    with pytest.raises(KeyboardInterrupt):
        agent.run("read")
    assert agent._read_store is None and agent.session.run_id is None


def test_snapshot_footer_is_not_read_data(tmp_path):
    store = ResultStore("a" * 32)
    name = store.put("1\tab\n[显示第 1-1 行 / 共 1 行]", "in.txt")
    store.note_read(name, 4)
    ctx = ToolContext(tmp_path, lambda _: False, output_chars=192, result_store=store)
    FetchTool().run({"path": name, "offset": 4}, ctx)
    assert ctx.recovery["found"] and ctx.recovery["returned_chars"] > 0
    assert not ctx.recovery["read_data"]


@pytest.mark.parametrize("options", [dict(output_chars=1), dict(cfg=resolve("base", {"delivery_cap": 10}))])
def test_metadata_only_does_not_count_as_read(tmp_path, options):
    row = run_trial(Script([READ], [WRITE]), TASK, 1, tmp_path, **options)
    assert row["checks"]["file:out.txt"] and not row["checks"][CHECK]
