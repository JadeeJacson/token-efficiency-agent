from agent.loop import Agent
from agent.model import ToolCall
from agent.policy import Policy
from agent.presets import workspace
from agent.session import Session
from agent.tools import ToolContext
from control.state import Monitor
from evals.lessons import pages
from ui.cc import Companion, FACES, sprite
from ui.render import PALETTES


def test_control_shares_loop_but_isolates_capabilities(tmp_path):
    ctx = ToolContext(tmp_path, lambda _: False)
    args = None, Session(tmp_path / "sessions"), Policy(trust_mode=True), ctx
    mini, ctrl = workspace(*args, preset="mini"), workspace(*args)
    assert type(mini) is Agent and type(ctrl).run is Agent.run
    assert set(mini.tools) == {"bash", "read", "write"}
    assert set(ctrl.tools) == set(mini.tools) | {"edit", "grep"}
    assert workspace(*args, edit=False, search=False).tools.keys() == mini.tools.keys()
    file = tmp_path / "a.txt"
    file.write_bytes(b"a\r\nb\r\n")
    data = dict(path=file.name, old="a\nb", new="a\nc")
    assert "拒绝" in ctrl._execute(ToolCall("id", "edit", data), 1)
    assert file.read_bytes() == b"a\r\nb\r\n"
    ctrl.tools["edit"].run(data, ctx)
    assert file.read_bytes() == b"a\r\nc\r\n"
    assert "a.txt:2: c" in ctrl.tools["grep"].run({"query": "c"}, ctx)
    assert ctrl.tools["edit"].run(dict(data, old="\n"), ctx).startswith("Error")
    assert ctrl.tools["edit"].run(dict(data, path="../missing"), ctx).startswith("Error")
    ctrl.memory.command("set lang 中文")
    assert not ctrl._extra_context() and not mini._extra_context()
    assert "中文" in workspace(*args, memory=True)._extra_context()[0]["content"]
    ctrl.memory.command("forget lang")
    assert not ctrl.memory.read()


def test_cc_priority_eggs_and_static():
    obs = Monitor(lambda *_a, **_k: None)
    cc = Companion()
    obs.phase = "思考中"
    assert cc.frame(obs, True, None)[0] == "think"
    assert cc.frame(obs, True, object())[0] == "approve"
    obs.phase = "完成"
    obs.last.update(input=100, cached=96)
    cc.finished(obs)
    assert cc.effect == "cache"
    cc.finished(obs)
    cc.finished(obs)
    assert cc.effect == "party"
    assert cc.frame(obs, False, None, cc.since + 91)[0] == "nap"
    obs.settings.animation = False
    assert cc.frame(obs, False, None, cc.since + 91) == ("idle", 0)
    cc.play("demo")
    for index, name in enumerate(FACES):
        # Sample inside the frame. Subtracting fractional clock readings can round below the boundary.
        assert cc.frame(obs, False, None, cc.since + index + 0.5)[0] == name
        for palette in PALETTES.values():
            assert sum(sprite_rows == "▀" for _, sprite_rows in sprite(palette, name, 1)) == 160


def test_numbered_lessons():
    rows = list(pages())
    assert sum(path.parent.name[:2] <= "04" for path, items in rows) == 43
    assert sum(len(items) for path, items in rows if path.parent.name == "05_bridge") == 9
    v2 = [items for path, items in rows if path.parent.name == "06_v2"]
    assert len(v2) == 6
    assert all([item["difficulty"] for item in items] == ["D1", "D2", "D3", "D4"] for items in v2)
    assert sum(len(items) for path, items in rows if path.parent.name == "01_core") == 40


def test_lessons_match_numbered_guide():
    from pathlib import Path
    from json import loads

    root = Path(__file__).resolve().parents[2] / "evals" / "lessons"
    for key, items in pages():
        if key.parent.name in ("01_core", "02_probes"):
            snapshot = loads((root / key).read_text(encoding="utf-8"))
            assert [item["id"] for item in items] == [row["id"] for row in snapshot]
        else:
            assert (root / key.with_suffix(".md")).is_file()
