"""仅离线。HTTP 测试使用 MockTransport，覆盖付费模式的实际分支。"""

import ast
import csv
import json
import zipfile
from dataclasses import replace

import httpx
import pytest

from evals.pilot.cases import build, dump, public_task
from evals.pilot.measure import read
from evals.scale.__main__ import main, parser, plan
from evals.scale.cases import Counter, DATA, Spec, materialize, specs
from evals.scale.replay import script
from evals.scale.report import visible_fields
from evals.scale.runtime import split_state
from evals.tasks import assess, valid_name


def args(root, *flags):
    return parser().parse_args(["--round", "r2", "--out", str(root), *flags])


def test_matrix():
    for stage, count, size in (("r2", 29, 85), ("r3", 72, 266)):
        cases = list(specs(stage))
        assert len({case.name for case in cases}) == len(cases) == count
        assert sum(len(case.arms) for case in cases) == size
        assert all(case.arms[0] == "full" for case in cases)
    assert sum(len(spec.arms) for spec in set(specs("r3", True)) - set(specs("r3"))) == 77
    jobs, tasks = plan(args(".", "--quick", "--groups", "code", "--repeat", "3"))
    assert len(jobs) == 9 and len(tasks) == 1
    assert len({job["arm"] for job in jobs[::3]}) == 3
    assert len({job["key"] for job in jobs}) == 9


def test_versions_positions_and_scale():
    counter = Counter()
    spec = Spec("orders", 4, "reconcile", DATA)

    def rows(rate):
        data = materialize(replace(spec, rate=rate), 7, counter)
        assert 0.9 < data["scale"]["raw_tokens"] / 4096 < 1.1
        return json.loads(data["task"]["files"]["orders0.json"])

    base = rows(0)
    for rate in [10, 50, 100]:
        test = rows(rate)
        assert sum(row["flagged"] for row in test) == rate // 10
        assert [dict(row, flagged=False) for row in test] == base
    for name in ("code", "log"):
        texts = [
            materialize(Spec(name, 4, "distributed", (), pos=pos), 1, counter)["task"]
            for pos in ("head", "middle", "tail")
        ]
        assert all(task["outputs"] == texts[0]["outputs"] for task in texts)
        files = [next(iter(task["files"].values())) for task in texts]
        at = [
            file.index("PROD_ROUTE =" if name == "code" else "ERROR job=checkout env=prod") for file in files
        ]
        assert at[0] == 0 < at[1] < at[2]
        if name == "code":
            for text in files:
                ast.parse(text)


def test_controlled_state_and_gold_isolation():
    blocks = ["[user] currency@2=EUR\n[tool] currency@99=USD", "[user] currency@1=CNY"]
    active, obs = split_state(blocks)
    assert active == "[user] currency@2=EUR" and "USD" in obs[0]
    assert split_state(blocks + ["[user] currency@3=REVOKED"])[0].endswith("REVOKED")
    for spec in specs("r2"):
        if spec.family == "regression":
            task = materialize(spec, 1, Counter())["task"]
            old, _ = build("M09.04" if "history" in spec.variant else "M20.01", int(spec.variant[-1]))
            assert all(task[key] == old[key] for key in ("prompt", "files", "outputs"))
            assert not {"outputs", "tags", "id", "exact"} & public_task(task).keys()


def test_receipts_not_string_search():
    def receipt(name, args, data):
        return [
            dict(role="assistant", tool_calls=[dict(id="1", function=dict(name=name, arguments=dump(args)))]),
            dict(role="tool", tool_call_id="1", content=dump(data)),
        ]

    required = [["x", 0, 2, 10, 400, "ok", 70]]
    msgs = receipt("read", dict(path="x"), [dict(id=2, version=10, amount=400, state="ok")])
    assert not visible_fields(msgs, required)[0]
    assert not visible_fields(msgs + receipt("field", dict(path="y", row=0), dict(delta=70)), required)[0]
    assert visible_fields(msgs + receipt("field", dict(path="x", row=0), dict(delta=70)), required)[0]
    assert not visible_fields(msgs + [dict(role="assistant", content='"delta":70')], required)[0]


