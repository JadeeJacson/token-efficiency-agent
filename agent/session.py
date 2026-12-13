# -*- coding: utf-8 -*-
"""
session.py —— 会话持久化：把对话存成 JSONL 文件，支持断点续跑

什么是 JSONL：JSON Lines，一行一个独立的 JSON 对象，行与行之间用 \\n 分隔。
为什么不用一个大 JSON 文件：
  1. append-only（只追加）——每发生一件事就追加一行，程序崩溃也只丢最后一行，
     而大 JSON 要整个重写，写一半崩了整个文件就废了；
  2. 人可以直接 tail -f 看实时日志，调试友好。

设计决策（面试可讲）：存「模型看到的」而不是「原始发生的」。
bash 输出 100KB 时存截断后的 8KB——因为 JSONL 的使命是【可复现】：
重新加载 = 精确重建下一次的请求上下文。存全文会让「重放」和「实际」不一致。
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

        # messages 是「发给模型 API 的完整消息列表」的内存副本。
        # 它是 agent 的全部状态——循环每一轮都基于它构造请求。
        self.messages: list[dict] = []

        self.run_id = None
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
        with open(self.path, "a", encoding="utf-8") as f:
            # ensure_ascii=False 让中文按原样写入而不是 \\uXXXX 转义，
            # 文件人能直接读；indent 不写 = 压缩成一行（JSONL 要求一行一条）
            f.write(json.dumps(event, ensure_ascii=False) + "\n")

    def log_user(self, text: str):
        """记录用户输入。"""
        msg = {"role": "user", "content": text}
        self.messages.append(msg)
        self._append({"t": "user", "msg": msg})

    def log_assistant(self, text: str, tool_calls_raw: list = None):
        """
        记录模型的回复。
        tool_calls_raw 是 API 原样的 tool_calls 列表（arguments 仍是 JSON 字符串）。
        存原样而不是存解析后的 dict——为了重建时和当初发送的内容一字不差。
        """
        msg = {"role": "assistant", "content": text or ""}
        if tool_calls_raw:
            msg["tool_calls"] = tool_calls_raw
        self.messages.append(msg)
        self._append({"t": "assistant", "msg": msg})

    def log_tool(self, call_id: str, result: str):
        """
        记录工具执行结果（已截断的版本，即模型实际看到的）。
        role=tool + tool_call_id 是 OpenAI 协议规定的回传格式：
        模型靠 tool_call_id 把结果和自己发起的那次调用配对。
        """
        msg = {"role": "tool", "tool_call_id": call_id, "content": result}
        self.messages.append(msg)
        self._append({"t": "tool", "msg": msg})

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
        """
        从 JSONL 文件重建 messages 列表。

        关键的边界情况：上次程序崩在「模型已发出 tool_call、工具还没执行完」
        ——文件里就有 assistant(带tool_calls) 却没有配对的 tool 结果。
        直接把这个历史发给 API 会报 400（协议要求每个 tool_call 必须有回音）。
        解法：给每个孤儿 tool_call 补一条合成结果 "interrupted"。
        这 10 行代码处理了 90% 的崩溃恢复场景。
        """
        events = []
        with open(self.path, encoding="utf-8") as f:
            for line_no, line in enumerate(f, start=1):
                line = line.strip()  # 去掉行尾换行和空白
                if not line:
                    continue  # 跳过空行
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    # 最后一行可能是崩溃时写了一半的残缺 JSON——跳过并警告，
                    # 不能因为一行坏数据让整个恢复失败
                    print(f"  [警告] 会话文件第 {line_no} 行不是合法 JSON，已跳过")

        self.messages = []
        for ev in events:
            if ev.get("t") in ("user", "assistant", "tool"):
                self.messages.append(ev["msg"])
            # t == "meta" 的事件不进 messages（它不是对话内容）

        self._heal_orphan_tool_calls()

    def _heal_orphan_tool_calls(self):
        """给没有配对的 tool_call 补合成结果（见 _load 的注释）。"""
        # 第一步：收集所有已经有结果的 call_id
        answered = {
            m["tool_call_id"] for m in self.messages if m.get("role") == "tool"
        }
        # ---- 高级特性讲解：集合推导式 {x for ...} -------------------------
        # 和列表推导式同款语法，产出 set（集合）。集合查重/查存在是 O(1)，
        # 比列表的 in（O(n)）快，这里用它做「哪些 call_id 已被回答」的索引。

        # 第二步：找出 assistant 消息里没被回答的 tool_call，逐个补结果
        for m in self.messages:
            if m.get("role") == "assistant" and m.get("tool_calls"):
                for tc in m["tool_calls"]:
                    if tc["id"] not in answered:
                        self.messages.append({
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": "[interrupted: 上次会话在此中断，结果未知]",
                        })
                        # 合成的修复事件也写回文件，保证下次加载状态一致
                        self._append({"t": "tool", "msg": self.messages[-1]})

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
