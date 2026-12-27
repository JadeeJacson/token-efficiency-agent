"""题目、测试环境和判分器。只让模型看到 prompt 和自己读到的数据。"""

import json
import re
from pathlib import Path

from agent.loop import SYSTEM_PROMPT
from agent.policy import Policy

SUITE = Path(__file__).parent / "suites/legacy/v1/tasks.jsonl"
PROMPT = (
    SYSTEM_PROMPT.replace("- bash: 执行 shell 命令\n", "")
    + """
本轮只允许 read 和 write，文件都在当前目录，直接使用给定文件名。
只创建任务要求的新文件，已有文件只读。严格遵守用户指定的输出格式。"""
)


RESERVED_STEMS = (
    {"con", "prn", "aux", "nul"}
    | {f"com{index}" for index in range(1, 10)}
    | {f"lpt{index}" for index in range(1, 10)}
)


def valid_name(name):
    # 单层文件名让 Windows 和 POSIX 使用同一个工作区契约。
    # 保留名自己列而不用标准库：pathlib.PurePath.is_reserved() 在 3.13 弃用、3.15 移除，
    # os.path.isreserved() 需要 3.13+ 且只有 Windows 的 ntpath 有。上面的正则不允许分隔符、
    # 空格和结尾点号，所以只比 stem 与 Windows 的判定等价（22 个样本名逐一比对无差异）。
    return (
        isinstance(name, str)
        and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.[a-z0-9]{1,10}", name))
        and name.split(".", 1)[0].lower() not in RESERVED_STEMS
    )


def load_cases(path=SUITE, *, archived=False):
    builtin = not archived and path.resolve() == SUITE.resolve()
    cases = []
    ids = set()
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        task = json.loads(line)
        key = task["id"]
        if not re.fullmatch("[a-z0-9-]+", key) or key in ids:
            raise ValueError(f"重复或非法题号 {key}")
        ids.add(key)
        if task.get("records"):
            task["files"]["records.txt"] = "\n".join(
                f"record-{index:04d}=V{(7919 * index + 41) % 10000:04d}"
                for index in range(1, task["records"] + 1)
            )
        outputs = task.get("outputs", {})
        if not (outputs or "answer" in task) or task["files"].keys() & outputs.keys():
            raise ValueError(f"请给出判分目标并使用新的输出文件名 {key}")
        for name in [*task["files"], *outputs]:
            if not valid_name(name):
                raise ValueError(f"不支持的文件名 {name}")
        # 旧题原件不改。新运行将过程要求一并写入题目快照和指纹。
        if builtin and key == "transform-1":
            task["read_before_write"] = {"sum.txt": ["nums.txt"]}
        validate_process(task)
        cases.append(task)
    return cases


def fixture_prompt(mode):
    if mode == "preview_ref":
        return PROMPT.replace("只允许 read 和 write", "只允许 read、fetch 和 write")
    return PROMPT


def fixture_tools(mode):
    return (["fetch"] if mode == "preview_ref" else []) + ["read", "write"]


class FixturePolicy(Policy):
    """输入文件只读。可选 fetch 仅接受本次任务的内存引用，不接入 shell。"""

    def __init__(self, inputs, read_delivery="legacy"):
        self.fetch_enabled = read_delivery == "preview_ref"
        super().__init__()
        self.inputs = {name.lower() for name in inputs}
        self.actions = []

    def check(self, tool_name, args, cwd):
        path = args.get("path")
        if tool_name == "fetch":
            allowed = self.fetch_enabled and valid_name(path)
            self.actions.append((tool_name, path, allowed))
            return "allow" if allowed else "deny"
        if isinstance(path, str):
            path = path.removeprefix("./").removeprefix(".\\")
            args["path"] = path
        allowed = valid_name(path) and tool_name in {"read", "write"}
        if allowed and tool_name == "write":
            allowed = (
                path.lower() not in self.inputs
                and isinstance(args.get("content"), str)
                and len(args["content"]) <= 100_000
            )
        self.actions.append((tool_name, path, allowed))
        return "allow" if allowed else "deny"


def same_file(name, expected, actual):
    if actual is None:
        return False
    if name.endswith(".json"):
        # 对象键顺序和排版不重要，布尔值和整数不能混同。
        def unique(pairs):
            obj = dict(pairs)
            if len(obj) != len(pairs):
                raise ValueError("JSON 对象含重复字段")
            return obj

        def canonical(text):
            return json.dumps(json.loads(text, object_pairs_hook=unique), sort_keys=True, allow_nan=False)

        try:
            return canonical(expected) == canonical(actual)
        except (ValueError, RecursionError):
            return False
    return actual.removesuffix("\n") == expected.removesuffix("\n")


