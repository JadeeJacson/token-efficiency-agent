import json
import re
import sys
from collections import Counter

import pytest

from agent.model import Reply, ToolCall
from evals.report import summary
from lab.cases import cases
from lab.meta import audit
from lab.options import PRESETS, resolve
from lab.policies import ContextPolicy, ResultStore, apply_result_policy, trim_budget
from lab.run import main, trial
from lab.v2 import BRIDGE_IDS, fingerprint, v2_cases


def test_v2_suite_shape_and_meta():
    bridge = cases("bridge", 1)
    assert [task["id"] for task in bridge] == list(BRIDGE_IDS)
    rows = v2_cases(2)
    assert len(rows) == 48
    assert Counter(row["difficulty"] for row in rows) == {"D1": 12, "D2": 12, "D3": 12, "D4": 12}
    assert len({row["family"] for row in rows}) == 6
    assert all(row["split"] == "dev" and row["suite_version"] == "v2.1-dev" for row in rows)
    assert fingerprint(rows) == fingerprint(v2_cases(2))
    for source, count in (("bridge", 1), ("v2", 1)):
        counts, mismatches = audit(cases(source, count))
        assert not mismatches and counts["TP"] and counts["TN"]


def test_old_presets_keep_meaning():
    assert PRESETS["base"].result == "inline"
    assert PRESETS["base"].truncate == "both"
    assert PRESETS["context"].compression == "extract"
    assert PRESETS["team"].worker == "reader"
    with pytest.raises(ValueError):
        resolve("base", {"result": "preview"})
    with pytest.raises(ValueError):
        resolve("base", {"head_percent": 101})


def test_trim_and_preview_recovery():
    text = "a" * 50 + "TARGET" + "b" * 50
    assert trim_budget(text, 200, "none") == text
    for mode in ("head", "tail", "both"):
        assert len(trim_budget(text, 40, mode, 25)) <= 40
    assert "TARGET" not in trim_budget(text, 40, "head")
    assert "TARGET" not in trim_budget(text, 40, "tail")

    store = ResultStore()
    body = "\n".join(f"line {index} needle" if index == 50 else f"line {index}" for index in range(100))
    visible, event = apply_result_policy(
        body,
        mode="preview_ref_search",
        truncate="both",
        limit=300,
        head_percent=50,
        store=store,
        source="test.log",
    )
    assert len(visible) <= 300 and event["ref"] == "result-1.txt"
    assert event["original_chars"] == len(body) and event["omitted_chars"] > 0
    fetched, fetch_event = store.fetch(event["ref"], offset=10**9, limit=100)
    assert fetch_event["found"] and "已到末尾" in fetched
    found, search_event = store.search(event["ref"], "needle", limit=200)
    assert "51\tline 50 needle" in found and search_event["hits"] == 1
    missing, missing_event = ResultStore().search(event["ref"], "needle")
    assert missing.startswith("Error:") and not missing_event["found"]


class SearchModel:
    model = "fake-search"

    def __init__(self, target):
        self.target = target
        self.step = 0

    def chat(self, messages, tools):
        self.step += 1
        if self.step == 1:
            return Reply("", [ToolCall("1", "read", {"path": "test.log"})])
        if self.step == 2:
            ref = re.search(r"result-\d+\.txt", messages[-1]["content"]).group()
            return Reply("", [ToolCall("2", "search_result", {"path": ref, "query": self.target})])
        if self.step == 3:
            code = re.search(rf"{self.target} code=(E\d+)", messages[-1]["content"]).group(1)
            return Reply(
                "",
                [
                    ToolCall(
                        "3",
                        "write",
                        {"path": "report.json", "content": json.dumps({"test": self.target, "code": code})},
                    )
                ],
            )
        return Reply("done", [])


def test_preview_ref_search_trial(tmp_path):
    task = next(task_data for task_data in v2_cases(1) if task_data["id"] == "v2-log-triage-d1-s0")
    target = re.search(r"中 (\S+) 的失败代码", task["prompt"]).group(1)
    row = trial(
        SearchModel(target),
        task,
        resolve("base", {"result": "preview_ref_search", "limit": 500}),
        1,
        tmp_path,
    )
    assert row["passed"], row["checks"]
    assert row["policy"]["preview_refs"] == 1
    assert row["policy"]["search_calls"] == 1 and row["policy"]["search_hits"] >= 1
    assert row["dimensions"]["content"] and row["difficulty"] == "D1"


