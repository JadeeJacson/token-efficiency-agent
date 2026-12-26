"""M05 正式组门禁的离线测试（docs/m05-evaluation-v1.md §6 ①—④）。

只用脚本模型，不调用 API。覆盖：搜索长行预算、S 禁 fetch 与搜索次数、
H 一次有界兜底、P 分页上限、累计交付上限与 read 分页防绕过、
P/S/H 首包预览正文一致、pilot 输入快照无金标字段。
"""

import json
import re
import tomllib
from pathlib import Path

from agent.model import Reply, ToolCall
from agent.session import Session
from evals.matrix import trial
from lab.cases import cases
from lab.options import resolve
from lab.policies import ResultStore, apply_result_policy
from lab.runtime import Experiment

ROOT = Path(__file__).resolve().parent.parent
SUITE = ROOT / "evals" / "suites" / "m05_v1"
LOG = (
    "\n".join(f"line {index} filler" for index in range(300))
    + "\nTARGET code=E42\n"
    + "\n".join(f"tail {index} filler" for index in range(300))
)


def m05_cfg(result, **extra):
    return resolve(
        "base",
        {
            "result": result,
            "limit": 1600,
            "head_percent": 49,
            "delivery_cap": 9000,
            "turns": 12,
            "permission": "declared",
            **extra,
        },
    )


def build(tmp_path, cfg, text=LOG):
    task = {"prompt": "读日志并写 report.json", "files": {"test.log": text}, "writable": ["report.json"]}
    return Experiment(FakeModel(), Session(tmp_path), task, cfg)


class FakeModel:
    model = "fake-m05"

    def chat(self, messages, tools):
        return Reply("done", [], usage={"prompt_tokens": 10, "completion_tokens": 1})


def read_preview(agent):
    visible = agent._execute(ToolCall("r", "read", {"path": "test.log"}), 1)
    ref = re.search(r"result-\d+\.txt", visible).group()
    return visible, ref


def test_search_long_line_stays_within_budget():
    store = ResultStore()
    long_line = "x" * 5000 + " needle " + "y" * 5000
    ref = store.put("head\n" + long_line + "\ntail")
    text, event = store.search(ref, "needle", limit=1600)
    assert len(text) <= 1600
    assert event["hits"] == 1 and event["truncated"] and event["line_truncated"]
    assert "行内截断" in text


def test_preview_body_identical_across_page_search_hybrid():
    bodies = {}
    for mode in ("preview_ref", "preview_ref_search_only", "preview_ref_hybrid"):
        store = ResultStore()
        visible, event = apply_result_policy(
            LOG,
            mode=mode,
            truncate="both",
            limit=1600,
            head_percent=49,
            store=store,
            source="test.log",
            stable_preview=True,
        )
        assert len(visible) <= 1600 and event["ref"]
        bodies[mode] = visible.rsplit("\n[完整结果已暂存为", 1)[0]
    assert len(set(bodies.values())) == 1
    # 短结果不加预览/引用
    visible, event = apply_result_policy(
        "short",
        mode="preview_ref_hybrid",
        truncate="both",
        limit=1600,
        head_percent=49,
        store=ResultStore(),
        source="test.log",
        stable_preview=True,
    )
    assert visible == "short" and event["ref"] is None


def test_search_only_has_no_fetch_and_caps_searches(tmp_path):
    agent = build(tmp_path, m05_cfg("preview_ref_search_only"))
    assert "fetch" not in agent.tools and "search_result" in agent.tools
    _, ref = read_preview(agent)
    denied = agent._execute(ToolCall("f", "fetch", {"path": ref}), 2)
    assert "拒绝" in denied
    for index in range(2):
        out = agent._execute(
            ToolCall(f"s{index}", "search_result", {"path": ref, "query": "TARGET"}), 3 + index
        )
        assert len(out) <= 1600
    third = agent._execute(ToolCall("s2", "search_result", {"path": ref, "query": "TARGET"}), 5)
    assert "次数已用尽" in third
    metrics = agent.policy_metrics()
    assert metrics["search_attempts"] == 2 and metrics["guard_refusals"] == 2
    assert metrics["delivered_chars"] <= 9000


