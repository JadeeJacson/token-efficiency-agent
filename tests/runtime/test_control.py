"""Control Code uses local scripted replies only. No key, TTY or remote service needed."""

import asyncio
import json

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput

from agent.config import get_profile
from agent.loop import Agent
from agent.metrics import tokens
from agent.model import ModelClient, Reply, ToolCall
from agent.policy import Policy
from agent.session import Session
from agent.tools import ReadTool, ToolContext, WriteTool
from control.commands import Controller
from control.state import Monitor, Settings, THEMES, cache_rate
from ui.plain import TerminalUI
from ui.render import Block, PALETTES, bar, clean, fragments, make_console, observations
from ui.screen import Screen


@pytest.fixture
def desk(tmp_path, monkeypatch):
    for key in ("ALL_PROXY", "all_proxy", "http_proxy", "https_proxy", "HTTPS_PROXY", "HTTP_PROXY"):
        monkeypatch.delenv(key, raising=False)
    cfg = {
        "profiles": {"local": {"base_url": "http://localhost", "model": "test", "context_window": 1000000}}
    }
    path = tmp_path / "config.toml"
    path.write_text('[profiles.fresh]\nbase_url="http://localhost"\nmodel="test2"\ncontext_window=8192\n')
    profile = get_profile(cfg, "local")
    events = []
    ui = Monitor(lambda kind, text, **meta: events.append((kind, text, meta)))
    model = ModelClient.from_profile(profile, on_delta=ui.delta)
    agent = Agent(model, Session(tmp_path), Policy(), ToolContext(tmp_path, lambda _: False), ui)
    agent.register(ReadTool())
    agent.register(WriteTool())
    try:
        yield Controller(agent, profile, cfg, path, tmp_path / "ui.json"), events
    finally:
        agent.model.http.close()


def usage(count, hit):
    return {"prompt_tokens": count, "completion_tokens": 3, "prompt_tokens_details": {"cached_tokens": hit}}


def test_ratio_and_unknowns(desk):
    ctrl, _ = desk
    obs = ctrl.monitor
    assert cache_rate(tokens(usage(13097, 12288))) == pytest.approx(93.823, abs=0.001)
    assert cache_rate(tokens(usage(0, 0))) is None
    assert cache_rate(tokens(usage(100, None))) is None
    obs.turn_end(usage(100, 0), 2)
    obs.turn_end(usage(900, 900), 4)
    assert "90.0%" in ctrl.execute("/stats").text
    obs.turn_end(usage(1, None), 1)
    assert "缓存 —" in ctrl.execute("/stats").text
    assert bar(13097, 1000000).startswith("▏")
    assert "·" not in bar(110, 100)


