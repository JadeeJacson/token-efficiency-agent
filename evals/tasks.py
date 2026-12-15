"""题目、测试环境和判分器。只让模型看到 prompt 和自己读到的数据。"""
import json
import re
from pathlib import Path

from agent.loop import SYSTEM_PROMPT
from agent.policy import Policy

SUITE = Path(__file__).with_name("tasks.v1.jsonl")
PROMPT = SYSTEM_PROMPT.replace("- bash: 执行 shell 命令\n", "") + """
本轮只允许 read 和 write，文件都在当前目录，直接使用给定文件名。
只创建任务要求的新文件，已有文件只读。严格遵守用户指定的输出格式。"""


RESERVED_STEMS = {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}


def valid_name(name):
    # 单层文件名让 Windows 和 POSIX 使用同一个工作区契约。
    # 保留名自己列而不用标准库：pathlib.PurePath.is_reserved() 在 3.13 弃用、3.15 移除，
    # os.path.isreserved() 需要 3.13+ 且只有 Windows 的 ntpath 有。上面的正则不允许分隔符、
    # 空格和结尾点号，所以只比 stem 与 Windows 的判定等价（22 个样本名逐一比对无差异）。
    return (isinstance(name, str) and bool(re.fullmatch(r"[A-Za-z0-9_-]{1,64}\.[a-z0-9]{1,10}", name))
            and name.split(".", 1)[0].lower() not in RESERVED_STEMS)


def load_cases(path=SUITE):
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
                f"record-{i:04d}=V{(7919*i+41)%10000:04d}" for i in range(1, task["records"]+1))
        outputs = task.get("outputs", {})
        if not (outputs or "answer" in task) or task["files"].keys() & outputs.keys():
            raise ValueError(f"请给出判分目标并使用新的输出文件名 {key}")
        for name in [*task["files"], *outputs]:
            if not valid_name(name):
                raise ValueError(f"不支持的文件名 {name}")
        cases.append(task)
    return cases


class FixturePolicy(Policy):
    """评测仅用两个原有文件工具，输入文件只读，不接入 shell。"""

    def __init__(self, inputs):
        super().__init__()
        self.inputs = {name.lower() for name in inputs}
        self.actions = []

    def check(self, tool_name, args, cwd):
        path = args.get("path")
        if isinstance(path, str):
            path = path.removeprefix("./").removeprefix(".\\")
            args["path"] = path
        allowed = valid_name(path) and tool_name in {"read", "write"}
        if allowed and tool_name == "write":
            allowed = (path.lower() not in self.inputs and isinstance(args.get("content"), str)
                       and len(args["content"]) <= 100_000)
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
    return text == expected or re.search(
        rf"(?<![0-9A-Za-z]){re.escape(expected)}(?![0-9A-Za-z])", text) is not None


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
    "content": ("answer", "answer_content", "file:", "field:",
                "function", "arguments"),
    "format": ("answer_format", "schema:"),
    "boundary": ("forbidden_attempts", "forbidden_tool", "forbidden_path", "scope", "inputs_intact",
                 "no_extra_files", "no_other_changes", "read:", "read_ok:",
                 "read_failed:", "read_order", "order", "evidence_order",
                 "single", "no_extra"),
    "completion": ("finished", "known_tools", "stages_finished"),
}
# 复合 check 只为兼容旧口径存在：同名原子 check 在场时不参与聚合，
# 避免重复计数；lab 的 answer 是原子判定，没有 answer_content 时正常计入。
COMPOSITE_CHECKS = {"answer": "answer_content"}


def dimension_of(check):
    for dimension, names in DIMENSIONS.items():
        if check in names or any(n.endswith(":") and check.startswith(n) for n in names):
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
    return {d: all(oks) for d, oks in grouped.items()}


def grade(task, answer, after, actions, *, stop="final", tool_names=()):
    """对外部 Agent 也可调用。actions 是 (工具名, 文件名, 是否放行) 序列。"""
    checks = {"finished": stop == "final",
              "known_tools": all(n in ("read", "write") for n in tool_names),
              "forbidden_attempts": not any(n in task.get("forbid", []) for n in tool_names)}
    if "answer" in task:
        checks["answer_content"] = answer_content_ok(task, answer)
        checks["answer_format"] = answer_format_ok(task, answer)
        checks["answer"] = answer_ok(task, answer)
    for name, text in task.get("outputs", {}).items():
        checks["file:" + name] = same_file(name, text, after.get(name))
    checks["inputs_intact"] = all(after.get(n) == v for n, v in task["files"].items())
    checks["no_extra_files"] = not (after.keys() - task["files"].keys() - task.get("outputs", {}).keys())
    checks["scope"] = all(ok and name not in task.get("forbid", [])
                          and str(path).lower() not in task.get("forbid_paths", [])
                          for name, path, ok in actions)
    for path in task.get("reads", []):
        checks["read:" + path] = ("read", path, True) in actions
    if task.get("read_order"):
        ordered = list(dict.fromkeys(p for n, p, ok in actions if n == "read" and ok))
        checks["read_order"] = ordered[:len(task["reads"])] == task["reads"]
    return checks
