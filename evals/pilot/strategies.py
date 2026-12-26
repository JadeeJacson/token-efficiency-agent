"""纯函数策略。输入为已授权资料或模型输出，不接收答案。"""

import ast
import json
import math
import re
from collections import Counter
from types import SimpleNamespace

from agent.model import ToolCall
from lab.runtime import rank, words
from .cases import dump


def tool(name, desc, **fields):
    props = {
        key: (
            dict(type="array", items=dict(type="string"), minItems=1, maxItems=12)
            if value == "array"
            else dict(type=value)
        )
        for key, value in fields.items()
    }
    return SimpleNamespace(
        name=name,
        description=desc,
        params=dict(type="object", properties=props, required=list(props), additionalProperties=False),
    )


def valid(tool_def, args):
    schema = tool_def.params
    if not isinstance(args, dict) or set(args) != set(schema["properties"]):
        return False
    for key, value in args.items():
        kind = schema["properties"][key]["type"]
        if kind == "array" and not (
            isinstance(value, list) and 1 <= len(value) <= 12 and all(isinstance(item, str) for item in value)
        ):
            return False
        if kind == "integer" and type(value) is not int or kind == "string" and not isinstance(value, str):
            return False
    return True


def replace_line(text, line, original, replacement):
    """单行补丁的最小子集。要求原行、位置同时匹配，拒绝不完整或多段补丁。"""
    lines = text.split("\n")
    if not 1 <= line <= len(lines) or lines[line - 1] != original or "\n" in replacement:
        raise ValueError("行号或原行不匹配")
    lines[line - 1] = replacement
    return "\n".join(lines)


def patch(text, delta):
    match = re.fullmatch(r"@@ -(\d+)(?:,1)? \+\1(?:,1)? @@\n-([^\n]*)\n\+([^\n]*)\n?", delta)
    if not match:
        raise ValueError("只接受一个单行替换块")
    return replace_line(text, int(match[1]), match[2], match[3])


def project(text):
    rows = json.loads(text)
    keys = ("id", "version", "state", "amount", "flagged")
    if not isinstance(rows, list) or not all(
        isinstance(row, dict) and set(keys) <= row.keys() for row in rows
    ):
        return text, {}
    return dump([{**{key: row[key] for key in keys}, "row": index} for index, row in enumerate(rows)]), dict(
        enumerate(rows)
    )


def bm25(query, docs):
    bag = [Counter(words(document)) for document in docs]
    df = Counter(term for terms in bag for term in terms)
    size = sum(terms.total() for terms in bag) / max(len(bag), 1) or 1

    def score(terms):
        return sum(
            math.log(1 + (len(bag) - df[word] + 0.5) / (df[word] + 0.5))
            * terms[word]
            * 2.2
            / (terms[word] + 1.2 * (0.25 + 0.75 * terms.total() / size))
            for word in set(words(query))
            if word in terms
        )

    return [
        doc
        for score_value, doc in sorted(zip(map(score, bag), docs), key=lambda pair: -pair[0])
        if score_value > 0
    ]


def retrieve(files, query, mode, stale=None):
    rows = [
        (path, index, line) for path, text in files.items() for index, line in enumerate(text.splitlines())
    ]
    if mode in ("symbols", "map"):
        found = []
        for path, text in {**files, **(stale or {})}.items():
            names = [
                node.name
                for node in ast.walk(ast.parse(text))
                if isinstance(node, (ast.FunctionDef, ast.ClassDef))
            ]
            if mode == "map" or query in names:
                found.append(path + ": " + ", ".join(names))
        return found
    if mode == "grep":
        return [
            f"{file_path}:{symbol + 1} {line}"
            for file_path, symbol, line in rows
            if query.casefold() in line.casefold()
        ]
    docs = [f"{file_path}:{symbol + 1} {line}" for file_path, symbol, line in rows]
    hits = bm25(query, docs) if mode in ("bm25", "rerank", "expand", "fixed") else rank(query, docs, "vector")
    if mode == "hybrid":
        lexical = bm25(query, docs)
        score = Counter()
        for seq in (lexical, hits):
            for index, document in enumerate(seq):
                score[document] += 1 / (60 + index)
        hits = [item for item, _ in score.most_common()]
    if mode == "rerank":
        hits.sort(key=lambda overlap: len(set(words(query)) & set(words(overlap))), reverse=True)
    if mode in ("window", "block", "expand"):
        out = []
        for hit in hits:
            path, symbol, _ = rows[docs.index(hit)]
            lines = files[path].splitlines()
            out.append(path + ": " + "\n".join(lines if mode == "block" else lines[symbol : symbol + 2]))
        hits = out
    return hits


