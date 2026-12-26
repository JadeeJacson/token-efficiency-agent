"""本地阅卷。默认只列失败项，指定题号可回看，--regrade 用当前判分器复核。"""

import argparse
import json
from pathlib import Path

from .report import show
from .run import digest
from .tasks import SUITE, grade, load_cases


def read_artifact(folder, relative):
    path = (folder / relative).resolve()
    if not path.is_relative_to(folder.resolve()):
        raise ValueError("无效的报告路径")
    return path.read_text(encoding="utf-8")


def regrade(task, data):
    files = {**task["files"], **data["changed"]}
    for name in data["deleted"]:
        files.pop(name, None)
    return grade(
        task,
        data["answer"],
        files,
        list(map(tuple, data["actions"])),
        stop=data["stop"],
        tool_names=data["tool_names"],
        evidence=data.get("evidence", ()),
        read_delivery=data.get("read_delivery", "legacy"),
    )


def render_trace(raw):
    for line in raw.splitlines():
        event = json.loads(line)
        if "msg" in event:
            msg = event["msg"]
            text = msg.get("content", "")
            if msg.get("tool_calls"):
                text += json.dumps(msg["tool_calls"], ensure_ascii=False)
            print(f"  {msg['role']:10} {text[:400]!r}")
        elif event.get("event") == "model":
            print(f"  第 {event['turn']} 轮  {event['ms']} ms  {event['usage']!r}")
        elif event.get("event") == "tool":
            print(f"  {event['name']!r}  {event['status']}  {event['ms']} ms")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--id")
    parser.add_argument("--trial", type=int)
    parser.add_argument("--regrade", action="store_true")
    parser.add_argument("--tasks", type=Path)
    args = parser.parse_args()
    report = json.loads(read_artifact(args.folder, "report.json"))
    config = report["config"]
    print(config["model"], "完整" if report["complete"] else "部分结果")
    show(report["summary"])
    if args.regrade:
        snapshot = args.folder / "tasks.json"
        original = (
            json.loads(read_artifact(args.folder, "tasks.json"))
            if args.tasks is None and snapshot.exists()
            else load_cases(args.tasks or SUITE, archived=True)
        )
        cases = {task["id"]: task for task in original}
        selected = [cases[identifier] for identifier in config["ids"]]
        if digest(json.dumps(selected, sort_keys=True)) != config["suite_sha"]:
            raise SystemExit("题目内容变更，请用 --tasks 指定原题库")
    checked = changed = 0
    for row in report["trials"]:
        if args.id and args.id != row["id"] or args.trial and args.trial != row["trial"]:
            continue
        label = f"{row['id']} #{row['trial']}"
        if not row["passed"] or args.id:
            print(
                label,
                row["status"],
                row["error"] or [key for key, value in row["checks"].items() if value is False],
            )
        if args.id:
            render_trace(read_artifact(args.folder, row["trace"]))
        if args.regrade and row["status"] != "error":
            data = json.loads(read_artifact(args.folder, row["outcome"]))
            checks = regrade(cases[row["id"]], data)
            checked += 1
            if checks != row["checks"]:
                changed += 1
                print(
                    label,
                    "判分项变更",
                    row["passed"],
                    "→",
                    all(value is not False for value in checks.values()),
                    checks,
                )
    if args.regrade:
        print(f"已复核 {checked} 条，判分项有变化 {changed} 条。原报告保留。")


if __name__ == "__main__":
    main()
