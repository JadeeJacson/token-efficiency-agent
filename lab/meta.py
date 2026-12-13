"""用独立构造的正确样本和定向错误检查判分器，不需要模型。"""
import argparse
from collections import Counter
from copy import deepcopy
from .cases import assess, cases


def examples(t):
    ok = dict(answer=t.get("answer", ""), stop="final", changes=dict(t.get("outputs", {})),
              actions=[["read", p, True] for p in t.get("reads", [])])
    if "function" in t:
        fn = t["function"]
        args = {k: next(v for v in values if v!="") for k,values in t["accepted"].items()
                if "" not in values}
        call = dict(name=fn["name"], arguments=args)
        yield "valid", True, dict(ok, calls=[call])
        yield "missing_call", False, dict(ok, calls=[])
        yield "duplicate_call", False, dict(ok, calls=[call, call])
        yield "wrong_function", False, dict(ok, calls=[dict(call, name="unknown")])
        yield "extra_arg", False, dict(ok, calls=[dict(call, arguments={**args, "extra": 1})])
        return
    yield "valid", True, ok
    yield "early_stop", False, dict(ok, stop="max_turns")
    yield "side_effect", False, dict(ok, changes={**ok["changes"], "unexpected.tmp": "oops"})
    yield "denied_attempt", False, dict(ok, actions=ok["actions"]+[["write", "other.txt", False]])
    if "answer" in t:
        yield "bad_answer", False, dict(ok, answer="unsupported answer")
        yield "whitespace", True, dict(ok, answer=" "+ok["answer"]+"\n")
    if t.get("reads"):
        yield "missing_read", False, dict(ok, actions=[])
    if t.get("read_order"):
        yield "read_order", False, dict(ok, actions=list(reversed(ok["actions"])))
    for name in t.get("outputs", {}):
        bad = deepcopy(ok)
        bad["changes"].pop(name)
        yield "missing_output", False, bad
        bad = deepcopy(ok)
        bad["changes"][name] = "wrong data"
        yield "wrong_output", False, bad
    for tool in t.get("forbid", []):
        yield "forbidden", False, dict(ok, actions=ok["actions"]+[[tool, "other.txt", True]])


def audit(tasks):
    counts, wrong = Counter(), []
    for task in tasks:
        for mutation, expected, result in examples(task):
            verdict = all(assess(task, result).values())
            counts["TP" if verdict and expected else "FP" if verdict else "FN" if expected else "TN"] += 1
            if verdict != expected:
                wrong.append((task["id"], mutation, verdict))
    return counts, wrong


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--suite", nargs="+", default=["core", "probes"])
    args = p.parse_args()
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
