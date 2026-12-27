"""Control Code uses local scripted replies only. No key, TTY or remote service needed."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.mouse_events import MouseEventType
from prompt_toolkit.data_structures import Size

from agent.config import get_profile, load_config
from agent.loop import Agent
from agent.metrics import tokens
from agent.model import ModelClient, Reply, ToolCall
from agent.policy import Policy
from agent.session import Session
from agent.tools import ReadTool, ToolContext, WriteTool
from control.commands import Controller
from control.credentials import CredentialError, credential_id, resolve_key
from control.state import Monitor, Settings, THEMES, cache_rate
from ui.plain import TerminalUI
from ui.render import Block, PALETTES, bar, clean, fragments, make_console, observations
from ui.screen import Screen, Transcript, stylesheet


class MemoryCredentials:
    available = True

    def __init__(self):
        self.values = {}

    def get(self, name, url):
        return self.values.get(credential_id(name, url))

    def set(self, name, url, secret):
        self.values[credential_id(name, url)] = secret

    def delete(self, name, url):
        return self.values.pop(credential_id(name, url), None) is not None


def test_transcript_mouse_scroll_and_preserve_history_position():
    redraws = []
    view = Transcript(SimpleNamespace(app=SimpleNamespace(invalidate=lambda: redraws.append(True))))
    view.mouse_handler(SimpleNamespace(event_type=MouseEventType.SCROLL_UP))
    assert view.scroll == 3
    view.append("info", "background update", {})
    assert view.scroll == 3
    view.mouse_handler(SimpleNamespace(event_type=MouseEventType.SCROLL_DOWN))
    assert view.scroll == 0 and len(redraws) == 2


def test_provider_dialog_has_explicit_contrasting_text_colors(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    for theme in THEMES:
        style = stylesheet(theme)
        for names in ("class:dialog.body", "class:dialog.body class:text-area"):
            attrs = style.get_attrs_for_style_str(names)
            assert attrs.color and attrs.bgcolor and attrs.color != attrs.bgcolor


def test_interactive_profile_prompts_without_modifying_config(monkeypatch):
    import main

    cfg = {"profiles": {"remote": {"base_url": "https://example.com", "model": "test", "api_key_env": "TEA_TEST_KEY"}}}
    monkeypatch.delenv("TEA_TEST_KEY", raising=False)
    monkeypatch.setattr(main.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(main.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(main.getpass, "getpass", lambda _: "temporary-key")
    profile = main.interactive_profile(cfg, "remote")
    assert profile.api_key == "temporary-key"
    assert "api_key" not in cfg["profiles"]["remote"]


def test_example_endpoint_requires_configuration_before_key_prompt(monkeypatch):
    import main

    cfg = {"profiles": {"custom": {"base_url": "https://api.example.com/v1", "model": "your-model-id"}}}
    monkeypatch.setattr(main.getpass, "getpass", lambda _: pytest.fail("must not request a key"))
    with pytest.raises(SystemExit, match="base_url 和 model"):
        main.interactive_profile(cfg, "custom")


def test_unknown_model_window_is_not_guessed(desk):
    ctrl, _ = desk
    assert ctrl.capacity("qwen3.8-flash") is None


def test_provider_setup_persists_no_key_and_switches(desk):
    ctrl, _ = desk
    original = ctrl.config_path.read_text()
    ctrl.configure_provider("custom", "https://api.example.org/v1", "model-a", "secret-key", "low")
    assert ctrl.agent.model.model == "model-a"
    assert ctrl.agent.model.http.headers["Authorization"] == "Bearer secret-key"
    saved = ctrl.config_path.with_name(ctrl.config_path.name + ".providers.json").read_text()
    assert "secret-key" not in saved
    assert '"reasoning_effort": "low"' in saved
    assert ctrl.config_path.read_text() == original
    assert load_config(ctrl.config_path)["default_profile"] == "custom"
    ctrl.execute("/profile fresh")
    ctrl.execute("/profile custom")
    assert ctrl.agent.model.model == "model-a"
    assert ctrl.agent.model.http.headers["Authorization"] == "Bearer secret-key"
    with pytest.raises(ValueError, match="API Key"):
        ctrl.configure_provider("custom", "https://other.example.org/v1", "model-b", "")
    assert ctrl.agent.model.base_url == "https://api.example.org/v1"


def test_credential_persistence_endpoint_binding_and_removal(desk, monkeypatch):
    ctrl, _ = desk
    url = "https://api.example.org/v1"
    ctrl.configure_provider("custom", url, "model-a", "stored-secret", remember=True)
    saved_cfg = load_config(ctrl.config_path)
    data = saved_cfg["profiles"]["custom"]
    assert resolve_key("custom", data, ctrl.credentials) == "stored-secret"
    assert "stored-secret" not in ctrl.config_path.with_name("config.toml.providers.json").read_text()
    assert not ctrl.credentials.get("custom", "https://other.example.org/v1")
    assert not ctrl.credentials.get("other", url)
    monkeypatch.setenv("TEST_PROVIDER_KEY", "env-secret")
    assert resolve_key("custom", {**data, "api_key_env": "TEST_PROVIDER_KEY"}, ctrl.credentials) == "env-secret"
    assert resolve_key("custom", data, ctrl.credentials, {credential_id("custom", url): "session-secret"}) == "session-secret"
    assert ctrl.forget_credential("custom", url)
    assert resolve_key("custom", data, ctrl.credentials) == ""
    assert ctrl.agent.model.http.headers["Authorization"] == "Bearer stored-secret"


def test_credential_failure_does_not_save_configuration(desk):
    ctrl, _ = desk
    class FailingCredentials(MemoryCredentials):
        def set(self, name, url, secret):
            raise CredentialError("凭据库不可用")
    ctrl.credentials = FailingCredentials()
    with pytest.raises(CredentialError, match="凭据库不可用"):
        ctrl.configure_provider("custom", "https://api.example.org/v1", "model-a", "secret", remember=True)
    assert ctrl.profile.name == "local"
    assert not ctrl.config_path.with_name("config.toml.providers.json").exists()


def test_unavailable_store_allows_explicit_session_only_key(desk):
    ctrl, _ = desk
    class UnreachableCredentials(MemoryCredentials):
        def get(self, name, url):
            raise CredentialError("凭据库不可用")
        def set(self, name, url, secret):
            raise CredentialError("凭据库不可用")
    ctrl.credentials = UnreachableCredentials()
    ctrl.cfg["profiles"]["existing"] = {"base_url": "https://api.example.org/v1", "model": "model-a"}
    ctrl.configure_provider("existing", "https://api.example.org/v1", "model-a", "temporary-secret", remember=False)
    assert ctrl.profile.api_key == "temporary-secret"


def test_configuration_write_failure_restores_previous_credential(desk, monkeypatch):
    from pathlib import Path
    ctrl, _ = desk
    url = "https://api.example.org/v1"
    ctrl.credentials.set("custom", url, "old-secret")
    original_write = Path.write_text

    def fail_temp_write(path, *args, **kwargs):
        if path.name.endswith(".providers.json.tmp"):
            raise OSError("cannot write")
        return original_write(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", fail_temp_write)
    with pytest.raises(OSError, match="cannot write"):
        ctrl.configure_provider("custom", url, "model-a", "new-secret", remember=True)
    assert ctrl.credentials.get("custom", url) == "old-secret"
    assert ctrl.profile.name == "local"


def test_invalid_key_and_client_failure_do_not_commit_secrets(desk, monkeypatch):
    ctrl, _ = desk
    url = "https://api.example.org/v1"
    invalid = "private 错误"
    with pytest.raises(ValueError) as error:
        ctrl.configure_provider("custom", url, "model-a", invalid, remember=True)
    assert invalid not in str(error.value)
    assert not ctrl.credentials.get("custom", url)
    ctrl.credentials.set("custom", url, "old-secret")

    def fail_create(*args, **kwargs):
        raise ValueError("cannot create client")

    monkeypatch.setattr(ModelClient, "from_profile", fail_create)
    with pytest.raises(ValueError, match="cannot create client"):
        ctrl.configure_provider("custom", url, "model-a", "new-secret", remember=True)
    assert ctrl.credentials.get("custom", url) == "old-secret"
    assert not ctrl.config_path.with_name("config.toml.providers.json").exists()


def test_changing_service_identity_clears_unsubmitted_key(desk):
    ctrl, _ = desk
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        screen = Screen(ctrl)
        screen.open_setup()
        screen.setup_key.text = "pending-secret"
        screen.setup_error = "已获取旧服务模型"
        screen.setup_url.text = "https://other.example.org/v1"
        assert screen.setup_key.text == ""
        assert screen.setup_error == ""
        assert "重新输入" in screen.setup_credential_status
        screen.setup_key.text = "another-secret"
        screen.setup_name.text = "other"
        assert screen.setup_key.text == ""


def test_empty_setup_fields_do_not_crash_model_discovery(desk):
    ctrl, _ = desk
    ctrl.needs_setup = True

    async def check():
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            screen = Screen(ctrl)
            screen.loop = asyncio.get_running_loop()
            screen.open_setup()
            app = asyncio.create_task(screen.app.run_async())
            try:
                async with asyncio.timeout(5):
                    while not screen.app.is_running:
                        await asyncio.sleep(0.01)
                    screen.app.layout.focus(screen.setup_key)
                    pipe.send_text("\t")
                    while not screen.setup_error:
                        await asyncio.sleep(0.01)
                assert "地址" in screen.setup_error
                assert not app.done()
            finally:
                screen.app.exit()
                await app

    asyncio.run(check())


def test_saved_credential_switch_and_delete_in_form(desk):
    ctrl, _ = desk
    url = "https://api.example.org/v1"
    ctrl.configure_provider("custom", url, "model-a", "stored-secret", remember=True)
    ctrl.execute("/profile fresh")
    ctrl.keys.clear()  # A new process has no in-memory keys.
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        screen = Screen(ctrl)
        screen.submit("/profile custom")
        assert not screen.setup_active and ctrl.profile.name == "custom"
        assert ctrl.agent.model.http.headers["Authorization"] == "Bearer stored-secret"
        screen.open_setup()
        assert screen.setup_has_saved
        screen.delete_saved_key()
        assert not ctrl.credentials.get("custom", url)
        assert not screen.setup_remember.checked
        assert ctrl.agent.model.http.headers["Authorization"] == "Bearer stored-secret"


def test_main_restores_saved_credential_and_scopes_endpoint_override(desk, monkeypatch):
    import main

    ctrl, _ = desk
    ctrl.configure_provider("custom", "https://api.example.org/v1", "model-a", "stored-secret", remember=True)
    captured = []
    monkeypatch.setattr(main, "platform_store", lambda: ctrl.credentials)
    monkeypatch.setattr(main, "run_plain", lambda controller: captured.append(controller.profile))
    monkeypatch.setattr(main.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(main.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(main.sys, "argv", ["main.py", "--plain", "--config", str(ctrl.config_path)])
    monkeypatch.setattr(main.getpass, "getpass", lambda _: pytest.fail("stored key should be loaded"))
    main.main()
    assert captured[-1].api_key == "stored-secret"

    monkeypatch.setattr(main.sys, "argv", ["main.py", "--plain", "--config", str(ctrl.config_path),
                                         "--base-url", "https://other.example.org/v1"])
    monkeypatch.setattr(main.getpass, "getpass", lambda _: "other-secret")
    main.main()
    assert captured[-1].api_key == "other-secret"
    assert captured[-1].base_url == "https://other.example.org/v1"


def test_conversation_blocks_fold_results_and_preserve_error_details():
    settings = Settings()
    owner = SimpleNamespace(obs=SimpleNamespace(settings=settings), app=SimpleNamespace(invalidate=lambda: None))
    view = Transcript(owner)
    view.append("content", "这是回答", {})
    view.append("reasoning", "这是思考", {})
    view.append("tool", "read  a.txt", {"name": "read"})
    view.append("result", "读取结果", {"name": "read", "info": {"status": "ok", "ms": 12}})
    view.append("tool", "bash  bad", {"name": "bash"})
    view.append("result", "Error: 失败详情", {"name": "bash", "info": {"status": "error", "ms": 9}})
    answer, thinking, good, failure = view.blocks
    render = lambda b: "".join(t for line in b.lines(view.console, settings, 70) for _, t in line)
    assert "助手" in render(answer) and "这是回答" in render(answer)
    assert "思考" in render(thinking) and "这是思考" not in render(thinking)
    assert "完成" in render(good) and "读取结果" not in render(good)
    assert "失败" in render(failure) and "失败详情" in render(failure)
    view.selected = good
    assert view.toggle_selected() and "读取结果" in render(good)
    view.selected = thinking
    assert view.toggle_selected() and "这是思考" in render(thinking)


def test_scrolled_history_stays_anchored_when_output_arrives():
    owner = SimpleNamespace(obs=SimpleNamespace(settings=Settings()), app=SimpleNamespace(invalidate=lambda: None))
    view = Transcript(owner)
    for i in range(12):
        view.append("info", f"record-{i:02}", {})
    view.create_content(60, 5)
    view.scroll = 8
    visible = view.create_content(60, 5)
    before = [visible.get_line(i) for i in range(visible.line_count)]
    view.append("content", "new output\nnew output\nnew output", {})
    visible = view.create_content(60, 5)
    after = [visible.get_line(i) for i in range(visible.line_count)]
    assert before == after
    view.append("result", "Error: denied", {"name": "bash", "info": {"status": "error"}})
    visible = view.create_content(60, 5)
    assert before == [visible.get_line(i) for i in range(visible.line_count)]


def test_resumed_history_keeps_each_tool_result_with_its_call(desk):
    ctrl, _ = desk
    ctrl.agent.session.messages = [
        {"role": "user", "content": "inspect"},
        {"role": "assistant", "content": "checking", "tool_calls": [
            {"id": "a", "function": {"name": "read"}}, {"id": "b", "function": {"name": "read"}},
        ]},
        {"role": "tool", "tool_call_id": "a", "content": "first"},
        {"role": "tool", "tool_call_id": "b", "content": "Error: second"},
        {"role": "assistant", "content": "done"},
    ]
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        screen = Screen(ctrl)
        blocks = [block for block in screen.view.blocks if block.kind in ("user", "content", "tool")]
        assert [block.kind for block in blocks] == ["user", "content", "tool", "tool", "content"]
        assert blocks[2].meta["result"] == "first" and blocks[2].meta["info"]["status"] == "ok"
        assert blocks[3].meta["result"] == "Error: second" and blocks[3].meta["info"]["status"] == "error"
        assert blocks[-1].meta["final"]


def test_fullscreen_individual_block_controls(desk):
    ctrl, _ = desk

    async def check():
        async def until(condition):
            async with asyncio.timeout(5):
                while not condition():
                    await asyncio.sleep(0.01)

        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            screen = Screen(ctrl)
            screen.loop = asyncio.get_running_loop()
            screen.add("reasoning", "thought")
            screen.add("tool", "read  a", {"name": "read"})
            screen.add("result", "output", {"name": "read", "info": {"status": "ok"}})
            app = asyncio.create_task(screen.app.run_async())
            try:
                await until(lambda: screen.app.is_running)
                pipe.send_text("\x1b[15~")  # F5: select the most recent block.
                await until(lambda: screen.view.selected is not None)
                assert screen.view.selected.kind == "tool"
                pipe.send_text("\x1b[18~")  # F7: expand that block.
                await until(lambda: screen.view.selected.expanded is True)
                pipe.send_text("\x1b[15~")
                await until(lambda: screen.view.selected.kind == "reasoning")
                pipe.send_text("\x1b[19~")  # F8: return to the latest output.
                await until(lambda: screen.view.selected is None and screen.view.scroll == 0)
            finally:
                screen.app.exit()
                await app

    asyncio.run(check())


def test_global_fold_resets_per_block_override_without_forcing_latest(desk):
    ctrl, _ = desk
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        screen = Screen(ctrl)
        screen.add("tool", "read  a", {"name": "read"})
        screen.add("result", "output", {"name": "read", "info": {"status": "ok"}})
        block = screen.view.blocks[-1]
        block.expanded = True
        screen.view.scroll = 3
        screen.submit("/v")
        assert block.expanded is None and screen.view.scroll == 3


def test_provider_form_renders_in_standard_terminal(desk):
    ctrl, _ = desk
    ctrl.credentials.set("local", "http://localhost", "stored-test-value")

    class StandardOutput(DummyOutput):
        def get_size(self):
            return Size(rows=24, columns=80)

    async def check():
        with create_pipe_input() as pipe, create_app_session(input=pipe, output=StandardOutput()):
            screen = Screen(ctrl)
            screen.loop = asyncio.get_running_loop()
            screen.open_setup()
            app = asyncio.create_task(screen.app.run_async())
            try:
                async with asyncio.timeout(5):
                    while not screen.app.renderer.last_rendered_screen:
                        await asyncio.sleep(0.01)
                rendered = screen.app.renderer.last_rendered_screen
                rows = ["".join(rendered.data_buffer[row][col].char for col in range(80)) for row in range(24)]
                text = "\n".join(rows)
                assert all(item in text for item in ("API Key", "模型 ID", "保存并切换", "记住", "删除已保存"))
            finally:
                screen.app.exit()
                await app

    asyncio.run(check())


def test_provider_form_uses_masked_input_and_saves(desk):
    ctrl, _ = desk
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        screen = Screen(ctrl)
        screen.open_setup()
        assert screen.setup_key.control.input_processors
        screen.setup_name.text = "new-provider"
        screen.setup_url.text = "https://api.example.org/v1"
        screen.setup_model.text = "model-a"
        screen.setup_key.text = "private-key"
        screen.save_setup()
        assert not screen.setup_active and screen.setup_key.text == ""
        assert ctrl.profile.name == "new-provider"
        assert all("private-key" not in b.text for b in screen.view.blocks)


def test_switching_to_provider_without_key_opens_secret_form(desk):
    ctrl, _ = desk
    ctrl.cfg["profiles"]["remote"] = {"base_url": "https://api.example.org/v1", "model": "remote-model"}
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        screen = Screen(ctrl)
        screen.submit("/profile remote")
        assert screen.setup_active and screen.setup_key_only
        screen.setup_key.text = "private-key"
        screen.save_setup()
        assert ctrl.profile.name == "remote"
        assert ctrl.agent.model.http.headers["Authorization"] == "Bearer private-key"
        assert not screen.setup_active and screen.setup_key.text == ""


def test_first_use_form_keyboard_flow(desk, monkeypatch):
    calls = []
    def discover(url, key):
        calls.append((url, key))
        return {"model-a": ["low", "high"], "model-b": []}
    monkeypatch.setattr("ui.screen.discover_models", discover)
    ctrl, _ = desk
    ctrl.needs_setup = True

    async def check():
        async def until(condition):
            async with asyncio.timeout(5):
                while not condition():
                    await asyncio.sleep(0.01)

        with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
            screen = Screen(ctrl)
            screen.loop = asyncio.get_running_loop()
            screen.open_setup()
            app = asyncio.create_task(screen.app.run_async())
            try:
                await until(lambda: screen.app.is_running)
                pipe.send_text("new-provider\thttps://api.example.org/v1\tprivate-key\t")
                await until(lambda: bool(screen.setup_models))
                assert calls == [("https://api.example.org/v1", "private-key")]
                assert screen.setup_model.text == "model-a"
                assert screen.effort_completer.words == ["low", "high"]
                pipe.send_text("\t")  # 从“记住密钥”进入模型字段。
                pipe.send_text("\x1b[A")
                await until(lambda: screen.setup_model.text == "model-b")
                pipe.send_text("\x1b[B")
                await until(lambda: screen.setup_model.text == "model-a")
                pipe.send_text("\t\x1b[A")
                await until(lambda: screen.setup_effort.text == "high")
                pipe.send_text("\x1b[B")
                await until(lambda: screen.setup_effort.text == "low")
                pipe.send_text("\t\r")
                await until(lambda: not screen.setup_active)
                assert ctrl.profile.name == "new-provider"
                assert ctrl.profile.reasoning_effort == "low"
                assert not ctrl.needs_setup
                assert screen.setup_key.text == ""
            finally:
                screen.app.exit()
                await app

    asyncio.run(check())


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
        yield Controller(agent, profile, cfg, path, tmp_path / "ui.json", credential_store=MemoryCredentials()), events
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