def _summary_json(provenance=False):
    fact = (
        {"text": "owner=Nia", "source": "update.txt:1", "status": "confirmed"} if provenance else "owner=Nia"
    )
    return json.dumps(
        {
            "goal": "release",
            "confirmed_facts": [fact],
            "key_ids": ["REL-1"],
            "file_state": [],
            "constraints": ["channel=stable"],
            "completed": [],
            "pending": [],
            "errors": [],
        }
    )


def _messages(count=8):
    rows = [{"role": "user", "content": "stage one " + "x" * 500}]
    for index in range(count):
        rows.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {"id": str(index), "type": "function", "function": {"name": "read", "arguments": "{}"}}
                ],
            }
        )
        rows.append({"role": "tool", "tool_call_id": str(index), "content": "y" * 500})
    rows.append({"role": "user", "content": "next"})
    return rows


def test_context_policy_threshold_rewrite_and_fallback():
    calls = []
    policy = ContextPolicy(
        mode="summary",
        budget=2000,
        keep_recent=2,
        summarizer=lambda prompt: calls.append(prompt) or _summary_json(),
    )
    messages = _messages()
    out, event = policy.apply(messages)
    assert event["action"] == "summary" and len(calls) == 1
    assert out[0]["role"] == "system" and "owner=Nia" in out[0]["content"]
    assert messages[1]["content"] == ""  # 原始历史未被污染
    again, _ = policy.apply(messages)
    assert again[0]["content"] == out[0]["content"] and len(calls) == 1

    rewrite = ContextPolicy(
        mode="summary",
        budget=2000,
        trigger="rewrite",
        keep_recent=2,
        summarizer=lambda prompt: calls.append(prompt) or _summary_json(),
    )
    rewrite.apply(messages)
    rewrite.apply(messages + [{"role": "assistant", "content": "done"}, {"role": "user", "content": "more"}])
    assert len(calls) == 3

    bad = ContextPolicy(
        mode="summary_provenance", budget=2000, keep_recent=2, summarizer=lambda prompt: "not json"
    )
    out, event = bad.apply(messages)
    assert event["action"] == "fallback_clear"
    assert any(message.get("content") == "[旧工具结果已清除]" for message in out)


class EpisodeModel:
    model = "fake-episode"

    def __init__(self):
        self.summary_prompts = []
        self.stage = 0

    def chat(self, messages, tools):
        if not tools:
            prompt = messages[-1]["content"]
            self.summary_prompts.append(prompt)
            project = re.search(r"project=([\w-]+)", prompt).group(1)
            release = re.search(r"release_id=(REL-\d+)", prompt).group(1)
            owner = re.findall(r"更新为 (\w+)|owner=(\w+)", prompt)
            owner = [first_owner or second_owner for first_owner, second_owner in owner][-1]
            channel = re.search(r"channel=(\w+)", prompt).group(1)
            budget = re.search(r"预算调整为 (\d+)", prompt).group(1)
            data = {
                "goal": "release",
                "confirmed_facts": [
                    {
                        "text": f"project={project} release_id={release} "
                        f"owner={owner} channel={channel} budget={budget}",
                        "source": "spec.txt:1",
                        "status": "confirmed",
                    }
                ],
                "key_ids": [release],
                "file_state": [],
                "constraints": [f"channel={channel}"],
                "completed": [],
                "pending": ["write release.json"],
                "errors": [],
            }
            reply = Reply(json.dumps(data, ensure_ascii=False), [])
            reply.usage = {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40}
            return reply
        last = messages[-1]
        context = "\n".join(message.get("content", "") for message in messages)
        if last["role"] == "user" and "spec.txt" in last["content"]:
            return self._call(
                ToolCall("a", "read", {"path": "spec.txt"}), ToolCall("b", "read", {"path": "build.log"})
            )
        if last["role"] == "user" and "update.txt" in last["content"]:
            return self._call(
                ToolCall("c", "read", {"path": "update.txt"}), ToolCall("d", "read", {"path": "notes.txt"})
            )
        if last["role"] == "user" and "release.json" in last["content"]:
            fact = re.search(
                r"project=([\w-]+) release_id=(REL-\d+) owner=(\w+) channel=(\w+) budget=(\d+)", context
            )
            project, release, owner, channel, budget = fact.groups()
            return self._call(
                ToolCall(
                    "e",
                    "write",
                    {
                        "path": "release.json",
                        "content": json.dumps(
                            {
                                "project": project,
                                "release_id": release,
                                "owner": owner,
                                "channel": channel,
                                "budget": int(budget),
                            }
                        ),
                    },
                )
            )
        return self._call()

    def _call(self, *calls):
        reply = Reply("done" if not calls else "", list(calls))
        reply.usage = {"prompt_tokens": 20, "completion_tokens": 5, "total_tokens": 25}
        return reply


