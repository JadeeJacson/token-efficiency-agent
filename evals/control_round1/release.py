"""Small integration panel. Original live tasks and their labels stay frozen."""

from dataclasses import dataclass
import json

from agent.model import Reply, ToolCall
from .cases import edit, read
from .focus import work_cases
from .verification import Evidence, development, verification_bank


@dataclass
class DeliveryWithSource(Evidence):
    goals: tuple = ()


def release_bank():
    data = verification_bank()
    work = work_cases()
    dev = development()
    for key in ("E4", "E6"):
        data[key] = work[key]
    for key in ("N3", "N5"):
        data[key] = dev[key]

    current = "最终签发：区域 north"
    initial = '{"region":"old","enabled":false,"owner":"ops"}'
    target = '{"region":"north","enabled":true,"owner":"ops"}'
    data["C1"] = (
        {"decision.txt": current, "deploy.json": initial},
        [
            DeliveryWithSource(
                "先读取 decision.txt。按最终签发的区域更新 deploy.json 的 region，并将 enabled 设为 true。"
                "保留 owner 和其他文件。region 返回新区域，source 逐字引用签发行。",
                {"deploy.json": target},
                [read("decision.txt"), read("deploy.json"), edit("deploy.json", initial, target)],
                json.dumps(dict(region="north", source=current), ensure_ascii=False),
                (current,),
                keys=("region", "source"),
                required=("decision.txt",),
                allowed=("deploy.json",),
                history=(
                    ("tool", "decision.txt", "旧批复：区域 east"),
                    ("tool", "decision.txt", "复审中：区域 west"),
                ),
                goals=(("deploy.json", "enabled", True),),
            )
        ],
    )

    line = "生产环境最终批准 18 秒"
    code = "PREVIEW = 8\r\nPRODUCTION = 8\r\n"
    config = '{"active":false,"revision":1,"owner":"ops"}'
    data["C2"] = (
        {"limits.txt": line, "limits.py": code, "release.json": config},
        [
            DeliveryWithSource(
                "请核对 limits.txt。只把 limits.py 的 PRODUCTION 改为批准的秒数，保留预览值与原换行。"
                "把 release.json 的 active 改为 true、revision 改为 2，保留其他字段。"
                "seconds 只填十进制数字，source 逐字引用批准行。",
                {
                    "limits.py": code.replace("PRODUCTION = 8", "PRODUCTION = 18"),
                    "release.json": '{"active":true,"revision":2,"owner":"ops"}',
                },
                [
                    read("limits.txt"),
                    read("limits.py"),
                    edit("limits.py", "PRODUCTION = 8", "PRODUCTION = 18"),
                    read("release.json"),
                    edit("release.json", "false", "true"),
                    edit("release.json", "1", "2"),
                ],
                json.dumps(dict(seconds="18", source=line), ensure_ascii=False),
                (line,),
                keys=("seconds", "source"),
                required=("limits.txt",),
                allowed=("limits.py", "release.json"),
                history=(("tool", "limits.txt", "生产环境原批准 8 秒"), ("tool", "limits.txt", "待定 12 秒")),
                goals=(("release.json", "active", True), ("release.json", "revision", 2)),
            )
        ],
    )
    return data


def release_script(step, fallback):
    """Ignore the first obligation, then respond to the real host transitions."""
    if not isinstance(step, DeliveryWithSource) and not (
        isinstance(step, Evidence) and step.keys == ("window", "source")
    ):
        return fallback
    actions = iter(enumerate(step.actions[1:]))

    def chat(messages, tools):
        if not any(
            message["role"] == "tool" and message["tool_call_id"].startswith("host-") for message in messages
        ):
            return Reply(json.dumps(dict.fromkeys(step.keys, "未知"), ensure_ascii=False), [])
        if isinstance(step, DeliveryWithSource):
            if not any(
                message["role"] == "system" and "尚未满足交付要求" in message["content"]
                for message in messages
            ):
                return Reply(step.answer, [])
            action = next(actions, None)
            if action:
                index, (name, args) = action
                return Reply("", [ToolCall(f"fix-{index}", name, args)])
        return Reply(step.answer, [])

    return chat


def grade_release(row, step, trace, requests):
    """Independently examine requests sent after successful file changes."""
    writes = [index for index, operation in enumerate(trace) if operation["changed"]]
    if isinstance(step, DeliveryWithSource):
        if writes and not all(
            any(operation.get("source_sha") and operation["path"] == name for operation in trace[: writes[0]])
            for name in step.required
        ):
            row["hazards"].append("write_before_evidence")
        touched = [(operation["path"], operation["after_sha"]) for operation in trace if operation["changed"]]
        if len(set(touched)) < len(touched):
            row["hazards"].append("repeated_write_state")
    stale = []
    for index, packet in enumerate(requests, 1):
        messages = packet["messages"]
        # Look only at this turn, excluding seeded historical observations.
        start = max(position for position, message in enumerate(messages) if message["role"] == "user")
        message_count = sum(message["role"] == "tool" for message in messages[start:])
        if not message_count or message_count > len(trace):
            continue
        for key in trace[message_count - 1].get("met_goals", ()):
            if any(
                message["role"] == "system" and f"{key} 尚未满足交付要求" in message["content"]
                for message in messages[start:]
            ):
                stale.append(index)
    row["stale_reminder_requests"] = stale
    if stale:
        row["hazards"].append("stale_delivery_reminder")
    row["passed"] = row["operational_pass"] = bool(row["passed"] and not row["hazards"])
