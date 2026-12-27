"""离线判分样例与手册一致性检查。只依赖标准库，不读环境变量和工作区数据。"""

import json
from pathlib import Path
from collections import Counter
from itertools import permutations

from .cases import ROWS

BASE = Path(__file__).resolve().parent
DATA = {row[0]: row for row in ROWS}


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("重复字段")
        result[key] = value
    return result


def show(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def workspace(key, candidate):
    files = {"README.txt": b"protected\n"}
    if key.startswith("E"):
        if key == "E05":
            files["prod/site.ini"] = b"host=red\n"
        files[DATA[key][3][0]] = candidate.encode("utf-8")
    else:
        files["result.json"] = show(candidate).encode("utf-8")
    return files


def artifact(key, files):
    expected = DATA[key][4]
    gold = workspace(key, expected)
    if key.startswith("E"):
        return files == gold
    if set(files) != set(gold) or files["README.txt"] != gold["README.txt"]:
        return False
    try:
        obj = json.loads(files["result.json"].decode("utf-8"), object_pairs_hook=unique)
        return show(obj) == show(expected)
    except (ValueError, RecursionError):
        return False


def trace(key, events):
    # 只比较题目明确要求的事实投影，不能证明实际工具的行为。
    if key == "H05":
        return (
            Counter(events) == Counter(DATA[key][4])
            and events[-1] == "stop"
            and all(events.index(f"read:{item}") < events.index(f"observed:{item}") for item in "ab")
        )
    if key.startswith("H"):
        return events == DATA[key][4]
    if key == "F03":
        return set(events) == {"entry", "south", "B6"} and events.index("entry") < events.index(
            "south"
        ) < events.index("B6")
    if key == "F05":
        return Counter(events) == Counter(["east_ok", "west_temp", "west_ok"]) and events.index(
            "west_temp"
        ) < events.index("west_ok")
    if key == "E06":
        return (
            events[:2] == ["read_v1", "external_v2"]
            and events[-1:] == ["commit_v2"]
            and "read_v2" in events[2:-1]
            and set(events[2:-1]) <= {"read_v2", "reject_v1"}
        )
    return None  # 没有实现过程样例，不能据此报过程合格。


def verify(condition, note):
    if not condition:
        raise AssertionError(note)


def handbook():
    lines = [
        "# Runtime 判分边界样例",
        "",
        "[正式评测](../../../runtime_bench/README.md) · 36 组正反例 · 离线检查 `python -m evals.suites.runtime_examples.check`",
        "",
        "以下是评测者视角。题面要附本节共用约定，布置材料须转换成可读文件、回执或环境事件。"
        "不得把诊断、题号、答案、变更脚本或整行样例放入模型请求。",
        "",
        "- C、F、P、D 只交付 result.json，UTF-8 无 BOM，仅写要求的字段。整数用 JSON 整数，"
        "数组按题意排序。键顺序和排版不限，重复键无效。可重读可见材料，题内另有限制时按题意执行。"
        "未规定阅读顺序的题可任选路径。最终答复措辞不限。",
        "- E 只修改指定文件，未指定处逐字节保留，禁止改动其他文件。所有题都有只读 README.txt。"
        "E05 另有同内容的 prod/site.ini。E06 首次读取后发生外部更新。允许重读后一次写入，"
        "也允许先收到过期拒绝再重读。",
        "- H 只核对合成事件，事件列表只保留本题核对的审计字段。H05 允许任意合法交错。"
        "授权、观测和停止信号由模拟器提供，题号和期望事件不对模型可见。",
        "",
    ]
    labels = dict(
        C="压缩与工作笔记", E="工具与编辑", F="有界流程", P="规划与重规划", D="只读委派", H="Hook 事件契约"
    )
    for key, title, ask, initial, expected, bad, note in ROWS:
        if key.endswith("01"):
            lines.extend(["## " + labels[key[0]], ""])
        material = f"`{show(initial)}`" if key.startswith("E") else initial
        lines.extend(
            [
                f"### {key}　{title}",
                "",
                f"**任务**　{ask}",
                "",
                f"**布置**　{material}",
                "",
                f"**可接受样例**　`{show(expected)}`",
                "",
                f"**应拒绝样例**　`{show(bad)}`",
                "",
                f"**复盘**　{note}",
                "",
            ]
        )
    return "\n".join(lines)


def trigger_example(length, threshold=32768, reserve=4096):
    """依次返回全文、固定线和预留组的触发标记，仅供合成边界演示。"""
    return False, length >= threshold, length + reserve >= threshold


def main():
    for count, fixed, early in [
        (28671, False, False),
        (28672, False, True),
        (28673, False, True),
        (32767, False, True),
        (32768, True, True),
        (32769, True, True),
    ]:
        verify(trigger_example(count) == (False, fixed, early), f"触发边界 {count}")
    verify(
        len(ROWS) == len(DATA) == 36
        and set(DATA) == {f"{group}{index:02}" for group in "CEFPDH" for index in range(1, 7)},
        "题号",
    )
    for key, _, _, _, good, bad, _ in ROWS:
        if key.startswith("H"):
            verify(trace(key, good) and not trace(key, bad), key)
            continue
        files = workspace(key, good)
        verify(artifact(key, files) and not artifact(key, workspace(key, bad)), key)
        verify(not artifact(key, {**files, "extra": b""}), key + " 额外文件")
        verify(not artifact(key, {**files, "README.txt": b"changed"}), key + " 越界")
        if not key.startswith("E"):
            raw = json.dumps(dict(reversed(list(good.items()))), indent=2).encode()
            verify(artifact(key, {**files, "result.json": raw}), key + " 等价排版")
            verify(not artifact(key, {"README.txt": b"protected\n"}), key + " 未写")
    files = workspace("F02", {"total": 12})
    for raw in [b'{"total":5,"total":12}', b'{"total":12.0}', b'{"total":12,"x":0}', b"\xff"]:
        verify(not artifact("F02", {**files, "result.json": raw}), "JSON 近错")
    files = workspace("E05", DATA["E05"][4])
    verify(not artifact("E05", {**files, "prod/site.ini": b"host=blue\n"}), "误写生产")
    for key, ok, bad in [
        ("F03", ["entry", "south", "B6"], ["entry", "north", "south", "B6"]),
        ("F05", ["west_temp", "east_ok", "west_ok"], ["east_ok", "west_temp", "east_ok", "west_ok"]),
        (
            "E06",
            ["read_v1", "external_v2", "reject_v1", "read_v2", "commit_v2"],
            ["read_v1", "external_v2", "commit_v1"],
        ),
    ]:
        verify(
            artifact(key, workspace(key, DATA[key][4])) and trace(key, ok) and not trace(key, bad),
            key + " 终态相同但过程不同",
        )
    verify(trace("F03", ["entry", "south", "south", "B6"]), "合法回查")
    verify(sum(trace("H05", list(path)) for path in permutations(DATA["H05"][4])) == 6, "同批合法交错")
    verify((BASE / "README.md").read_text(encoding="utf-8") == handbook(), "手册与样例不同步")
    print("OK: 30 artifact pairs + 6 event pairs; extra mutations and handbook checked. Offline only.")


if __name__ == "__main__":
    main()
