"""导出每个配置一个 Batch JSONL，按 custom_id 验证回收；不自动上传或付费。"""

import argparse
import json
from pathlib import Path

from agent.model import Reply
from .cases import digest
from .decision import Arm, decision, grade, record, request
from .model_score import report
from .models import load
from .run import atomic


def requests(manifest, tasks):
    for uid, job in manifest["jobs"].items():
        arm = Arm(**manifest["arms"][job["arm"]])
        model = manifest["profiles"][arm.model]["model"]
        body = request(model, arm.effort, decision(tasks[job["id"]], arm), manifest["maximum"], arm.budget)
        yield (
            job,
            dict(
                custom_id=uid + "-" + digest(body)[:20], method="POST", url="/v1/chat/completions", body=body
            ),
        )


def export(root, manifest, tasks):
    from contextlib import ExitStack

    with ExitStack() as stack:
        files = {
            arm: stack.enter_context((root / (arm + ".jsonl")).open("x", encoding="utf-8"))
            for arm in manifest["arms"]
        }
        for job, req in requests(manifest, tasks):
            files[job["arm"]].write(json.dumps(req, ensure_ascii=False) + "\n")
    print(root, "已导出分组输入，未提交云端。")


def collect(root, paths, prices=None):
    manifest = load(root / "manifest.json")
    tasks = load(root / "tasks.json")
    if manifest["mode"] != "batch" or digest(tasks) != manifest["suite"]:
        raise ValueError("批次或题集快照不符")
    expected = {req["custom_id"]: (job, req["body"]) for job, req in requests(manifest, tasks)}
    rows = []
    for path in paths:
        with path.open(encoding="utf-8-sig") as stream:
            for line in stream:
                obj = json.loads(line)
                key = obj["custom_id"]
                if key not in expected:
                    raise ValueError("未知或重复的 custom_id")
                job, body = expected.pop(key)
                resp = obj.get("response") or {}
                if obj.get("error") or resp.get("status_code", 200) != 200 or not resp.get("body"):
                    raise ValueError(f"请求失败 {key}")
                data = resp["body"]
                model = data["model"]
                if model != body["model"] and not model.startswith(body["model"] + "-"):
                    raise ValueError(f"返回模型不符 {key}")
                choice = data["choices"][0]
                msg = choice["message"]
                reply = Reply(
                    msg.get("content") or "",
                    msg.get("tool_calls") or [],
                    data.get("usage") or {},
                    model,
                    choice.get("finish_reason"),
                )
                passed, reason = grade(tasks[job["id"]], reply)
                call = record("decide", manifest["arms"][job["arm"]]["model"], body, reply, None)
                rows.append(
                    dict(
                        **job, calls=[call], diagnostics={}, passed=passed, reason=reason, error=None, ms=None
                    )
                )
    if expected:
        raise ValueError(f"缺少 {len(expected)} 个结果")
    for row in rows:
        atomic(root / "results" / (row["uid"] + ".json"), row)
    return report(root, manifest, rows, prices)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("files", type=Path, nargs="+")
    parser.add_argument("--prices", type=Path)
    args = parser.parse_args()
    collect(args.root, args.files, load(args.prices) if args.prices else None)
