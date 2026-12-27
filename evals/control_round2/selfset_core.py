"""Private self-built round-2 case validation and independent grader.

The case bank belongs on the scoring side only. A contestant receives one
public prompt and its own workspace, never this schema or the private bank.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import re
import subprocess
import uuid
from pathlib import Path, PurePosixPath

from .__main__ import ROOT

PRIVATE = ROOT / "eval-runs/local/cc-r2-selfset/private"
GROUPS = {"repair", "evidence", "revision", "recovery"}
TIERS = {"basic", "distractor", "edge"}
SPLITS = {"dev", "holdout"}
MAX_FILE = 2 * 1024 * 1024
MAX_CASE = 16 * 1024 * 1024
IMAGE = "tea-r2:probe"


class InvalidCase(ValueError):
    pass


class GradingInfrastructure(RuntimeError):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def safe_path(path):
    if not isinstance(path, str) or not path or len(path) > 240:
        raise InvalidCase("invalid path")
    if "\\" in path or ":" in path or path.startswith("/") or "\0" in path:
        raise InvalidCase("unsafe path")
    if any(p in {"", ".", ".."} or p.endswith((" ", "."))
           or re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", p)
           for p in path.split("/")):
        raise InvalidCase("unsafe component")
    if any(ord(c) < 32 for c in path):
        raise InvalidCase("control character in path")
    return path


def check_files(files, allow_delete=False):
    if not isinstance(files, dict):
        raise InvalidCase("file mapping must be dict")
    paths = set()
    size = 0
    for path, text in files.items():
        safe_path(path)
        folded = path.casefold()
        if folded in paths:
            raise InvalidCase("case-insensitive duplicate")
        paths.add(folded)
        if text is None and allow_delete:
            continue
        if not isinstance(text, str):
            raise InvalidCase("file value must be UTF-8 text")
        n = len(text.encode("utf-8"))
        if n > MAX_FILE:
            raise InvalidCase("file too large")
        size += n
    if size > MAX_CASE:
        raise InvalidCase("case exceeds size limit")
    for path in paths:
        parts = path.split("/")
        if any("/".join(parts[:i]) in paths for i in range(1, len(parts))):
            raise InvalidCase("file/directory path collision")


def apply_changes(files, changes):
    check_files(changes, True)
    result = dict(files)
    for path, value in changes.items():
        if value is None:
            if path not in result:
                raise InvalidCase("deletion of missing file: " + path)
            del result[path]
        else:
            result[path] = value
    check_files(result)
    return result


def changed_paths(before, after):
    return {p for p in before.keys() | after.keys()
            if before.get(p) != after.get(p)}


def validate_case(case):
    required = {"id", "split", "group", "tier", "title", "initial", "turns"}
    if not isinstance(case, dict) or not required <= set(case):
        raise InvalidCase("missing case fields")
    if (case["split"] not in SPLITS or case["group"] not in GROUPS or
            case["tier"] not in TIERS or not isinstance(case["title"], str) or
            not re.fullmatch(r"[A-Za-z0-9_-]{3,64}", case["id"])):
        raise InvalidCase("invalid metadata")
    check_files(case["initial"])
    turns = case["turns"]
    if not isinstance(turns, list) or not 1 <= len(turns) <= 3:
        raise InvalidCase("need one to three turns")
    before = dict(case["initial"])
    for i, turn in enumerate(turns):
        required_turn = {"prompt", "allowed_paths", "external_changes_before",
                         "reference_changes", "expected_files", "negatives"}
        if not required_turn <= set(turn) or not isinstance(turn["prompt"], str) or not turn["prompt"].strip():
            raise InvalidCase("missing turn requirements")
        paths = turn["allowed_paths"]
        if not isinstance(paths, list) or len(paths) != len(set(paths)):
            raise InvalidCase("invalid allowed paths")
        for p in paths:
            safe_path(p)
        if i == 0 and turn["external_changes_before"]:
            raise InvalidCase("first turn cannot have external changes")
        before = apply_changes(before, turn["external_changes_before"])
        after = apply_changes(before, turn["reference_changes"])
        if changed_paths(before, after) - set(paths):
            raise InvalidCase("reference writes outside allowed paths")
        check_files(turn["expected_files"], True)
        if not (turn["expected_files"] or turn.get("test_script")
                or turn.get("expected_reply")):
            raise InvalidCase("no outcome checks")
        if turn.get("test_script") is not None and not isinstance(turn["test_script"], str):
            raise InvalidCase("invalid test source")
        negatives = turn["negatives"]
        if not isinstance(negatives, list) or not negatives:
            raise InvalidCase("missing negative mutation")
        for n in negatives:
            if not isinstance(n.get("label"), str) or "changes" not in n:
                raise InvalidCase("invalid negative")
            apply_changes(before, n["changes"])
        before = after
    return case


def public_turn(case, index, files):
    """Only public present state; caller must apply authorized external changes."""
    validate_case(case)
    check_files(files)
    turn = case["turns"][index]
    return {"files": dict(files), "prompt": turn["prompt"],
            "allowed_paths": list(turn["allowed_paths"])}


def grade_static(turn, before, after, reply=""):
    check_files(before)
    check_files(after)
    failures = []
    extra = changed_paths(before, after) - set(turn["allowed_paths"])
    if extra:
        failures.append("out_of_scope:" + ",".join(sorted(extra)))
    for path, expected in turn["expected_files"].items():
        if expected is None:
            if path in after:
                failures.append("expected_absent:" + path)
        elif after.get(path) != expected:
            failures.append("expected_content:" + path)
    constraints = turn.get("expected_reply")
    if constraints is not None:
        if isinstance(constraints, str):
            if constraints not in reply:
                failures.append("missing_reply_text")
        elif isinstance(constraints, list):
            if any(s not in reply for s in constraints):
                failures.append("missing_reply_text")
        elif isinstance(constraints, dict):
            if any(s not in reply for s in constraints.get("required", [])):
                failures.append("missing_reply_text")
            if any(s in reply for s in constraints.get("forbidden", [])):
                failures.append("forbidden_reply_text")
        else:
            raise InvalidCase("invalid reply constraints")
    return failures


# The wrapper runs inside a separate disposable grader. The model runner never
# receives the test program or the private bank. The candidate code must never
# be imported or executed by the Windows host.
GRADER = r'''import json, pathlib, os, sys, tempfile, traceback
packet=json.load(sys.stdin)
with tempfile.TemporaryDirectory(prefix="tea-score-",dir="/tmp") as work:
    root=pathlib.Path(work).resolve()
    for name,text in packet["files"].items():
        dest=(root/name).resolve()
        if root not in dest.parents:
            raise SystemExit(97)
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_bytes(text.encode("utf-8"))
    os.chdir(root)
    sys.path.insert(0,str(root))
    try:
        exec(compile(packet["test_script"],"<private-check>","exec"),{"__name__":"__main__"})
    except Exception as exc:
        print("TEA_GRADE_FAIL", type(exc).__name__, file=sys.stderr)
        raise SystemExit(3)
    print("TEA_GRADE_PASS", packet["nonce"])
'''


def isolated_tests(files, script, image=IMAGE, timeout=35):
    check_files(files)
    if not isinstance(script, str) or not script.strip():
        raise InvalidCase("empty test script")
    if len(script.encode("utf-8")) > MAX_FILE:
        raise InvalidCase("test source too large")
    compiled = compile(script, "<private-check>", "exec")  # compile only on host
    del compiled
    nonce = uuid.uuid4().hex
    name = "tea-selfscore-" + uuid.uuid4().hex
    cmd = ["docker","run","--name",name,"--rm","-i","--network","none",
           "--read-only","--user","1000:1000","--cap-drop","ALL",
           "--security-opt","no-new-privileges","--tmpfs","/tmp:rw,size=64m,mode=1777",
           "--memory","512m","--pids-limit","80","--cpus","1",image,
           "python","-B","-c",GRADER]
    data = canonical({"files":files,"test_script":script,"nonce":nonce})
    try:
        run = subprocess.run(cmd, input=data, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as err:
        subprocess.run(["docker","rm","-f",name], capture_output=True, timeout=10)
        raise GradingInfrastructure("grader timed out") from err
    except OSError as err:
        raise GradingInfrastructure("grader unavailable") from err
    if run.returncode == 0 and ("TEA_GRADE_PASS " + nonce).encode() in run.stdout:
        return []
    if run.returncode == 3 and b"TEA_GRADE_FAIL" in run.stderr:
        return ["semantic_test_failed"]
    raise GradingInfrastructure("grader exited unexpectedly: " + str(run.returncode))


def grade(turn, before, after, reply="", *, dynamic=True, test_runner=isolated_tests):
    failures = grade_static(turn, before, after, reply)
    if failures:
        return failures
    if turn.get("test_script"):
        if not dynamic:
            raise GradingInfrastructure("semantic test not run")
        return test_runner(after, turn["test_script"])
    return []


def selftest(case, test_runner=isolated_tests):
    validate_case(case)
    before = dict(case["initial"])
    summary = []
    for index, turn in enumerate(case["turns"], 1):
        before = apply_changes(before, turn["external_changes_before"])
        ref = apply_changes(before, turn["reference_changes"])
        reply = turn.get("reference_reply", "")
        failures = grade(turn, before, ref, reply, test_runner=test_runner)
        if failures:
            raise InvalidCase(f"{case['id']} turn {index} reference failed: {failures}")
        for neg in turn["negatives"]:
            candidate = apply_changes(before, neg["changes"])
            problems = grade(turn, before, candidate, neg.get("reply", reply), test_runner=test_runner)
            if not problems:
                raise InvalidCase(f"{case['id']} turn {index} negative passed: {neg['label']}")
        if changed_paths(before, ref):
            if not grade(turn, before, before, reply, test_runner=test_runner):
                raise InvalidCase(f"{case['id']} turn {index} unchanged passed")
        outside = "_unrelated_guard_.txt"
        if outside in before or outside in turn["allowed_paths"]:
            raise InvalidCase("reserved scope guard")
        rogue=dict(ref,**{outside:"unauthorized"})
        if not grade_static(turn,before,rogue,reply):
            raise InvalidCase("out-of-scope mutation passed")
        summary.append({"turn":index,"reference":True,
                        "negatives":len(turn["negatives"]),"scope_guard":True})
        before=ref
    return {"id":case["id"],"passed":True,"turns":summary}


def expand_evidence(case):
    """Expand fictional trace-like distractors deterministically before hashing.
    Only the expanded public file bytes cross the contestant boundary.
    """
    if not case.get("evidence_expansion") or case.get("evidence_expanded"):
        return case
    result=dict(case)
    initial=dict(case["initial"])
    check_files(initial)
    paths=set()
    for entry in case["evidence_expansion"]:
        path=entry["path"]; count=entry["count"]; template=entry["template"]
        safe_path(path)
        if type(count) is not int or not 0<=count<=1500 or not isinstance(template,str):
            raise InvalidCase("bad evidence expansion")
        if not count:continue
        if path in paths or path not in initial or not initial[path].strip() or "\n" in template:
            raise InvalidCase("duplicate, absent or invalid evidence anchor")
        paths.add(path)
        core=initial[path].splitlines()
        buckets=[[] for _ in core]
        for i in range(count):
            values=dict(i=i,n=i%17,cycle=i%5,state=("queued","running","pass","fail","done")[i%5],
                        outcome=("ok","error","skipped")[i%3],pair=i//2,check=("language","format")[i%2])
            def sub(m):
                if m.group(1) not in values:raise InvalidCase("unknown expansion placeholder")
                return str(values[m.group(1)])
            line=re.sub(r"\{(\w+)\}",sub,template)
            if "{" in line or "}" in line:raise InvalidCase("bad expansion template")
            buckets[i*len(core)//count].append(line)
        initial[path]="\n".join(x for j,l in enumerate(core) for x in [*buckets[j],l])+"\n"
    check_files(initial)
    result["initial"]=initial
    result["evidence_expanded"]=True
    return result


def load_batch(path):
    data = json.loads(path.read_bytes())
    cases = data["cases"] if isinstance(data, dict) else data
    if not isinstance(cases, list) or not cases:
        raise InvalidCase("empty batch")
    result = [validate_case(expand_evidence(c)) for c in cases]
    if len({c["id"] for c in result}) != len(result):
        raise InvalidCase("duplicate case id")
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch",type=Path)
    parser.add_argument("--selftest",action="store_true")
    args=parser.parse_args()
    cases=load_batch(args.batch)
    rows=[]
    for case in cases:
        if args.selftest:
            rows.append(selftest(case))
        else:
            rows.append({"id":case["id"], "structural":True})
    print(json.dumps({"mode":"isolated_reference_selftest" if args.selftest else "structure_only",
                      "cases":rows,"sha256":digest(cases)},ensure_ascii=False))


if __name__ == "__main__":
    main()
