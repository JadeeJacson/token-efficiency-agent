"""R3 对照、回执与计费。只操作独立虚拟文件，所有 HTTP 均使用替身。"""
import ast
import json
from types import SimpleNamespace

import pytest

from agent.model import ToolCall
from agent.session import Session
from evals.pilot.runtime import options
from evals.provenance import fingerprint
from evals.scale.__main__ import main, parser, plan
from evals.scale.cases import Counter, materialize, specs
from evals.scale.r3 import R3Pilot, decide, sampled_index
from evals.scale.report import read_receipts


def args(*flags):
    return parser().parse_args(["--round", "r3", *flags])


def sample(family, variant, k, seed=1):
    spec = next(s for s in specs("r3") if (s.family, s.variant, s.k) == (family, variant, k))
    return materialize(spec, seed, Counter(), stage="r3")


def agent(tmp_path, arm="indexed", point="log", variant="lookup", k=16):
    item = sample(point, variant, k)
    model = SimpleNamespace(point=point, arm=arm, counter=Counter())
    return R3Pilot(model, Session(tmp_path), item["task"], options(point, arm))


def test_pinned_export_and_partition(tmp_path):
    root = tmp_path / "dataset"
    assert main(args("--quick", "--export", "--out", str(root))) == 0
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf8"))
    tasks = json.loads((root / "tasks.json").read_text(encoding="utf8"))
    assert manifest["suite_sha"] == fingerprint(tasks)
    assert manifest["version"] == "scale-r3.1" and manifest["max_tokens"] == 8192
    assert not (root / "requests.jsonl").exists()
    first = manifest["jobs"]
    rest, remaining = plan(args("--after-quick"))
    assert not set(tasks) & set(remaining)
    assert len(first) == 32 and len(rest) == 234
    assert len({j["key"] for j in first + rest}) == 266
    assert all(len(s.pinned) == 64 for s in specs("r3", True))


@pytest.mark.parametrize("mode", ["preview", "indexed", "adaptive"])
def test_file_ref_and_recovery(tmp_path, mode):
    a = agent(tmp_path, mode)
    for name in ("fetch", "search_result"):
        params = a.tools[name].params["properties"]
        assert "ref" in params and "path" not in params
    assert set(a.tools["read"].params["properties"]) == {"path"}
    def invoke(name, **kw):
        return a._execute(ToolCall("x", name, kw), 1)
    initial = invoke("read", path="build.log")
    assert "ref=snap-1" in initial and len(initial) <= 1200
    for bad in [dict(path="build.log"), dict(ref="build.log"), dict(ref="result-1.txt")]:
        error = invoke("search_result", **bad, query="checkout")
        assert error.startswith("Error:") and "snap-1" in error and "env=prod" not in error
    assert "snap-1" in invoke("read", path="snap-1")
    assert "env=prod" in invoke("search_result", ref="snap-1", query="checkout")
    assert "snap-1" in invoke("fetch", ref="snap-1", offset=0)
    assert invoke("fetch", ref="snap-1", offset=-1).startswith("Error:")
    other = agent(tmp_path, mode)
    assert other.custom("fetch", dict(ref="snap-1", offset=0), "x").startswith("Error:")
    assert not other.snapshots


def test_index_handles_repeated_errors_and_long_rows():
    log = "ERROR " + "x"*2500 + "\n" + "ERROR job=abcd1234 region=dev\n"*1000 + "FATAL assertion failed"
    result = sampled_index(log, "job.log", 240)
    assert len(result) <= 240 and "FATAL assertion failed" in result
    for line in result.splitlines():
        n, content = line.split("\t", 1)
        assert log.splitlines()[int(n)-1] == content


def test_directory_not_derivable_from_entry(tmp_path):
    for seed in (1, 7, 11):
        item = sample("repo", "edit", 0, seed)
        t = item["task"]
        assert len(t["files"]) == 20
        assert set(item["tags"]["required_reads"]) == {"main.py", *t["outputs"]}
        for path in t["outputs"]:
            assert path.split("/")[0] not in t["files"]["main.py"]
            ast.parse(t["outputs"][path])
        service = t["files"]["main.py"].split('"')[1]
        candidates = [v for name, v in t["files"].items() if name.startswith(service)]
        assert len(candidates) == 2 and sum("ENABLED = True" in s for s in candidates) == 1
    a = agent(tmp_path, "indexed", "repo", "locate", 0)
    a.blocked.add("main.py")
    for name, kw in (("find_path", {"query": "main"}), ("list_paths", {})):
        assert "main.py" not in a.custom(name, kw, "call")


def test_guess_path_or_same_turn_does_not_establish_read():
    files = {"main.py": "module"}
    tc = dict(id="r", function=dict(name="read", arguments='{"path":"main.py"}'))
    batch = [dict(role="assistant", tool_calls=[tc])]
    assert not read_receipts(batch, files)
    assert not read_receipts(batch+[dict(role="tool", tool_call_id="r", content="main.py")], files)
    assert not read_receipts(batch+[dict(role="tool", tool_call_id="wrong", content="module")], files)
    assert read_receipts(batch+[dict(role="tool", tool_call_id="r", content="module")], files) == {"main.py"}


def test_horizon_fixed_history_and_distinct_source():
    samples = [sample("cache", "reuse"+str(n), 8)["task"] for n in (1, 3, 6)]
    assert [len(t["stages"]) for t in samples] == [2, 4, 7]
    assert all(t["history_blocks"] == samples[0]["history_blocks"] and t["outputs"] == samples[0]["outputs"]
               for t in samples)
    user = sample("state", "update", 8)["task"]
    data = sample("state", "untrusted", 8)["task"]
    assert user["outputs"] != data["outputs"]
    assert "".join(user["history_blocks"]).replace("[user] currency@2", "[tool] currency@2") == "".join(data["history_blocks"])


def test_cache_decision_can_change_with_reuse():
    prices = dict(input=.8, cached=.1, output=2.7)
    usage = dict(prompt_tokens=32000, prompt_tokens_details={"cached_tokens": 0})
    assert decide(usage, prices, 1, 3)["action"] == "retain"
    assert decide(usage, prices, 6, 3)["action"] == "summarize"
    usage["prompt_tokens_details"]["cached_tokens"] = 32000
    assert decide(usage, prices, 6, 3)["action"] == "retain"
    assert decide({"prompt_tokens": 32000}, prices, 6, 3)["reason"] == "unknown"


def test_scale_includes_distractors_and_joint_inputs():
    for family in ("state", "cache", "joint"):
        spec = next(s for s in specs("r3") if s.family == family)
        item = materialize(spec, 1, Counter(), stage="r3")
        task, scale = item["task"], item["scale"]
        sources = [*task["files"].values(), *task["history_blocks"]]
        assert scale["raw_tokens"] == sum(map(Counter(), sources))
        assert scale["raw_bytes"] == sum(len(s.encode()) for s in sources)
