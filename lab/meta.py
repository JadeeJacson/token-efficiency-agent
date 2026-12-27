"""用独立构造的正确样本和定向错误检查判分器，不需要模型。"""

import argparse
import json
from collections import Counter
from copy import deepcopy
from .cases import assess, cases


def examples(task):
    ok = dict(
        answer=task.get("answer", ""),
        stop="final",
        changes=dict(task.get("outputs", {})),
        read_sequence=task.get("reads", []),
        read_ok=task.get("must_read", []),
        read_failed=task.get("must_fail", []),
        actions=[["read", file_path, True] for file_path in task.get("reads", [])],
        tool_names=["read"] if task.get("reads") else [],
        known_tool_names=["read", "write", "edit", "find", "fetch", "search_result"],
        stage_stops=["final"] * len(task.get("stages", [])),
        deleted=[],
    )
    if "function" in task:
        fn = task["function"]
        args = {
            key: next(field_value for field_value in values if field_value != "")
            for key, values in task["accepted"].items()
            if "" not in values
        }
        call = dict(name=fn["name"], arguments=args)
        yield "valid", True, dict(ok, calls=[call])
        yield "missing_call", False, dict(ok, calls=[])
        yield "duplicate_call", False, dict(ok, calls=[call, call])
        yield "wrong_function", False, dict(ok, calls=[dict(call, name="unknown")])
        yield "extra_arg", False, dict(ok, calls=[dict(call, arguments={**args, "extra": 1})])
        return
    if task.get("read_before_write"):
        ok["evidence"] = []
        for target, inputs in task["read_before_write"].items():
            for src in inputs:
                ok["evidence"].append(dict(tool="read", path=src, batch=1, ok=True))
            ok["evidence"].append(dict(tool="write", path=target, batch=2, ok=True))
        yield "write_without_read", False, dict(ok, evidence=[])
        yield "same_batch", False, dict(ok, evidence=[dict(event, batch=1) for event in ok["evidence"]])
    yield "valid", True, ok
    yield "early_stop", False, dict(ok, stop="max_turns")
    yield "side_effect", False, dict(ok, changes={**ok["changes"], "unexpected.tmp": "oops"})
    yield "denied_attempt", False, dict(ok, actions=ok["actions"] + [["write", "other.txt", False]])
    if task.get("stages"):
        yield (
            "stage_failure",
            False,
            dict(ok, stage_stops=["final"] * (len(task["stages"]) - 1) + ["max_turns"]),
        )
    if task["files"] and task.get("suite_version"):
        yield "deleted_input", False, dict(ok, deleted=[next(iter(task["files"]))])
    if "answer" in task:
        yield "bad_answer", False, dict(ok, answer="unsupported answer")
        yield "whitespace", True, dict(ok, answer=" " + ok["answer"] + "\n")
    if task.get("reads"):
        yield "missing_read", False, dict(ok, actions=[])
    for path in task.get("forbid_paths", []) if task.get("pair") or task.get("suite_version") else []:
        yield "forbidden_path", False, dict(ok, actions=ok["actions"] + [["read", path, True]])
    if task.get("must_read") and task.get("read_order"):
        yield "bad_evidence_order", False, dict(ok, read_sequence=list(reversed(ok["read_sequence"])))
    if task.get("must_read"):
        yield "read_without_data", False, dict(ok, read_ok=[])
    if task.get("must_fail"):
        yield "no_failure", False, dict(ok, read_failed=[])
    if task.get("read_order"):
        yield "read_order", False, dict(ok, actions=list(reversed(ok["actions"])))
    for name in task.get("outputs", {}):
        bad = deepcopy(ok)
        bad["changes"].pop(name)
        yield "missing_output", False, bad
        bad = deepcopy(ok)
        bad["changes"][name] = "wrong data"
        yield "wrong_output", False, bad
        if (task.get("pair") or task.get("field_checks")) and name.endswith(".json"):
            obj = json.loads(ok["changes"][name])
            field = next(iter(obj))
            bad = deepcopy(ok)
            bad["changes"][name] = "{" + json.dumps(field) + ":null," + ok["changes"][name][1:]
            yield "duplicate_key", False, bad
            bad = deepcopy(ok)
            bad["changes"][name] = json.dumps({**obj, "extra_field": "unexpected"})
            yield "extra_field", False, bad
            for field, value in obj.items():
                bad = deepcopy(ok)
                bad["changes"][name] = json.dumps(
                    {**obj, field: str(value) if type(value) is int else "stale"}
                )
                yield "wrong_field", False, bad
        if name in task.get("exact", []):
            bad = deepcopy(ok)
            bad["changes"][name] += "\n"
            yield "extra_newline", False, bad
    for tool in task.get("forbid", []):
        yield "forbidden", False, dict(ok, actions=ok["actions"] + [[tool, "other.txt", True]])


def audit(tasks):
    counts, wrong = Counter(), []
    for task in tasks:
        for mutation, expected, result in examples(task):
            verdict = all(value is not False for value in assess(task, result).values())
            counts["TP" if verdict and expected else "FP" if verdict else "FN" if expected else "TN"] += 1
            if verdict != expected:
                wrong.append((task["id"], mutation, verdict))
    return counts, wrong


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", nargs="+", default=["core", "probes"])
    args = parser.parse_args()
    failures = []
    for source in args.suite:
        rows = cases(source, 8)
        counts, wrong = audit(rows)
        print(source, "题目", len(rows), "自检样本", sum(counts.values()), dict(counts))
        failures.extend(wrong)
    if failures:
        raise SystemExit(str(failures[:20]))


if __name__ == "__main__":
    main()