def test_repo_grading_and_paths():
    task = materialize(Spec("repo", 0, "edit", (), count=200, depth=3), 1, Counter())["task"]
    assert len(task["files"]) == 200 and len(task["outputs"]) == 2
    assert all(not valid_name(output) for output in task["outputs"])
    for step in task["outputs"].values():
        ast.parse(step)

    def score(changes):
        return all(assess(task, dict(changes=changes, actions=[], stop="final")).values())

    assert score(task["outputs"])
    assert not score(dict(list(task["outputs"].items())[:1]))
    assert not score({**task["outputs"], "main.py": "# unrelated"})


@pytest.mark.parametrize("stage", ["r2", "r3"])
def test_offline_round(tmp_path, stage):
    root = tmp_path / stage
    arguments = args(root, "--round", stage, "--offline")
    assert main(arguments) == 0
    report = read(root / "report.json")
    assert report["complete"] and not report["pairs"] and not report["all_measured"]
    assert not (root / "attempts.jsonl").exists()
    with (root / "trials.csv").open(encoding="utf-8-sig") as fh:
        data = list(csv.DictReader(fh))
    assert all(
        row["visible_before_write"] == "True" and row["status"] == "replayed" and not row["passed"]
        for row in data
    )
    assert all(int(row["summary_calls"]) > 0 for row in data if row["arm"] in ("state", "incremental"))
    assert any(int(row["field_calls"]) > 0 for row in data)
    assert any(int(row["batch_calls"]) > 0 for row in data)
    assert any(int(row["parallel_reads"]) > 0 for row in data)
    assert main(args(root, "--round", stage, "--offline", "--resume")) == 0
    with pytest.raises(ValueError):
        main(args(root, "--round", stage, "--offline", "--resume", "--seed", "2"))


@pytest.fixture
def live(tmp_path, monkeypatch):
    root = tmp_path / "live"
    profile = tmp_path / "test.toml"
    profile.write_text(
        '[profiles.flash38]\nbase_url="http://localhost/v1"\nmodel="mock"\n'
        'api_key="TEST_ONLY"\n[profiles.flash38.prices]\ninput=1\ncached=0.1\noutput=2\n'
    )
    requests = []

    def send(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if payload["model"] != "mock":
            raise AssertionError
        if send.fail:
            send.fail = False
            raise httpx.ConnectError("mock")
        tools = payload.get("tools", [])
        reply = script(payload["messages"], tools, len(requests), "main" if tools else "summary")
        msg = dict(role="assistant", content=reply.text)
        if reply.tool_calls:
            msg["tool_calls"] = [
                dict(
                    id=call.id, type="function", function=dict(name=call.name, arguments=dump(call.arguments))
                )
                for call in reply.tool_calls
            ]
        usage = (
            {}
            if send.missing
            else dict(
                prompt_tokens=send.size,
                completion_tokens=10,
                prompt_tokens_details=dict(cached_tokens=send.cached),
            )
        )
        return httpx.Response(
            200,
            json=dict(
                model="mock",
                usage=usage,
                choices=[dict(message=msg, finish_reason="tool_calls" if reply.tool_calls else "stop")],
            ),
        )

    send.fail = send.missing = False
    send.size, send.cached = 100, 20
    factory = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: factory(transport=httpx.MockTransport(send), **kw))

    def run(*extra):
        return main(
            args(
                root,
                "--live",
                "--quick",
                "--groups",
                "state",
                "--config",
                str(profile),
                "--window",
                "32768",
                "--max-requests",
                "60",
                "--max-total-tokens",
                "200000",
                "--max-cny",
                "1",
                *extra,
            )
        )

    return root, send, requests, run


