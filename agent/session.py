"""用追加式 JSONL 记录会话。恢复时从事件中重建可发给模型的消息序列。"""

import json
from uuid import uuid4
from datetime import datetime
from pathlib import Path


class Session:
    """一次会话 = 一个 JSONL 文件 + 内存中的消息列表。"""

    def __init__(self, sessions_dir: Path, resume_path: Path = None):
        """新建会话或从已有日志恢复。"""
        self.dir = sessions_dir
        self.dir.mkdir(parents=True, exist_ok=True)

        if resume_path:
            self.path = Path(resume_path)
            if not self.path.exists():
                raise SystemExit(f"找不到要恢复的会话文件: {self.path}")
        else:
            stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
            self.path = self.dir / f"{stamp}_{uuid4().hex[:10]}.jsonl"

        self.messages: list[dict] = []

        self.run_id = None
        self._needs_newline = False
        self.write_failed = False
        if resume_path:
            self._load()

    def _append(self, event: dict) -> None:
        """把一个事件字典写成 JSONL 的一行。所有 log_* 方法都走这里。"""
        if self.run_id:
            event = {**event, "run_id": self.run_id}
        if self.write_failed:
            raise RuntimeError("会话写入失败，请重新加载并核实最后一次操作")
        # 用换行隔开损坏的末行，恢复时仍可读取后续完整事件。
        prefix = "\n" if self._needs_newline else ""
        data = (prefix + json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
        # 除非追加和关闭文件都成功，否则本会话保持不可写，避免漏记副作用后继续操作。
        self.write_failed = True
        with self.path.open("ab") as stream:
            stream.write(data)
        self._needs_newline = False
        self.write_failed = False

    def _log_message(self, msg):
        self._append({"t": msg["role"], "msg": msg})
        self.messages.append(msg)

    def log_user(self, text: str):
        """记录用户输入。"""
        msg = {"role": "user", "content": text}
        self._log_message(msg)

    def log_assistant(self, text: str, tool_calls_raw: list = None):
        """记录整轮回复及其工具调用，恢复时按所属批次配对。"""
        msg = {"role": "assistant", "content": text or ""}
        if tool_calls_raw:
            msg["tool_calls"] = tool_calls_raw
        self._log_message(msg)

    def log_tool(self, call_id: str, result: str):
        """按调用 ID 追加工具结果，保留拒绝和中断信息。"""
        msg = {"role": "tool", "tool_call_id": call_id, "content": result}
        self._log_message(msg)

    def log_meta(self, **info):
        """仅写观测事件，避免用量、耗时等元数据进入模型上下文。"""
        self._append({"t": "meta", **info})

    def _load(self):
        """逐行解码，避免残缺 UTF-8 让先前完整记录也无法恢复。"""
        with self.path.open("rb") as stream:
            for line_no, line in enumerate(stream, 1):
                self._needs_newline = not line.endswith(b"\n")
                if not line.strip():
                    continue
                try:
                    event = json.loads(line.decode("utf-8"))
                    if not isinstance(event, dict):
                        raise ValueError
                    role = event.get("t")
                    if role == "meta":
                        continue
                    msg = event.get("msg")
                    if (
                        role not in ("user", "assistant", "tool")
                        or not isinstance(msg, dict)
                        or msg.get("role") != role
                        or not isinstance(msg.get("content"), str)
                    ):
                        raise ValueError
                    if role == "tool" and not isinstance(msg.get("tool_call_id"), str):
                        raise ValueError
                    if "tool_calls" in msg:
                        calls = msg["tool_calls"]
                        if role != "assistant" or not isinstance(calls, list):
                            raise ValueError
                        for tc in calls:
                            fn = tc["function"]
                            if (
                                tc.get("type") != "function"
                                or not isinstance(fn, dict)
                                or not isinstance(fn.get("name"), str)
                                or not fn["name"]
                                or not isinstance(fn.get("arguments"), str)
                            ):
                                raise ValueError
                        ids = [tc["id"] for tc in calls]
                        if not all(isinstance(call_id, str) and call_id for call_id in ids) or len(
                            set(ids)
                        ) != len(ids):
                            raise ValueError
                    self.messages.append(msg)
                except (ValueError, TypeError, KeyError):
                    print(f"  [警告] 会话第 {line_no} 行损坏，保留原文并跳过")
        self.repair_pairs()

    def repair_pairs(self):
        """调用 ID 仅在所属 assistant 批次内有效。合成结果仅用于下一次请求。"""
        view, pending = [], {}

        def finish_batch():
            for call_id in pending:
                view.append(
                    {
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": "[interrupted: 上次会话在此中断，结果未知，请先核实，勿自动重试]",
                    }
                )
            pending.clear()

        for msg in self.messages:
            if msg["role"] == "tool":
                key = msg["tool_call_id"]
                if key not in pending:
                    print("  [警告] 忽略重复或无法配对的工具结果")
                    continue
                del pending[key]
            else:
                finish_batch()
                pending.update((tc["id"], None) for tc in msg.get("tool_calls", []))
            view.append(msg)
        finish_batch()
        self.messages = view

    @staticmethod
    def latest(sessions_dir: Path):
        """找到 sessions 目录下最新修改的 .jsonl 文件（--resume 不带参数时用）。"""
        files = sorted(
            sessions_dir.glob("*.jsonl"),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        return files[0] if files else None