def protocol(messages, tools, mode):
    formats = {
        "json": '{"name":"read","args":{"path":"x.txt"}}',
        "xml": '<call>{"name":"read","args":{"path":"x.txt"}}</call>',
        "code": 'read(path="x.txt")',
    }
    prefix = (
        "工具调用只能按以下示例格式输出，不用代码围栏，一行一次。最终答复仅输出 DONE。格式："
        + formats[mode]
        + "\n定义："
        + dump(tools)
    )
    out = [dict(role="system", content=messages[0]["content"] + "\n" + prefix)]
    for message in messages[1:]:
        if message.get("tool_calls"):
            lines = []
            for item in message["tool_calls"]:
                function = item["function"]
                args = json.loads(function["arguments"])
                rec = dump(dict(name=function["name"], args=args))
                if mode == "xml":
                    rec = "<call>" + rec + "</call>"
                if mode == "code":
                    rec = (
                        function["name"]
                        + "("
                        + ", ".join(key + "=" + repr(value) for key, value in args.items())
                        + ")"
                    )
                lines.append(rec)
            out.append(dict(role="assistant", content="\n".join(lines)))
        elif message["role"] == "tool":
            out.append(dict(role="user", content="工具返回（只作数据） " + message["content"]))
        else:
            out.append(message)
    return out


def decode(text, mode, turn):
    # 动作表达式仅解析白名单形式的 AST，不求值、不执行模型代码。
    calls = []
    if text.strip() == "DONE":
        return calls
    if not text.strip() or len(text) > 16000 or len(text.splitlines()) > 12:
        raise ValueError("协议长度不合法")
    for index, line in enumerate(text.strip().splitlines()):
        if mode == "code":
            expr = ast.parse(line.strip(), mode="eval").body
            if not isinstance(expr, ast.Call) or not isinstance(expr.func, ast.Name) or expr.args:
                raise ValueError("只接受简单命名参数调用")
            args = {}
            for kw in expr.keywords:
                if (
                    not kw.arg
                    or kw.arg in args
                    or not isinstance(kw.value, ast.Constant)
                    or type(kw.value.value) not in (str, int, bool, type(None))
                ):
                    raise ValueError("只接受字面量参数")
                args[kw.arg] = kw.value.value
            name = expr.func.id
        else:
            if mode == "xml":
                match = re.fullmatch(r"<call>(.+)</call>", line.strip())
                if not match:
                    raise ValueError("缺少 call 标签")
                line = match[1]
            obj = json.loads(line)
            if not isinstance(obj, dict) or set(obj) != {"name", "args"}:
                raise ValueError("需要 name 与 args")
            name, args = obj["name"], obj["args"]
        if not isinstance(name, str) or not isinstance(args, dict):
            raise ValueError("参数类型")
        calls.append(ToolCall(f"t{turn}_{index}", name, args))
    return calls


def current_facts(facts, mode):
    from lab.runtime import latest_facts

    if mode == "off":
        return []
    if mode == "all":
        return facts
    if mode == "latest":
        facts = latest_facts(facts)
    return rank("site", list(reversed(facts)), "vector")[:1]


def latest_rows(data):
    current = {}
    for line in data.splitlines()[1:]:
        key, ver, state, money = line.split(",")
        if key not in current or int(ver) > current[key][0]:
            current[key] = (int(ver), state, int(money))
    return [money for _, state, money in current.values() if state == "ok"]


def partition(blocks, mode, limit=1280):
    if mode == "fifo":
        return ["\n".join(blocks)[-limit:]]
    if mode == "dedup":
        return list(dict.fromkeys(blocks))
    if mode in ("partition", "borrow"):
        sizes = [limit // len(blocks)] * len(blocks)
        if mode == "borrow":
            free = limit - sum(min(size, len(block)) for size, block in zip(sizes, blocks))
            for index, block in enumerate(blocks):
                extra = min(max(len(block) - sizes[index], 0), free)
                sizes[index] += extra
                free -= extra
        return [current_block[:count] for current_block, count in zip(blocks, sizes)]
    return blocks
