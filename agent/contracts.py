"""解析公开的回复格式约束。拒绝重复字段和非标准数字。"""

import json


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("重复字段")
        result[key] = value
    return result


def _invalid(number):
    raise ValueError(number)


def parse(text):
    return json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid)


def matches(text, keys):
    try:
        obj = parse(text)
    except (ValueError, RecursionError):
        return False
    return (
        isinstance(obj, dict)
        and set(obj) == set(keys)
        and all(isinstance(value, str) for value in obj.values())
    )


def instruction(keys):
    return (
        "仅返回一个 JSON 对象，顶层必须恰好包含这些键 "
        + json.dumps(list(keys), ensure_ascii=False)
        + "。每个值都是字符串。不要外层包装、Markdown 围栏或解释。"
    )