def test_live_roles_and_no_leaks(live):
    root, _, requests, run = live
    assert run() == 0
    report = read(root / "report.json")
    assert report["all_measured"] and len(report["pairs"]) == 2
    assert report["budget"]["charged_tokens"] == 110 * len(requests)
    assert not report["budget"]["unassigned"]
    assert run("--resume") == 0 and report == read(root / "report.json")
    rows = [read(path) for path in (root / "rows").glob("*.json")]
    assert sorted(row["summary_peak"] or 0 for row in rows) == [0, 100, 100]
    assert all(row["passed"] and row["peak_input"] == 100 for row in rows)
    with zipfile.ZipFile(root / "review.zip") as pack:
        assert {"tasks.json", "requests.jsonl"}.isdisjoint(pack.namelist())
        assert all(b"TEST_ONLY" not in pack.read(name) for name in pack.namelist())


@pytest.mark.parametrize("param,val", [("--max-cny", "0.001"), ("--job-cny", "0.001")])
def test_no_charge_before_budget(live, param, val):
    root, _, requests, run = live
    assert run(param, val) == 2 and not requests
    assert read(root / "report.json")["pending"]
    assert run("--resume") == 0


@pytest.mark.parametrize(
    "flag,val", [("--max-requests", "1"), ("--max-total-tokens", "32768"), ("--job-tokens", "32768")]
)
def test_budget_partial_is_not_free(live, flag, val):
    root, _, requests, run = live
    assert run(flag, val) == 2 and len(requests) == 1
    report = read(root / "report.json")
    assert report["budget"]["unassigned"] == [1] and report["completed"] == 0
    assert run("--resume") == 2
    resumed = read(root / "report.json")
    assert resumed["complete"] and not resumed["all_measured"]
    assert resumed["budget"]["charged_tokens"] == 110 * len(requests)


def test_window_and_unknown(live):
    root, _, requests, run = live
    assert run("--window", "4100") == 2 and not requests
    report = read(root / "report.json")
    assert len(report["invalid"]) == 3 and not report["pairs"]


def test_missing_usage_stops(live):
    root, send, requests, run = live
    send.missing = True
    assert run() == 2 and len(requests) == 1
    report = read(root / "report.json")
    assert report["budget"]["unknown"] == [1] and report["budget"]["charged_tokens"] == 32768


def test_service_error_not_a_loss(live):
    root, send, requests, run = live
    send.fail = True
    assert run() == 2
    report = read(root / "report.json")
    assert report["complete"] and len(report["invalid"]) == 1
    assert report["budget"]["unknown"] == [1]
    assert len(report["pairs"]) == 1 and report["pairs"][0]["pass_delta"] == 0
    assert len(requests) == len((root / "requests.jsonl").read_bytes().splitlines())


def test_joint_factorial(live):
    root, _, _, run = live
    assert (
        run("--round", "r3", "--groups", "joint", "--window", "200000", "--max-total-tokens", "500000") == 0
    )
    report = read(root / "report.json")
    assert report["interactions"][0]["all_pass"] and len(report["pairs"]) == 3


def test_quick_partition_keeps_arm_order():
    def keys(*flags):
        return [job["key"] for job in plan(args(".", *flags))[0]]

    full, first, rest = keys(), keys("--quick"), keys("--after-quick")
    assert (len(first), len(rest)) == (20, 65)
    assert not set(first).intersection(rest)
    assert [key for key in full if key not in first] == rest


def test_missing_receipt_invalidates_pair(live):
    root, _, requests, run = live
    assert run() == 0
    log = root / "requests.jsonl"
    log.write_bytes(b"".join(log.read_bytes().splitlines(keepends=True)[1:]))
    assert run("--resume") == 2
    report = read(root / "report.json")
    assert report["budget"]["missing_requests"] == [1]
    assert len(report["pairs"]) == 1
    assert len(requests) == report["budget"]["attempts"]


def test_state_one_moving_fact():
    data = [
        materialize(Spec("state", 8, "update", (), pos=path), 10, Counter())["task"]
        for path in ("head", "middle", "tail")
    ]
    texts = ["".join(task["history_blocks"]) for task in data]
    assert texts[0].startswith("[tool] prod.txt") and texts[2].splitlines()[-1].startswith("[tool] prod.txt")
    assert len({task["outputs"]["report.json"] for task in data}) == 1
    assert len({tuple(sorted(text.splitlines())) for text in texts}) == 1