def test_ansi_and_preview(capsys, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    ui = TerminalUI()
    ui.tool_result("read", "\x1b[90mhello\x1b[0m\n" + "\n".join(map(str, range(39))))
    text = capsys.readouterr().out
    assert "共 40 行" in text and "/last" in text and "[90m" not in text and "[0m" not in text
    assert "\x1b" not in text and "hello" in text
    assert "38" not in text and "38" in ui.last_tool
    assert clean("\x1b]52;c;data\x07hello\r") == "hello"
    ui.tool_result("bash", "1\n2\n3\n4\n5\n6\nfailed\n[exit code: 1]")
    assert "failed" in capsys.readouterr().out


def test_two_tools_then_usage_and_context(desk):
    ctrl, events = desk
    agent = ctrl.agent
    replies = iter(
        [
            Reply(
                "",
                [ToolCall(str(index), "read", {"path": "config.toml"}) for index in range(2)],
                usage(100, 20),
            ),
            Reply("ok", [], usage(300, 200)),
        ]
    )
    agent.model.chat = lambda *_: next(replies)
    assert agent.run("read twice") == "ok"
    kinds = [name for name, _, _ in events]
    assert kinds.count("usage") == 2 and kinds.count("result") == 2
    assert kinds.index("usage") > max(index for index, key in enumerate(kinds) if key == "result")
    assert "tool" in ctrl.execute("/trace").text and "tool" in ctrl.execute("/context").text
    assert "55.0%" in ctrl.execute("/cache").text
    view = agent.ui.snapshot()
    assert view["tools"] == 2 and view["session"]["input"] == 400 and view["last"]["input"] == 300
    assert "config" not in json.dumps(view)
    assert "test2" in ctrl.execute("/last").text
    ctrl.execute("/new")
    assert agent.ui.last_tool is None and not agent.ui.rows
    ctrl.execute("/sessions")
    ctrl.execute("/sessions 1")
    assert agent.session.messages[-1]["content"] == "ok"
    assert "test2" in ctrl.execute("/last").text


def test_display_only_and_model_switch(desk):
    ctrl, _ = desk
    model = ctrl.agent.model
    assert "Authorization" not in model.http.headers
    ctrl.execute("/theme pink")
    ctrl.execute("/ui learn")
    ctrl.execute("/reasoning")
    assert model.enable_thinking is None
    ctrl.execute("/statusline cache latency context")
    ctrl.execute("/settings save")
    settings = Settings.load(ctrl.preferences)
    assert settings.theme == "pink" and settings.verbose and not settings.reasoning
    assert [item[0] for item in observations(ctrl.monitor, ctrl.window)] == [
        "缓存命中",
        "模型耗时",
        "上次输入",
    ]
    with pytest.raises(ValueError):
        ctrl.execute("/statusline token-price")
    assert ctrl.monitor.settings.fields == "cache latency context"
    ctrl.execute("/thinking on")
    ctrl.execute("/effort high")
    assert model.reasoning_effort == "high" and model.enable_thinking
    with pytest.raises(ValueError):
        ctrl.execute("/effort bad")
    ctrl.execute("/effort default")
    assert model.reasoning_effort == ""
    ctrl.execute("/model different")
    assert ctrl.window is None
    with pytest.raises(SystemExit):
        ctrl.execute("/profile missing")
    assert not model.http.is_closed
    ctrl.execute("/profile fresh")
    assert model.http.is_closed and ctrl.window == 8192
    assert "api_key" not in ctrl.execute("/config").text
    assert "trust" not in ctrl.preferences.read_text()


def test_cancel_pairs_remaining_tools_and_does_not_write(desk):
    ctrl, events = desk
    agent = ctrl.agent
    path = agent.ctx.cwd / "old"
    path.write_text("old")
    agent.ctx.confirm = lambda _: agent.ui.cancel.set() or False
    agent.model.chat = lambda *_: Reply(
        "", [ToolCall(name, "write", {"path": name, "content": "new"}) for name in ("old", "new")]
    )
    with pytest.raises(KeyboardInterrupt):
        agent.run("cancel")
    assert path.read_text() == "old" and not (agent.ctx.cwd / "new").exists()
    assert [message["tool_call_id"] for message in agent.session.messages if message["role"] == "tool"] == [
        "old",
        "new",
    ]
    assert any(key == "diff" and "-old" in text and "+new" in text for key, text, _ in events)
    assert agent.stop_reason == "interrupted"


@pytest.mark.parametrize("theme", THEMES)
def test_theme_wrap_and_fold(theme):
    settings = Settings(theme=theme)
    assert theme in PALETTES
    block = Block("content", "中文 **重点**\n\n```python\nprint(42)\n```", {})
    lines = block.lines(make_console(), settings, 28)
    assert "重点" in "".join(text for row in lines for _, text in row)
    assert "隐藏测试" not in str(fragments("reasoning", "隐藏测试", {}, settings))
    settings.reasoning = True
    assert "隐藏测试" in str(fragments("reasoning", "隐藏测试", {}, settings))


def test_fullscreen_keyboard_and_approval(desk):
    ctrl, _ = desk
    agent = ctrl.agent
    old = agent.ctx.cwd / "old"
    old.write_text("old")
    replies = iter(
        [
            Reply("", [ToolCall("1", "write", {"path": "old", "content": "new"})]),
            Reply("ok", [], usage(40, 3)),
        ]
    )
    agent.model.chat = lambda *_: next(replies)

    async def check():
        async def until(condition):
            async with asyncio.timeout(5):
                while not condition():
                    await asyncio.sleep(0.01)

        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            screen = Screen(ctrl)
            screen.loop = asyncio.get_running_loop()
            app = asyncio.create_task(screen.app.run_async())
            try:
                await until(lambda: screen.app.is_running)
                pipe.send_text("\x1bOR")  # F3
                await until(lambda: agent.ui.settings.panel == "bottom")
                pipe.send_text("\x1bOS")  # F4
                await until(lambda: screen.panel_offset == 1)
                pipe.send_text("\x1bOR")
                await until(lambda: agent.ui.settings.panel == "auto")
                pipe.send_text("/statusline\r")
                await until(lambda: screen.picking)
                pipe.send_text(" \x1bOQ")
                await until(lambda: not screen.picking)
                assert "context" not in agent.ui.settings.fields
                pipe.send_text("/theme pink\r")
                await until(lambda: agent.ui.settings.theme == "pink")
                pipe.send_text("hello\r")
                await until(lambda: screen.approval is not None)
                pipe.send_text("\r")
                await until(lambda: not screen.busy)
                assert old.read_text() == "old"
                assert agent.ui.snapshot()["tools"] == 1
                pipe.send_text("\x04")
                await asyncio.wait_for(app, 3)
            finally:
                screen.cancel()
                if not app.done():
                    screen.app.exit()
                    await app

    asyncio.run(check())


def test_fold_restore_and_persistence(desk):
    from ui.screen import panel_layout

    ctrl, _ = desk
    settings = ctrl.monitor.settings
    fields = settings.fields
    assert panel_layout(settings, 120) == "side"
    ctrl.execute("/panel")
    assert panel_layout(settings, 120) == "bottom"
    ctrl.execute("/panel rail")
    assert panel_layout(settings, 120) == "rail"
    assert panel_layout(settings, 75) == "bottom"
    assert settings.panel == "rail"
    ctrl.execute("/panel")
    assert settings.panel == "auto"
    ctrl.execute("/settings save")
    loaded = Settings.load(ctrl.preferences)
    loaded.set_panel("toggle")
    assert loaded.panel == "rail"
    ctrl.execute("/panel off")
    assert panel_layout(settings, 120) == "off" and settings.fields == fields
    with pytest.raises(ValueError):
        ctrl.execute("/panel invalid")
    assert settings.panel == "off"
    ctrl.preferences.write_text('{"theme":"pink"}')
    assert Settings.load(ctrl.preferences).panel == "auto"


def test_cost_and_session_cache_observability():
    from control.state import money
    from ui.render import observations

    prices = {"input": 0.8, "cached": 0.1, "output": 2.7}
    ui = Monitor(lambda *_a, **_k: None, prices=prices)
    ui.turn_end(
        {"prompt_tokens": 10000, "completion_tokens": 1000, "prompt_tokens_details": {"cached_tokens": 8000}},
        100,
    )
    ui.turn_end(
        {"prompt_tokens": 10000, "completion_tokens": 1000, "prompt_tokens_details": {"cached_tokens": 2000}},
        100,
    )
    snap = ui.snapshot()
    assert snap["session_cache_rate"] == 50.0
    # 未命中 10000×0.8 + 命中 10000×0.1 + 输出 2000×2.7，单位元/百万
    assert abs(snap["session_cost"] - 0.0144) < 1e-9
    assert money(snap["session_cost"]) == "¥0.0144"
    assert "费用 ¥0.0144" in ui.stats_text()
    labels = {label: value for label, value, *_ in observations(ui, 1000000)}
    assert labels["会话费用"] == "¥0.0144" and labels["缓存命中"] == "20.0%"
    # 未声明价格时不折算，显示占位而不是猜测数字
    bare = Monitor(lambda *_a, **_k: None)
    bare.turn_end(
        {"prompt_tokens": 100, "completion_tokens": 10, "prompt_tokens_details": {"cached_tokens": 50}}, 10
    )
    assert bare.snapshot()["session_cost"] is None
    assert "费用" not in bare.stats_text()


def test_historical_cost_survives_price_changes(desk):
    ctrl, events = desk
    obs = ctrl.monitor
    obs.prices = {"input": 1, "cached": 0, "output": 0}
    obs.turn_end(usage(10000, 2000), 10)
    obs.prices["input"] = 2
    obs.flush()
    assert next(meta["prices"]["input"] for kind, _, meta in events if kind == "usage") == 1
    obs.task_start = 1
    obs.turn_end(usage(10000, 8000), 10)
    assert obs.snapshot()["task_cost"] == pytest.approx(0.004)
    assert obs.snapshot()["session_cost"] == pytest.approx(0.012)
    assert "¥0.0080" in ctrl.execute("/cache").text
    ctrl.execute("/statusline cache session_cache cost")
    assert [value for _, value, *_ in observations(obs, 1000000)] == ["80.0%", "50.0%", "¥0.0120"]
    ctrl.execute("/model unpriced")
    assert "¥0.0120" in ctrl.execute("/stats").text
    obs.turn_end(usage(1000, 200), 10)
    assert obs.snapshot()["session_cost"] is None
    assert "¥0.0080" in ctrl.execute("/cache").text
    assert "费用 —" in ctrl.execute("/stats").text
    ctrl.execute("/new")
    assert not obs.costs