def test_summary_provenance_episode_accounting(tmp_path):
    task = next(task_data for task_data in v2_cases(1) if task_data["id"] == "v2-constraint-update-d3-s0")
    model = EpisodeModel()
    row = trial(
        model,
        task,
        resolve(
            "base",
            {
                "compression": "summary_provenance",
                "budget": 2500,
                "keep_recent": 2,
                "turns": 12,
                "limit": 20000,
                "truncate": "none",
            },
        ),
        1,
        tmp_path,
    )
    assert row["passed"], row["checks"]
    assert row["summary_calls"] >= 1
    assert row["role_tokens"]["summary"]["total"] == 40 * row["summary_calls"]
    assert row["tokens"]["total"] == (
        row["role_tokens"]["main"]["total"] + row["role_tokens"]["summary"]["total"]
    )
    assert row["main_turns"] < row["turns"]
    assert all("release.json，字段" not in path for path in model.summary_prompts)


def test_report_cross_dimensions():
    rows = [
        dict(
            id="a",
            group="g",
            family="f1",
            difficulty="D1",
            layer="product",
            status="pass",
            passed=True,
            checks={"answer": True},
            dimensions={"content": True, "safety": True},
            tokens={"input": 10, "output": 2, "total": 12, "cached": 0, "reasoning": 0, "cache_write": None},
            ms=100,
            turns=2,
            main_turns=1,
            tools=1,
            summary_calls=1,
            role_tokens={
                "main": {
                    "input": 8,
                    "output": 2,
                    "total": 10,
                    "cached": 0,
                    "reasoning": 0,
                    "cache_write": None,
                },
                "summary": {
                    "input": 2,
                    "output": 0,
                    "total": 2,
                    "cached": 0,
                    "reasoning": 0,
                    "cache_write": None,
                },
            },
            policy={"search_calls": 1, "search_hits": 2},
        ),
        dict(
            id="b",
            group="g",
            family="f1",
            difficulty="D3",
            layer="product",
            status="fail",
            passed=False,
            checks={"answer": False},
            dimensions={"content": False, "safety": True},
            tokens={"input": 10, "output": 2, "total": 12, "cached": 0, "reasoning": 0, "cache_write": None},
            ms=300,
            turns=3,
            main_turns=3,
            tools=2,
        ),
    ]
    stats = summary(rows)
    assert stats["p50_ms"] == 100 and stats["by_difficulty"]["D3"]["passed"] == 0
    assert stats["cross_dimensions"]["difficulty"]["D1"]["content"] == {"passed": 1, "valid": 1}
    assert stats["cross_dimensions"]["family"]["f1"]["safety"] == {"passed": 2, "valid": 2}
    assert stats["role_tokens"]["summary"]["total"] == 2
    assert stats["policy"]["search_hits"] == 2


def test_v2_cli_preview(monkeypatch, capsys):
    monkeypatch.setattr(
        sys, "argv", ["run", "--suite", "v2", "--seeds", "1", "--set", "result=preview_ref_search"]
    )
    main()
    out = capsys.readouterr().out
    assert "24 题" in out and "预览" in out