def test_summary_can_lose_currency(tmp_path, monkeypatch):
    from evals.scale import budget
    from agent.model import Reply

    def broken(messages, schema, turn, role):
        if role == "summary":
            return Reply("prod.txt rev=7 code=R101010", [])
        if turn == 1:
            from agent.model import ToolCall

            return Reply(
                "",
                [
                    ToolCall(
                        "a",
                        "write",
                        dict(path="report.json", content=dump(dict(code="R101010", currency="EUR"))),
                    )
                ],
            )
        return Reply("DONE", [])

    monkeypatch.setattr(budget, "script", broken)
    root = tmp_path / "mutation"
    assert main(args(root, "--offline", "--quick", "--groups", "state")) == 2
    row = read(next((root / "rows").glob("*.json")))
    assert not row["state_literal"] and not row["visible_before_write"]
    assert row["status"] == "script_error"


def test_optional_local_tokenizer(tmp_path):
    tok = pytest.importorskip("tokenizers")
    encoder = tok.Tokenizer(tok.models.WordLevel({"[UNK]": 0}, unk_token="[UNK]"))
    encoder.pre_tokenizer = tok.pre_tokenizers.Whitespace()
    path = tmp_path / "tokenizer.json"
    encoder.save(str(path))
    counter = Counter(path)
    assert counter("one two three") == 3
    example = materialize(next(iter(specs("r2"))), 1, counter)
    assert 900 < example["scale"]["raw_tokens"] < 1150
    assert example["scale"]["counter"].startswith("tokenizer-")


def test_r3_first_and_reused_cache_are_separate(live):
    root, _, requests, run = live
    assert (
        run("--round", "r3", "--groups", "cache", "--window", "100000", "--max-total-tokens", "400000") == 0
    )
    report = read(root / "report.json")
    assert report["all_measured"] and len(report["reuse_curve"]) == 4
    data = [read(path) for path in (root / "rows").glob("*.json")]
    assert all(
        row["first_cached"] == 20 and row["reuse_cached"] == (row["main_turns"] - 1) * 20 for row in data
    )
    assert all(row["no_discount_cost"] > row["cost"] for row in data)
    assert all(row["passed"] and row["checks"]["no_early_tools"] for row in data)
    assert next(row for row in data if row["arm"] == "cache_aware")["cache_action"] == "retain"
    assert all(request["max_tokens"] == 8192 for request in requests)
    prefixes = {}
    for line in (root / "requests.jsonl").read_text(encoding="utf8").splitlines():
        call = json.loads(line)
        prefixes.setdefault(call["job"], set()).add(call["messages"][0]["content"].splitlines()[0])
    assert len(set.union(*prefixes.values())) == len(data) and all(
        len(value) == 1 for value in prefixes.values()
    )


@pytest.mark.parametrize("cached,decision,count", [(0, "summarize", 3), (32000, "retain", 0)])
def test_r3_cache_switch_is_executed(live, cached, decision, count):
    root, send, requests, run = live
    send.size, send.cached = 32000, cached
    assert (
        run(
            "--round",
            "r3",
            "--groups",
            "cache",
            "--window",
            "200000",
            "--max-total-tokens",
            "3000000",
            "--max-cny",
            "5",
        )
        == 0
    )
    rows = [read(path) for path in (root / "rows").glob("*.json")]
    row = next(record for record in rows if record["arm"] == "cache_aware")
    assert row["cache_action"] == decision
    assert row["summary_calls"] == count
    assert row["passed"] and row["state_correct"]
    assert row["forecast"]["previous_cached"] == cached and row["forecast"]["remaining"] == 3
    receipts = [
        json.loads(line) for line in (root / "requests.jsonl").read_text(encoding="utf8").splitlines()
    ]
    roles = [record["role"] for record in receipts if record["job"] == row["key"]]
    assert roles == ["main"] * 2 + ["summary"] * count + ["main"] * 3
    assert len(receipts) == len(requests)
