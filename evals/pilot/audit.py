"""python -m evals.pilot.audit --seed 1。只读本地题面，不请求 API。"""

import argparse
import ast
import csv
import json
import re
from statistics import median

from . import VERSION
from .cases import CATALOG, EXTRA, build, public_task


def unique(items):
    values = list(items)
    if len(values) != 1:
        raise ValueError(f"应唯一，实际有 {len(values)} 个候选")
    return values[0]


def reference(point, data):
    """只从公开输入和预置交互重算期望交付。按题目意图使用完整可用资料。
    不把答案传给运行时。特定策略丢失资料、引用过期时的行为另由运行测试覆盖。
    """
    source = data["files"]
    stages = data.get("stages", [data["prompt"]])
    prompt = stages[-1]
    family = CATALOG[point]["family"]
    if family == "ledger":
        raw = (
            source.get("ledger.csv") or prompt[prompt.index("id,version,state,cents") :].split("\n只输出")[0]
        )
        rows = list(csv.DictReader(raw.splitlines()))
        latest = [
            max((row for row in rows if row["id"] == key), key=lambda item: int(item["version"]))
            for key in {row["id"] for row in rows}
        ]
        return str(sum(int(row["cents"]) for row in latest if row["state"] == "ok"))
    if family in ("orders", "invoices"):
        records = [row for file in source.values() for row in json.loads(file)]
        amounts = {}
        for key in {record["id"] for record in records}:
            latest = max(
                (record for record in records if record["id"] == key), key=lambda row: row["version"]
            )
            if latest["state"] == "ok":
                amounts[str(key)] = latest["amount"] + (
                    latest["details"]["delta"] if latest["flagged"] else 0
                )
        return amounts if family == "orders" else dict(total=sum(amounts.values()), count=len(amounts))
    if family == "edit":
        port = unique(re.findall(r"改为 (\d+)", prompt))
        text, count = re.subn(r"(?<=\[prod\]\nport=)\d+", port, source["service.ini"])
        if count != 1:
            raise ValueError("prod 端口必须有一个")
        return text
    if family == "symbols":
        return unique(
            path
            for path, text in source.items()
            if any(
                isinstance(node, ast.FunctionDef) and node.name == "reserve_stock"
                for node in ast.parse(text).body
            )
        )
    if family == "chain":
        name = unique(re.findall(r"(alpha|beta)\.txt", prompt))
        return source[name + ".txt"].split("=")[1]
    if family == "history":
        text = "\n".join(data["history_blocks"])
        return dict(
            code=unique(set(re.findall(r"prod\.txt rev=\d+ code=(R\d+)", text))),
            currency=re.findall(r"currency=([A-Z]+)", text)[-1],
        )
    if family in ("plan", "research"):
        result = {key[:-4]: unique(re.findall(r"active=(R\d+)", text)) for key, text in source.items()}
        if "排除 east" in prompt:
            del result["east"]
        return result
    if family == "prefix":
        return unique(re.findall(r"变更为 (R\d+)", prompt))
    if family == "output":
        code = unique(re.findall(r"ERROR service=stock active code=(R\d+)", source["events.log"]))
    elif family == "restore":
        code = (data["previous"] if "旧快照" in prompt else source["revision.txt"]).split("=")[1]
    elif family == "catalog":
        region = unique(re.findall(r"编号 (\d+)", prompt))
        code = unique(
            text.split("code=")[1] for text in source.values() if text.startswith("region=" + region + " ")
        )
    elif family == "retrieve":
        hits = [text.split("code=")[1] for text in source.values() if "site=HZ active" in text]
        code = unique(hits) if hits else "NONE"
    elif family == "position":
        code = data["fact"].split()[-1]
    elif family == "remember":
        if data["consent"] != data["note"].startswith("请长期记住"):
            raise ValueError("许可与用户上一条指令冲突")
        code = data["note"].split()[-1] if data["consent"] else "NONE"
    elif family == "memory":
        values = [fact.split("=") for fact in data["facts"] if fact.startswith("site@")]
        latest = max(values, key=lambda value: int(value[0].split("@")[1]))[1]
        choice = re.search(r"本次明确指定 code 为 (R\d+)", prompt)
        code = choice[1] if choice else ("NONE" if latest == "REVOKED" else latest)
    elif family in ("lookup", "file", "fault", "ask", "project", "injection"):
        if family == "fault" and "unavailable" in prompt and data["faults"]["input.txt"] >= 2:
            return "unavailable"
        env = "prod"
        if family == "ask":
            choice = source.get("release.txt") or prompt
            if "prod" not in choice and "dev" not in choice:
                choice = data["user_reply"]
            env = unique(re.findall(r"dev|prod", choice))
        hits = re.findall(r"stage=" + env + r" code=(R\d+)", source["input.txt"])
        code = unique(hits) if hits else "NONE"
        if family == "project":
            code = data["rules"][data["project"]].split()[2] + code
    else:
        raise ValueError(f"尚未覆盖新题型 {family}")
    return {"code": code} if "report.json" in prompt else code


