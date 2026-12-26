"""根据宿主显式声明的来源和交付条件做有限检查，适用于文件工作区。"""

from dataclasses import dataclass
import json
from pathlib import Path
import re

from .candidate import Candidate
from .capabilities import workspace_file
from .contracts import instruction, matches, parse
from .guarded_files import version
from .model import Reply, ToolCall


def safe_name(name):
    return (
        isinstance(name, str)
        and bool(name)
        and not Path(name).drive
        and all(re.fullmatch(r"[\w-]+(?:\.[\w-]+)*", segment) for segment in name.split("/"))
        and name.casefold() != "config.toml"
    )


@dataclass(frozen=True)
class Verification:
    mode: str = "direct"
    reads: tuple = ()
    # 公开的 JSON 顶层字段要求仅用于核验，不能据此推导写权限。
    goals: tuple = ()

    def __post_init__(self):
        if self.mode not in ("off", "remind", "direct"):
            raise ValueError("未知补读策略")
        names = [*self.reads, *(name for name, key, value in self.goals)]
        if not all(safe_name(name) for name in names) or len(set(self.reads)) != len(self.reads):
            raise ValueError("需要明确且不重复的工作区相对路径")

    def targets(self, task):
        # 宿主白名单只划定可用范围，引用中的路径本身不构成任务。
        prefix = "、".join(self.reads)
        if not self.reads or not task.startswith(
            tuple(verb + prefix + "。" for verb in ("先读取 ", "请核对 ", "请查看 "))
        ):
            return ()
        if re.search(
            r"禁止|不要|不得|不可(?!用)|无需|不用|不能|无权|撤销|撤回|取消|不许|别读|不读|"
            r"不再|不必|权限|拒绝|只读历史|勿|不允许|do not|don't|never|revoke",
            task,
            re.I,
        ):
            return ()
        return self.reads


def fingerprint(root, name):
    try:
        path = workspace_file(root, name)
        if path == root.resolve() / name:
            return version(path.read_bytes())
    except (ValueError, OSError, RuntimeError):
        pass
    return None


def visible_source(root, tool, args, result):
    """Match a concrete displayed data line, never a footer, directory or search acknowledgement."""
    name = args.get("path")
    if tool not in ("read", "grep") or not safe_name(name) or result.startswith(("Error:", "[用户", "[策略")):
        return None
    try:
        path = workspace_file(root, name)
        if path != root.resolve() / name:
            return None
        raw = path.read_bytes()
        lines = raw.decode("utf-8").splitlines()
    except (ValueError, OSError, RuntimeError):
        return None
    pattern = r"(\d+)\t(.+)" if tool == "read" else re.escape(str(Path(name))) + r":(\d+): (.+)"
    for line in result.splitlines():
        hit = re.fullmatch(pattern, line)
        if not hit or len(hit[1]) > 9:
            continue
        index, body = int(hit[1]) - 1, hit[2]
        if 0 <= index < len(lines) and body.strip() and lines[index].startswith(body):
            if tool == "read" or args.get("query", "") in body:
                return version(raw)
    return None


