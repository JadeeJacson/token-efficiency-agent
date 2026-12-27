"""按固定版本导入公开题，只读取 JSON，不执行数据集内代码。"""

import argparse
import hashlib
import json
import random
import re
from pathlib import Path
from urllib.request import urlopen

GSM = "https://raw.githubusercontent.com/openai/grade-school-math/3101c7d5072418e28b9008a6636bde82a006892c/grade_school_math/data/test.jsonl"
BF = "https://raw.githubusercontent.com/ShishirPatil/gorilla/6ea57973c7a6097fd7c5915698c54c17c5b1b6c8/berkeley-function-call-leaderboard/bfcl_eval/data/"
SOURCES = {
    "gsm": (GSM, "3730d312f6e3440559ace48831e51066acaca737f6eabec99bccb9e4b3c39d14"),
    "questions": (
        BF + "BFCL_v4_simple_python.json",
        "82dd63ba502eb2520c6b5d1d9a5c4b590e03ff261565175561f6228a367d1991",
    ),
    "answers": (
        BF + "possible_answer/BFCL_v4_simple_python.json",
        "90cd5bc653690ee8e459b5b3f3fc9458606f7f3fcbf795bb51b7dc581f8c86dc",
    ),
}


def source(key, folder):
    url, expected = SOURCES[key]
    if folder:
        data = (folder / (key + ".jsonl")).read_bytes()
    else:
        with urlopen(url, timeout=60) as response:
            data = response.read()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"{key} 原始文件校验失败")
    return [json.loads(line) for line in data.splitlines()]


def gsm_tasks(data, size):
    for index in random.Random(42).sample(range(len(data)), size):
        row = data[index]
        answer = row["answer"].rsplit("#### ", 1)[1].strip().replace(",", "")
        yield dict(
            id=f"gsm-{index}",
            group="gsm-file",
            split="test",
            files={"question.txt": row["question"]},
            reads=["question.txt"],
            prompt="Read question.txt. Solve the problem and reply with only the final number, no commas or units.",
            answer=answer,
        )


def convert(schema):
    result = dict(schema)
    result["type"] = {"dict": "object", "float": "number"}.get(schema["type"], schema["type"])
    if "items" in schema:
        result["items"] = convert(schema["items"])
    if "properties" in schema:
        result["properties"] = {key: convert(value) for key, value in schema["properties"].items()}
    return result


def bf_tasks(questions, answers):
    truth = {item["id"]: item["ground_truth"][0] for item in answers}
    for question in questions[:32]:
        fn = question["function"][0]
        name = re.sub("[^a-zA-Z0-9_-]", "_", fn["name"])
        yield dict(
            id=question["id"].replace("_", "-"),
            group="bfcl-simple",
            split="test",
            files={},
            prompt=question["question"][0][0]["content"],
            function=dict(name=name, description=fn["description"], parameters=convert(fn["parameters"])),
            accepted=truth[question["id"]][fn["name"]],
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="本地原始数据目录，省略则从 GitHub 获取")
    parser.add_argument("--size", type=int, default=64, help="GSM8K 抽样数，1 至 1319")
    parser.add_argument("--out", type=Path, default=Path("eval-runs/public"))
    args = parser.parse_args()
    if not 1 <= args.size <= 1319:
        parser.error("size 应为 1 至 1319")
    groups = {
        "gsm": list(gsm_tasks(source("gsm", args.source), args.size)),
        "bfcl": list(bf_tasks(source("questions", args.source), source("answers", args.source))),
    }
    args.out.mkdir(parents=True, exist_ok=True)
    for name, cases in groups.items():
        path = args.out / (name + ".jsonl")
        path.write_text(
            "".join(json.dumps(case, ensure_ascii=False) + "\n" for case in cases), encoding="utf-8"
        )
        print(name, len(cases), path)


if __name__ == "__main__":
    main()