def test_hybrid_one_bounded_fallback(tmp_path):
    agent = build(tmp_path, m05_cfg("preview_ref_hybrid"))
    assert "fetch" in agent.tools and "search_result" in agent.tools
    _, ref = read_preview(agent)
    for index in range(2):
        agent._execute(ToolCall(f"s{index}", "search_result", {"path": ref, "query": "TARGET"}), 2 + index)
    third = agent._execute(ToolCall("s2", "search_result", {"path": ref, "query": "TARGET"}), 4)
    assert "次数已用尽" in third
    before = agent.delivered_chars
    fetched = agent._execute(ToolCall("f1", "fetch", {"path": ref, "offset": 0}), 5)
    # 兜底按累计预算剩余量切一次，总交付不超 9000
    assert len(fetched) <= 9000 - before
    assert agent.delivered_chars <= 9000
    again = agent._execute(ToolCall("f2", "fetch", {"path": ref, "offset": 100}), 6)
    assert "次数已用尽" in again
    metrics = agent.policy_metrics()
    assert metrics["fallback_attempts"] == 1 and metrics["search_attempts"] == 2


def test_page_caps_fetches_under_delivery_cap(tmp_path):
    agent = build(tmp_path, m05_cfg("preview_ref"))
    _, ref = read_preview(agent)
    for index in range(5):
        out = agent._execute(ToolCall(f"f{index}", "fetch", {"path": ref, "offset": index * 100}), 2 + index)
        assert "次数已用尽" not in out
    sixth = agent._execute(ToolCall("f5", "fetch", {"path": ref, "offset": 0}), 7)
    assert "次数已用尽" in sixth
    assert agent.policy_metrics()["fetch_attempts"] == 5


def test_read_paging_refused_and_cumulative_cap(tmp_path):
    agent = build(tmp_path, m05_cfg("inline", truncate="both"))
    paged = agent._execute(ToolCall("r0", "read", {"path": "test.log", "offset": 50}), 1)
    assert "不允许" in paged and "TARGET" not in paged
    for index in range(8):
        agent._execute(ToolCall(f"r{index + 1}", "read", {"path": "test.log"}), 2 + index)
    assert agent.delivered_chars <= 9000
    assert agent.policy_metrics()["delivery_truncations"] >= 1


def test_full_reread_truncated_by_cap(tmp_path):
    text = "\n".join(f"row {index} " + "z" * 60 for index in range(90))  # 编号后约 6k 字符
    agent = build(tmp_path, m05_cfg("inline", truncate="none", limit=9000), text=text)
    first = agent._execute(ToolCall("r1", "read", {"path": "test.log"}), 1)
    assert len(first) < 9000 and "省略" not in first
    agent._execute(ToolCall("r2", "read", {"path": "test.log"}), 2)
    assert agent.delivered_chars <= 9000


def test_m05_matrix_resolves_five_arms():
    raw = tomllib.loads((SUITE / "matrix_m05.toml").read_text(encoding="utf-8"))["variants"]
    assert list(raw) == ["full", "truncate", "page", "search", "hybrid"]
    arms = {label: resolve("base", spec) for label, spec in raw.items()}
    assert all(cfg.delivery_cap == 9000 and cfg.turns == 12 for cfg in arms.values())
    assert arms["search"].result == "preview_ref_search_only"
    assert arms["hybrid"].result == "preview_ref_hybrid"


class PilotProbe:
    """脚本模型：整读后写 insufficient；记录每次模型输入快照。"""

    model = "m05-gate-probe"

    def __init__(self, filename):
        self.filename = filename
        self.snapshots = []

    def chat(self, messages, tools):
        self.snapshots.append(json.dumps({"messages": messages, "tools": tools}, ensure_ascii=False))
        usage = {"prompt_tokens": 100, "completion_tokens": 5}
        if len(self.snapshots) == 1:
            return Reply("", [ToolCall("r", "read", {"path": self.filename})], usage=usage)
        if len(self.snapshots) == 2:
            body = json.dumps({"status": "insufficient"})
            return Reply("", [ToolCall("w", "write", {"path": "report.json", "content": body})], usage=usage)
        return Reply("done", [], usage=usage)


def test_pilot_gate_snapshots_have_no_gold_fields(tmp_path):
    pilot_ids = json.loads((SUITE / "pilot_ids.json").read_text(encoding="utf-8"))
    dev = cases(str(SUITE / "dev.jsonl"), 1)
    pilot = [case for case in dev if case["id"] in set(pilot_ids)]
    assert len(pilot) == 6
    raw = tomllib.loads((SUITE / "matrix_m05.toml").read_text(encoding="utf-8"))["variants"]
    for label in ("full", "truncate", "hybrid"):
        cfg = resolve("base", raw[label])
        for task in pilot:
            probe = PilotProbe(next(iter(task["files"])))
            row = trial(probe, task, cfg, 1, tmp_path / label / task["id"])
            assert row["error"] is None
            assert row["tokens"]["total"]  # 用量记录齐全
            assert row["policy"]["delivered_chars"] <= 9000
            for snapshot in probe.snapshots:
                assert task["id"] not in snapshot
                assert '"outputs"' not in snapshot
                assert task["group"] not in snapshot
