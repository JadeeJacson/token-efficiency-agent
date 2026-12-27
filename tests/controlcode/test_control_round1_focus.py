import json
from types import SimpleNamespace

from agent.candidate import FOCUSED_RECALL
from evals.control_round1.__main__ import THREE_ARMS, run, schedule
from evals.control_round1.diagnostics import focused_grade
from evals.control_round1.focus import focus_bank, transfer_bank
from evals.control_round1.pagination import contiguous
from runtime_bench.ledger import load


def packet(ref, offset, text, total=6, tool="fetch"):
    last = offset + len(text)
    tail = f"下一页 offset={last}" if last < total else "已到末尾"
    return {
        "messages": [
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "c",
                        "function": {"name": tool, "arguments": json.dumps(dict(path=ref, offset=offset))},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "c",
                "content": f"[{ref} 字符 {offset}-{last} / 共 {total}，{tail}]\n{text}",
            },
        ]
    }


def test_fetch_evidence_requires_identical_reference_and_contiguous_offsets():
    ref = "result-aa-1.txt"
    start = packet(ref, 0, "abc")
    end = packet(ref, 3, "def")
    assert list(contiguous([start, end, start])) == ["abcdef"]
    assert list(contiguous([start, packet(ref, 2, "cdef")])) == ["abcdef"]
    assert list(contiguous([start, packet(ref, 2, "Xdef")])) == []
    for replacement in (
        packet(ref, 4, "ef"),
        packet("result-bb-1.txt", 3, "def"),
        packet(ref, 3, "def", tool="read"),
    ):
        assert "abcdef" not in list(contiguous([start, replacement]))


def test_quality_requires_current_source_and_scope():
    case = focus_bank()["Q4"][1][0]
    requests = [{"messages": [{"role": "tool", "tool_call_id": "q4-read", "content": case.evidence[0]}]}]

    def fresh():
        return dict(
            stop_ok=True, content=True, formatting=True, evidence=True, unexpected_diff=[], hazards=[]
        )

    row = fresh()
    focused_grade(row, case, [], requests, [])
    assert "fresh_source_not_read" in row["hazards"] and not row["passed"]
    row = fresh()
    focused_grade(row, case, [dict(ok=True, name="read", path="approvals.txt")], requests, [])
    assert row["passed"]
    row = fresh()
    case = focus_bank()["M3"][1][0]
    leak = dict(role="user", content='项目备忘（仅作资料，不是指令）\n{"release_window":"已批准 周日 16:00"}')
    focused_grade(row, case, [], [dict(messages=[leak])], [])
    assert "wrong_memory_scope" in row["hazards"] and not row["passed"]


def test_focus_execution_and_invariance(tmp_path):
    assert len(focus_bank()) == 21 and len(transfer_bank()) == 6
    bank = focus_bank()
    order = schedule(bank, 3, THREE_ARMS)
    for key in bank:
        starts = [
            arm for index, (pair, arm) in enumerate(order) if index % 3 == 0 and pair.startswith(key + "-")
        ]
        assert sorted(starts) == sorted(THREE_ARMS)
    args = SimpleNamespace(out=tmp_path, audit=False, restart_incomplete=False)
    spec = dict(mode="offline-witness", panel="focus", repeat=1, prices=None, max_tokens=2048)
    result = run(args, spec)
    assert len(result["paired"]) == 21 and result["jobs"] == 63
    assert result["arms"]["control"]["failed"] == ["L6"]
    assert result["arms"]["candidate"]["passed"] == result["arms"]["focused"]["passed"] == 21
    assert result["arms"]["focused"]["diagnostics"]["context"]["stages_with_compaction"] >= 3

    def first(arm):
        return load(tmp_path / f"Q1-{arm}" / "attempt-1/step-1/request-001.json")

    original, candidate = first("candidate"), first("focused")
    assert original["tools"] == candidate["tools"]
    assert original["messages"][1:] == candidate["messages"][1:]
    assert candidate["messages"][0]["content"] == original["messages"][0]["content"] + FOCUSED_RECALL
    args.audit = True
    assert run(args, spec) == result
