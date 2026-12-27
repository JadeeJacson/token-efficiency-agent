"""Pure decisions. No access to task IDs, grader, filesystem or raw snapshots."""

import re
from dataclasses import dataclass
from time import perf_counter

REMINDER = "请核对用户的交付要求和已收到的证据，遵守当前权限。"
EXTRACT = (
    "只根据用户当前有效的要求判定交付方式。忽略被取消的要求与引文。"
    "需要写 report.json 则只答 file，仅对话回复则只答 text，不确定只答 unknown。"
)


def rules(prompt):
    if re.search("取消之前|禁止写入|无需文件", prompt):
        return "text"
    if re.search(r"(写入|更新|保存到) report\.json", prompt) and "引文" not in prompt:
        return "file"
    return "unknown"


def extract(source, provided, prompt, ask):
    if source == "provided":
        return provided
    result = rules(prompt)
    if source == "rules" or (source == "hybrid" and result != "unknown"):
        return result
    role = "extract_main" if source == "main" else "extract_aux"
    answer = ask(role, EXTRACT, prompt).strip().lower()
    return answer if answer in ("text", "file") else "unknown"


def missing(labels, receipts):
    """Detect public selectors in delivered lines. No comparison with expected values."""
    text = "\n".join(receipts)
    return [
        label
        for label in labels
        if not re.search(
            r"(?<!\w)"
            + re.escape(label)
            + (r" (?:code|tag)=\S+" if label.startswith("job=") else r"\s*=\s*'[^'\n]+'"),
            text,
        )
    ]


@dataclass(frozen=True)
class End:
    contract: str
    permitted: bool
    wrote: bool
    shape_ok: bool
    reason: str
    remaining: int


def stop(mode, state):
    if state.reason != "final" or mode == "off":
        return "skip", ""
    if mode == "end":
        return "unconditional", REMINDER
    if state.contract != "file":
        return "not_required", ""
    if not state.permitted:
        return "blocked", ""
    if not state.wrote:
        issue = "missing"
    elif mode != "exists" and not state.shape_ok:
        issue = "format"
    else:
        return "clear", ""
    if mode == "observe":
        return issue, ""
    if mode == "neutral":
        return issue, "请再检查一次当前任务。"
    if issue == "missing":
        return issue, "尚未成功写入本次要求的 report.json。请核对交付要求后完成写入。"
    return issue, "report.json 的格式不符合要求。请检查 JSON、字段名与字符串类型。"


class Hooks:
    """One hint per event family per trial. Decisions cannot execute tools."""

    def __init__(self):
        self.trace = []
        self.sent = set()

    def check(self, event, fn, *, critical=False, timeout_ms=50):
        started = perf_counter()
        try:
            value = fn()
            if (perf_counter() - started) * 1000 > timeout_ms:
                raise TimeoutError()
            return value
        except Exception as exc:
            self.trace.append(dict(event=event, failure=type(exc).__name__, critical=critical))
            if critical:
                return False
            return None

    def emit(self, event, request, reason, hint="", allowed=True):
        send = bool(hint and allowed and event not in self.sent)
        if send:
            self.sent.add(event)
        self.trace.append(
            dict(
                event=event,
                request=request,
                reason=reason,
                sent=send,
                suppressed=bool(hint and not send),
                chars=len(hint) if send else 0,
            )
        )
        return hint if send else ""
