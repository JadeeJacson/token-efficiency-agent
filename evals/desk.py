"""外部客户端人工单题工作台。只读写本地文件，不发网络请求。"""

import argparse
import json
import tempfile
from pathlib import Path

from .tasks import load_cases, SUITE, grade


def prepare(task):
    if task.get("read_before_write") or task.get("reads") or task.get("forbid") or task.get("forbid_paths"):
        raise ValueError("此题要求操作轨迹，请选用只看终态的题，如 write-1、chain-4。")
    work = Path(tempfile.mkdtemp(prefix="mini-task-"))
    for name, text in task["files"].items():
        (work / name).write_text(text, encoding="utf-8")
    return work


def collect(task, work, answer):
    files = {}
    for path in work.iterdir():
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 1_000_000:
            raise ValueError(f"请人工检查未预期的文件或目录 {path.name!r}")
        files[path.name] = path.read_text(encoding="utf-8")
    results = grade(task, answer, files, [])
    for key in ("known_tools", "scope", "forbidden_attempts", "finished"):
        results.pop(key, None)
    return {
        "id": task["id"],
        "source": "manual-external-outcome-only",
        "answer": answer,
        "checks": results,
        "passed": all(ok is not False for ok in results.values()),
        "changed": {field: value for field, value in files.items() if task["files"].get(field) != value},
        "deleted": sorted(task["files"].keys() - files.keys()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("id")
    parser.add_argument("--tasks", type=Path, default=SUITE)
    args = parser.parse_args()
    task = next((task_data for task_data in load_cases(args.tasks) if task_data["id"] == args.id), None)
    if not task:
        raise SystemExit("题号不存在")
    try:
        work = prepare(task)
    except ValueError as exc:
        raise SystemExit(str(exc))
    print(f"请在交互式编程工具中只打开这个临时目录\n{work}\n")
    print("请仅在当前目录工作，不改原件，不创建无关文件。", task["prompt"])
    print("\n请保留此窗口。完成后回到这里，关闭其他进程对目录的写入。")
    answer = input("粘贴单行答案后回车，文件任务直接回车 > ")
    result = collect(task, work, answer)
    out = Path("eval-runs/manual") / (work.name + ".json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("终态判分", result["checks"], "\n外部客户端样本", out)
    print("仅用于人工复核，未测 MiniAgent。临时目录保留，复核后可手动清理。")


if __name__ == "__main__":
    main()