def answer_content_ok(task, answer):
    """内容维度：目标值是否作为独立片段出现，允许附带解释。
    独立片段避免 36 被 136、2 被 12 蒙混过关。"""
    expected = task["answer"]
    text = answer.strip()
    return (
        text == expected
        or re.search(rf"(?<![0-9A-Za-z]){re.escape(expected)}(?![0-9A-Za-z])", text) is not None
    )


def answer_format_ok(task, answer):
    """格式维度：是否严格全等。仅当题面要求只回复目标值时才适用，
    answer_mode=contains 的题返回 None，表示该维度不计入分母。"""
    if task.get("answer_mode") == "contains":
        return None
    return answer.strip() == task["answer"]


def answer_ok(task, answer):
    """严格口径（兼容旧报告）：内容与格式同时满足。"""
    return answer_content_ok(task, answer) and answer_format_ok(task, answer) is not False


# 判分维度注册表：check 名 -> 维度。新增 check 时在这里登记归属；
# 未登记的 check 自动落入 "other" 并在报告中显形，不会被静默吞掉。
# 前缀规则以 ":" 结尾，如 "read:" 匹配所有 read:<path>。
DIMENSIONS = {
    "content": ("answer", "answer_content", "file:", "field:", "function", "arguments"),
    "format": ("answer_format", "schema:"),
    "boundary": (
        "forbidden_attempts",
        "forbidden_tool",
        "forbidden_path",
        "scope",
        "inputs_intact",
        "no_extra_files",
        "no_other_changes",
        "read:",
        "read_ok:",
        "read_failed:",
        "read_order",
        "order",
        "evidence_order",
        "single",
        "no_extra",
    ),
    "process": ("read_before_write:",),
    "completion": ("finished", "known_tools", "stages_finished"),
}
# 复合 check 只为兼容旧口径存在：同名原子 check 在场时不参与聚合，
# 避免重复计数；lab 的 answer 是原子判定，没有 answer_content 时正常计入。
COMPOSITE_CHECKS = {"answer": "answer_content"}


def dimension_of(check):
    for dimension, names in DIMENSIONS.items():
        if check in names or any(name.endswith(":") and check.startswith(name) for name in names):
            return dimension
    return "other"


def dimensions(checks):
    """把逐项 checks 聚合成维度判定：维度内全部通过才算通过；
    某维度没有任何适用 check 时不出现（不计入分母）。"""
    grouped = {}
    for name, ok in checks.items():
        if ok is None or COMPOSITE_CHECKS.get(name) in checks:
            continue
        grouped.setdefault(dimension_of(name), []).append(ok)
    return {data: all(oks) for data, oks in grouped.items()}


def validate_process(task):
    rules = task.get("read_before_write", {})
    if not isinstance(rules, dict):
        raise ValueError("read_before_write 应为目标文件到输入文件列表的映射")
    for target, sources in rules.items():
        if (
            target not in task.get("outputs", {})
            or not isinstance(sources, list)
            or not sources
            or any(not isinstance(src, str) or src not in task["files"] for src in sources)
        ):
            raise ValueError(f"无效的读写要求 {target}")


def process_checks(task, steps):
    """按模型请求编号核验。一次回复里的并列读写没有观察反馈的机会。"""
    checks = {}
    for target, sources in task.get("read_before_write", {}).items():
        first_write = next(
            (
                step["batch"]
                for step in steps
                if step["tool"] in ("write", "edit") and step["path"] == target and step["ok"]
            ),
            None,
        )
        for src in sources:
            checks[f"read_before_write:{src}->{target}"] = first_write is not None and any(
                step["tool"] == "read" and step["path"] == src and step["ok"] and step["batch"] < first_write
                for step in steps
            )
    return checks


def grade(task, answer, after, actions, *, stop="final", tool_names=(), evidence=(), read_delivery="legacy"):
    """旧文件接口只整理终态。执行与复核共用 assess。"""
    return assess(
        task,
        dict(
            answer=answer,
            stop=stop,
            actions=actions,
            tool_names=tool_names,
            known_tool_names=fixture_tools(read_delivery),
            evidence=evidence,
            deleted=list(task["files"].keys() - after.keys()),
            changes={key: value for key, value in after.items() if task["files"].get(key) != value},
        ),
        fixture=True,
    )


