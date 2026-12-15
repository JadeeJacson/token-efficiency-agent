# -*- coding: utf-8 -*-
"""
session.py —— 会话持久化：把对话存成 JSONL 文件，支持断点续跑

什么是 JSONL：JSON Lines，一行一个独立的 JSON 对象，行与行之间用 \\n 分隔。
为什么不用一个大 JSON 文件：
  1. append-only（只追加）——每发生一件事就追加一行，程序崩溃也只丢最后一行，
     而大 JSON 要整个重写，写一半崩了整个文件就废了；
  2. 人可以直接 tail -f 看实时日志，调试友好。

日志保留工具交付给会话的文本。构造下一次请求时仍可能裁剪或加入提示。
恢复仅生成内存视图，不重放工具，不将合成结果写回原始日志。
"""

import json
from uuid import uuid4
from datetime import datetime
from pathlib import Path


class Session:
    """一次会话 = 一个 JSONL 文件 + 内存中的消息列表。"""

    def __init__(self, sessions_dir: Path, resume_path: Path = None):
        """
        两种用法：
            Session(sessions_dir)                  → 开新会话，自动按时间命名文件
            Session(sessions_dir, resume_path)     → 从已有文件恢复
        """
        self.dir = sessions_dir
        self.dir.mkdir(parents=True, exist_ok=True)  # 目录不存在就创建

        if resume_path:
            self.path = Path(resume_path)
            if not self.path.exists():
                raise SystemExit(f"找不到要恢复的会话文件: {self.path}")
        else:
            # 文件名 = 时间戳，比如 sessions/2026-12-05_0301.jsonl
            # strftime 格式符：%Y年 %m月 %d日 %H时 %M分（24小时制）
            stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
            self.path = self.dir / f"{stamp}_{uuid4().hex[:10]}.jsonl"

        # messages 保存会话历史，模型请求另行组装。
        self.messages: list[dict] = []

        self.run_id = None
        self._needs_newline = False
        self.write_failed = False
        if resume_path:
            self._load()

    # ---- 写：追加事件 -----------------------------------------------------

    def _append(self, event: dict) -> None:
        """把一个事件字典写成 JSONL 的一行。所有 log_* 方法都走这里。"""
        # ---- 高级特性讲解：文件打开模式 "a" -------------------------------
        # "w" = 覆盖写（清空原内容），"a" = 追加写（在文件末尾加）。
        # JSONL 日志必须用 "a"——每次只写新增的一行，历史永不重写。
        if self.run_id:
            event = {**event, "run_id": self.run_id}
        if self.write_failed:
            raise RuntimeError("会话写入失败，请重新加载并核实最后一次操作")
        # 若最后一行没有换行（包括半个 UTF-8 字符），隔开后再追加。
        prefix = "\n" if self._needs_newline else ""
        data = (prefix + json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8")
        self.write_failed = True
        with self.path.open("ab") as f:
            f.write(data)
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
        """
        记录模型的回复。
        tool_calls_raw 是 API 原样的 tool_calls 列表（arguments 仍是 JSON 字符串）。
        存原样而不是存解析后的 dict——为了重建时和当初发送的内容一字不差。
        """
        msg = {"role": "assistant", "content": text or ""}
        if tool_calls_raw:
            msg["tool_calls"] = tool_calls_raw
        self._log_message(msg)

    def log_tool(self, call_id: str, result: str):
        """
        记录工具执行结果（交付版，可能在下一次组装时被裁剪）。
        role=tool + tool_call_id 是 OpenAI 协议规定的回传格式：
        模型靠 tool_call_id 把结果和自己发起的那次调用配对。
        """
        msg = {"role": "tool", "tool_call_id": call_id, "content": result}
        self._log_message(msg)

    def log_meta(self, **info):
        """
        记录元信息（用了哪个模型、第几轮等）。不参与消息重建，纯审计用。
        **info 是「关键字参数打包」：log_meta(model="x", turn=3)
        会收到 info = {"model": "x", "turn": 3}。
        """
        self._append({"t": "meta", **info})
        # ---- 高级特性讲解：字典解包 {**info} ------------------------------
        # {"t": "meta", **info} = 新建字典，先放 t 键，再把 info 的所有键值合并进来。

    # ---- 读：断点恢复 -----------------------------------------------------

    def _load(self):
        """逐行解码，避免残缺 UTF-8 让先前完整记录也无法恢复。"""
        with self.path.open("rb") as f:
            for line_no, line in enumerate(f, 1):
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
                    if (role not in ("user", "assistant", "tool") or not isinstance(msg, dict)
                            or msg.get("role") != role or not isinstance(msg.get("content"), str)):
                        raise ValueError
                    if role == "tool" and not isinstance(msg.get("tool_call_id"), str):
                        raise ValueError
                    if "tool_calls" in msg:
                        calls = msg["tool_calls"]
                        if role != "assistant" or not isinstance(calls, list):
                            raise ValueError
                        for tc in calls:
                            fn = tc["function"]
                            if (tc.get("type") != "function" or not isinstance(fn, dict)
                                    or not isinstance(fn.get("name"), str) or not fn["name"]
                                    or not isinstance(fn.get("arguments"), str)):
                                raise ValueError
                        ids = [tc["id"] for tc in calls]
                        if not all(isinstance(i, str) and i for i in ids) or len(set(ids)) != len(ids):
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
                view.append({"role": "tool", "tool_call_id": call_id,
                             "content": "[interrupted: 上次会话在此中断，结果未知，请先核实，勿自动重试]"})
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

    # ---- 杂项 -------------------------------------------------------------

    @staticmethod
    def latest(sessions_dir: Path):
        """找到 sessions 目录下最新修改的 .jsonl 文件（--resume 不带参数时用）。"""
        files = sorted(
            sessions_dir.glob("*.jsonl"),
            key=lambda p: p.stat().st_mtime,  # 按「最后修改时间」排序
            reverse=True,                      # 最新的排最前
        )
        return files[0] if files else None
        # ---- 高级特性讲解：lambda 与 sorted(key=...) ----------------------
        # lambda p: p.stat().st_mtime 是一个匿名小函数（参数 p，返回修改时间）。
        # sorted(key=f) 的意思是「用 f(元素) 的结果来排序」而不是用元素本身。
        # glob("*.jsonl") 是 Path 的模式匹配，返回所有 jsonl 文件。