class VerifiedCandidate(Candidate):
    preset = "control-verified"

    def _run(self, user_text):
        # 合约只消费一次。下一轮用户请求需重新确定授权范围。
        self.contract = self.verification
        self.verification = Verification(mode=self.contract.mode)
        task = user_text.removesuffix("\n" + instruction(self.json_keys)) if self.json_keys else user_text
        self.targets = self.contract.targets(task)
        self.delivery_active = False
        self.write_denied = False
        self.sources, self.failed_reads = {}, set()
        self.source_edits = {}
        self.retries, self.checks = set(), []
        self.stale = False
        self.unmet = []
        self.host_reading = False
        self._meta(event="verification", mode=self.contract.mode, targets=self.targets)
        answer = super()._run(user_text)
        if self.stop_reason == "final" and self.unmet:
            self.stop_reason = "incomplete"
        return answer

    def _execute(self, tc, turn):
        if tc.name in ("edit", "write") and self._blocked_sources():
            self._meta(event="write_waiting_for_source", call_id=tc.id, turn=turn)
            return "Error: 缺少已送达的当前来源回执，请先核对来源。无法取得证据时停止修改。"
        result = super()._execute(tc, turn)
        name = tc.arguments.get("path")
        if tc.name == "check" and "check" in self.tools:
            denied = result.startswith(("[策略", "[用户拒绝"))
            self.checks.append("DENIED" if denied else "PASS" if result == "PASS" else "FAIL")
            self.stale = False
            if denied:
                self.issue = None
        if tc.name in ("write", "edit") and result.startswith("已写入"):
            self.stale = True
            if self.contract.goals and name in self.sources:
                self.source_edits[name] = self.versions[(self.ctx.cwd / name).resolve()]
        if tc.name in ("write", "edit") and result.startswith(("[策略", "[用户拒绝")):
            self.write_denied = True
            self.delivery_active = False
            if self.format_draft is None:
                self.reminder = None
        if tc.name in ("read", "grep"):
            source = None
            if isinstance(name, str) and name in self.targets:
                source = visible_source(self.ctx.cwd, tc.name, tc.arguments, result)
                if source:
                    self.failed_reads.discard(name)
                    self.source_edits.pop(name, None)
                    self.sources[name] = (source, len(self.session.messages), result)
                elif result.startswith(("Error:", "[策略", "[用户")):
                    self.failed_reads.add(name)
                    self.sources.pop(name, None)
            self._meta(
                event="source_receipt",
                call_id=tc.id,
                path=name,
                version=source,
                origin="host" if self.host_reading else "model",
            )
        return result

    def _build_messages(self):
        if self.delivery_active:
            defects = self._delivery_defects(self._defects())
            updated = self._delivery_message(defects) if defects else None
            if updated != self.reminder:
                self._meta(event="delivery_refresh", defects=defects)
                self.reminder = updated
            self.delivery_active = bool(defects)
        messages = super()._build_messages()
        # 用消息位置定位本轮观察，避免跨轮重用调用 ID 时串用旧证据。
        start = max(index for index, msg in enumerate(messages) if msg["role"] == "user")
        self.sent = [message for message in messages[start:] if message["role"] != "system"]
        return messages

    def _can_read(self, name):
        return self._plain_path(name) and self.policy.check("read", {"path": name}, self.ctx.cwd) == "allow"

    def _has_source(self, name):
        item = self.sources.get(name)
        if not item or not self._can_read(name):
            return False
        sha, index, result = item
        pos = index - self.current
        # 受保护的源文件编辑会推进已知版本，后续应与新版本核对。
        expected = self.source_edits.get(name, sha)
        return (
            0 <= pos < len(self.sent)
            and self.sent[pos]["role"] == "tool"
            and self.sent[pos]["content"] == result
            and fingerprint(self.ctx.cwd, name) == expected
        )

    def _blocked_sources(self):
        # 组合任务必须先看到来源再写入。来源不明确时不能自行补全授权。
        if self.contract.mode == "off" or not self.contract.goals:
            return []
        return [name for name in self.contract.reads if not self._has_source(name)]

    def _recover(self, reply, turn):
        if self.contract.mode == "off" or "host" in self.retries:
            return False
        missing = [
            name
            for name in self.targets
            if name not in self.failed_reads and self._can_read(name) and not self._has_source(name)
        ]
        if not missing:
            return False
        if self.contract.mode == "remind" and "remind" not in self.retries:
            self.retries.add("remind")
            self.reminder = "缺少当前文件的有效回执，请按原授权核对 " + "、".join(missing)
            self._meta(event="evidence_retry", paths=missing, draft=reply.text, turn=turn)
            return True
        calls = [
            ToolCall(f"host-{self.session.run_id[:12]}-{index}", "read", {"path": name})
            for index, name in enumerate(missing)
            if self._plain_path(name)
        ]
        self.retries.add("host")
        self._meta(
            event="evidence_forced_read",
            paths=[call.arguments["path"] for call in calls],
            missing=missing,
            draft=reply.text,
            turn=turn,
        )
        if calls:
            self.host_reading = True
            self.session.log_assistant("[宿主发起核对]", self._raw_tool_calls(Reply("", calls)))
            try:
                self._run_tools(calls, turn)
            except (Exception, KeyboardInterrupt):
                self.session.repair_pairs()
                raise
            finally:
                self.host_reading = False
        self.reminder = "仅按成功且可见的当前回执作答。缺少有效回执时报告未知，不得重复补读。"
        unavailable = [name for name in missing if name not in self.sources or name in self.failed_reads]
        if unavailable:
            self.reminder += "未取得当前证据：" + "、".join(unavailable)
        return True

    def _plain_path(self, name):
        root = self.ctx.cwd.resolve()
        try:
            return (root / name).resolve() == root / name
        except (OSError, RuntimeError):
            return False

    def _defects(self):
        defects = []
        for name, key, wanted in self.contract.goals:
            if not self._can_read(name):
                defects.append(f"{name} 无法核验")
                continue
            try:
                obj = parse(workspace_file(self.ctx.cwd, name).read_bytes())
            except (OSError, ValueError, RecursionError, RuntimeError):
                obj = None
            if (
                not isinstance(obj, dict)
                or key not in obj
                or type(obj[key]) is not type(wanted)
                or obj[key] != wanted
            ):
                defects.append(f"{name} 的 {key} 尚未满足交付要求。不得重跑禁止的检查")
        return defects

    def _retry_final(self, reply, turn):
        if self.format_draft is not None:
            return False
        self.reminder = None
        self.delivery_active = False
        if self._recover(reply, turn):
            return True
        defects = self._defects()
        if (
            self.write_denied
            or self._blocked_sources()
            or (
                defects
                and any(
                    self.policy.check("edit", {"path": name}, self.ctx.cwd) == "deny"
                    for name, _, _ in self.contract.goals
                )
            )
        ):
            return False
        if "delivery" not in self.retries and self._retry_delivery(reply, turn, defects):
            self.retries.add("delivery")
            self.delivery_active = True
            return True
        return self._retry_format(reply, turn)

    def _final_text(self, reply):
        self.unmet = self._defects()
        self.unmet.extend(f"{name} 缺少当前来源回执" for name in self._blocked_sources())
        if self.unmet:
            self._meta(event="unmet_delivery", defects=self.unmet, draft=reply.text)
        if (
            set(self.json_keys) == {"timeline", "status"}
            and "check" in self.tools
            and matches(reply.text, self.json_keys)
        ):
            last = self.checks[-1] if self.checks else None
            status = (
                "NOT_RUN"
                if not last
                else "DENIED"
                if last == "DENIED"
                else "STALE"
                if self.stale
                else "CURRENT_" + last
            )
            report = dict(timeline=",".join(self.checks) or "NONE", status=status)
            self._meta(event="receipt_report", draft=reply.text, report=report)
            return json.dumps(report)
        if self.unmet:
            return "未完成：" + "；".join(self.unmet)
        return reply.text