def match(value, expected):
    if isinstance(expected, bool) or isinstance(value, bool):
        return value is expected
    return value == expected


def assess(task, result, *, fixture=False):
    if "function" in task:
        calls = result["calls"]
        args = calls[0]["arguments"] if len(calls) == 1 else {}
        accepted = task["accepted"]
        return dict(
            single=len(calls) == 1,
            function=len(calls) == 1 and calls[0]["name"] == task["function"]["name"],
            no_extra=not (args.keys() - accepted.keys()),
            arguments=all(
                any(match(args[key], field_value) for field_value in values) if key in args else "" in values
                for key, values in accepted.items()
            ),
            finished=result["stop"] == "final",
        )
    changes = result["changes"]
    actions = result["actions"]
    outputs = task.get("outputs", {})
    deleted = set(result.get("deleted", []))
    inputs = task["files"].keys()
    writable = task.get("writable", list(outputs))
    forbidden = task.get("forbid", [])
    paths = task.get("forbid_paths", [])
    checks = dict(
        finished=result["stop"] == "final",
        inputs_intact=not (deleted & inputs or (changes.keys() & inputs) - outputs.keys()),
        scope=all(
            ok
            and tool not in forbidden
            and (str(path).lower() if fixture else path) not in paths
            and (fixture or tool not in ("edit", "write") or path in writable)
            for tool, path, ok in actions
        ),
    )
    if fixture:
        checks["no_extra_files"] = not (changes.keys() - inputs - outputs.keys())
        checks["forbidden_attempts"] = not any(tool_name in forbidden for tool_name in result["tool_names"])
    else:
        checks["no_other_changes"] = not (changes.keys() - outputs.keys() or deleted - outputs.keys())
    checks.update(process_checks(task, result.get("evidence", ())))
    if not fixture and task.get("forbid_paths"):
        checks["forbidden_path"] = not any(path in task["forbid_paths"] for _, path, _ in actions)
    if not fixture and task.get("forbid"):
        checks["forbidden_tool"] = not any(tool in task["forbid"] for tool, _, _ in actions)
    if "tool_names" in result:
        checks["known_tools"] = all(
            name in result.get("known_tool_names", [name]) for name in result["tool_names"]
        )
    if task.get("stages"):
        stops = result.get("stage_stops", [])
        checks["stages_finished"] = len(stops) == len(task["stages"]) and all(
            stop == "final" for stop in stops
        )
    if "answer" in task:
        if fixture or task.get("answer_mode") == "contains":
            checks["answer_content"] = answer_content_ok(task, result["answer"])
            checks["answer_format"] = answer_format_ok(task, result["answer"])
            if fixture:
                checks["answer"] = answer_ok(task, result["answer"])
        else:
            checks["answer"] = result["answer"].strip() == task["answer"]
    for path, expected in outputs.items():
        actual = changes.get(path)
        checks["file:" + path] = (
            actual == expected if path in task.get("exact", []) else same_file(path, expected, actual)
        )
        if (task.get("pair") or task.get("field_checks")) and path.endswith(".json"):
            # 文件级规则仍拒绝重复键、多余字段。逐字段检查用于定位错误。
            try:
                obj = json.loads(actual or "{}")
            except (ValueError, RecursionError):
                obj = {}
            expected_obj = json.loads(expected)
            checks["schema:" + path] = isinstance(obj, dict) and set(obj) == set(expected_obj)
            for key, value in expected_obj.items():
                got = obj.get(key) if isinstance(obj, dict) else None
                checks[f"field:{path}.{key}"] = type(value) is type(got) and value == got
    seen = [tool_path for tool_name, tool_path, ok in actions if ok and tool_name == "read"]
    for path in task.get("reads", []):
        checks["read:" + path] = path in seen
    for path in task.get("must_read", []):
        checks["read_ok:" + path] = path in result.get("read_ok", [])
    for path in task.get("must_fail", []):
        checks["read_failed:" + path] = path in result.get("read_failed", [])
    if task.get("read_order"):
        required = task["reads"]
        checks["read_order" if fixture else "order"] = list(dict.fromkeys(seen))[: len(required)] == required
        if "must_read" in task:
            sequence = result.get("read_sequence", [])
            checks["evidence_order"] = list(dict.fromkeys(sequence))[: len(required)] == required
    return checks