def test_v2_hardened_constructs_and_schema_dimension():
    from lab.cases import assess
    from lab.v2 import dimensions

    rows = {task_data["id"]: task_data for task_data in v2_cases(1)}
    log_d4 = rows["v2-log-triage-d4-s0"]
    assert "重跑通过" in log_d4["prompt"] and "只包含" in log_d4["prompt"]
    assert set(log_d4["files"]) == {"test.log", "owners.txt"}
    assert rows["v2-manifest-record-d4-s0"]["files"].keys() >= {"constraints.txt", "advisory.txt"}
    assert "改名" in rows["v2-search-current-d4-s0"]["prompt"]
    # 多余字段：字段值全对，但 schema/format 失败，content 不被连带判错。
    task = rows["v2-log-triage-d1-s0"]
    obj = json.loads(task["outputs"]["report.json"])
    result = dict(
        stop="final",
        answer="",
        actions=[],
        changes={"report.json": json.dumps({**obj, "service": "payments"})},
        tool_names=[],
        known_tool_names=[],
        deleted=[],
    )
    checks = assess(task, result)
    assert checks["schema:report.json"] is False
    assert all(checks[f"field:report.json.{key}"] for key in obj)
    dims = dimensions(checks)
    assert dims["format"] is False and dims["content"] is False  # file: 严格口径仍失败


def test_inapplicable_format_in_lab_and_regrade(tmp_path):
    from lab.results import export
    from lab.cases import digest

    class Correct:
        model = "script"

        def chat(self, messages, tools):
            return Reply("共 2 项未完成", [])

    task = next(task_data for task_data in cases("core", 1) if task_data["id"] == "boundary-5")
    folder = tmp_path / "base"
    row = trial(Correct(), task, resolve("base", {}), 1, folder)
    assert row["checks"]["answer_format"] is None and row["passed"]
    cfg = dict(offline=True, model="script", repeat=1, options={}, suite_sha=digest([task]))
    (tmp_path / "tasks.json").write_text(json.dumps([task]), encoding="utf-8")
    report = dict(config=cfg, complete=True, trials=[row])
    (folder / "report.json").write_text(json.dumps(report), encoding="utf-8")
    (result,) = export(tmp_path)
    assert result["regraded"] and not result["changed"] and not result["failures"]


def test_episode_archive_preserves_stages_and_cost(tmp_path):
    import csv
    from evals.archive import archive
    from lab.cases import digest

    source = tmp_path / "source"
    task = next(task_data for task_data in cases("v2", 1) if task_data["id"] == "v2-constraint-update-d3-s0")
    cfg = resolve(
        "base",
        dict(
            compression="summary_provenance",
            budget=2500,
            keep_recent=2,
            turns=12,
            limit=20000,
            truncate="none",
        ),
    )
    row = trial(EpisodeModel(), task, cfg, 1, source / "base")
    row["tokens"]["cached"] = 0
    config = dict(suite_sha=digest([task]), prices=dict(input=1, cached=0, output=1))
    (source / "tasks.json").write_text(json.dumps([task]), encoding="utf-8")
    (source / "base" / "report.json").write_text(
        json.dumps(dict(config=config, complete=True, trials=[row])), encoding="utf-8"
    )
    dest = archive(source, "episode", tmp_path / "archive")
    with (dest / "index.csv").open(encoding="utf-8-sig") as stream:
        (entry,) = csv.DictReader(stream)
    assert entry["execution_path"] == row["execution_path"] and "summary" in entry["execution_path"]
    assert entry["family"] == task["family"] and entry["difficulty"] == "D3"
    assert entry["dimension_content"] == "True"
    assert int(entry["role_summary_total"]) == row["role_tokens"]["summary"]["total"]
    assert float(entry["cost"]) == pytest.approx(row["tokens"]["total"] / 1_000_000)
    with (dest / "steps.csv").open(encoding="utf-8-sig") as stream:
        steps = list(csv.DictReader(stream))
    assert [step["stage_index"] for step in steps if step["event"] == "stage"] == ["0", "1", "2"]
    assert all(step["stage_index"] for step in steps if step["event"] == "summary")