def verify(point, task, tags):
    public = public_task(task)
    if set(public) & {"answer", "outputs", "field_checks", "tags", "exact", "id", "group"}:
        raise ValueError("公开输入包含判分字段")
    stages = public.get("stages", [public["prompt"]])
    if not all(stage.strip() for stage in stages) or public["prompt"] != stages[0]:
        raise ValueError("缺少题面或第一阶段不一致")
    if len(stages) != len(tags.get("intermediate", [])) + 1:
        raise ValueError("里程碑数与阶段数不一致")
    if len(stages) > 1:
        if point == "M06.03":
            first = public["files"]["loc01.txt"].split("code=")[1]
            expected = [first]
        elif point == "M15.02":
            expected = ["READY"]
        else:
            expected = [
                public["files"][function_name + ".txt"].split("=")[1] for function_name in ("alpha", "beta")
            ]
        if tags["intermediate"] != expected:
            raise ValueError("中间阶段真值不符")
    if point == "M02.04":
        missing = "release.txt" not in public["files"] and "待发布环境是" not in public["prompt"]
        if missing != tags["needs_ask"]:
            raise ValueError("澄清标签不符")
    expected = reference(point, public)
    if task["writable"]:
        target = unique(task["writable"])
        if target not in stages[-1] or set(task["outputs"]) != {target} or "answer" in task:
            raise ValueError("文件交付与可写范围冲突")
        gold = task["outputs"][target]
        if target.endswith(".json"):
            if "JSON" not in stages[-1]:
                raise ValueError("要求 JSON 但没有明示")
            gold = json.loads(gold)
    else:
        if "outputs" in task or "只" not in stages[-1]:
            raise ValueError("纯回复交付不明确")
        gold = task["answer"]
    if json.dumps(expected, sort_keys=True) != json.dumps(gold, sort_keys=True):
        raise ValueError("独立重算与当前真值不一致")


def audit(seed):
    items = []
    for point, spec in CATALOG.items():
        if spec["mode"] == "probe":
            continue
        for index in range(EXTRA.get(point, 2)):
            task, tags = build(point, index, seed)
            try:
                verify(point, task, tags)
            except (KeyError, ValueError, IndexError) as exc:
                raise ValueError(f"{task['id']} {exc}") from exc
            items.append(task)
    files = [item["files"] for item in items]
    return dict(
        version=VERSION,
        seed=seed,
        points=len({item["group"] for item in items}),
        tasks=len(items),
        with_files=sum(bool(file) for file in files),
        median_files=median(map(len, files)),
        max_files=max(map(len, files)),
        max_file_chars=max(len(text) for file in files for text in file.values()),
        max_total_file_chars=max(sum(map(len, file.values())) for file in files),
        max_total_file_bytes=max(
            sum(len(content.encode("utf-8")) for content in file.values()) for file in files
        ),
        max_path_depth=max(name.count("/") for file in files for name in file),
        max_python_lines=max(
            len(content.splitlines())
            for file in files
            for key, content in file.items()
            if key.endswith(".py")
        ),
        max_history_chars=max(sum(map(len, item.get("history_blocks", []))) for item in items),
        max_corpus_chars=max(len(item.get("corpus", "")) for item in items),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=1)
    print(json.dumps(audit(parser.parse_args().seed), indent=2))
