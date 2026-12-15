# -*- coding: utf-8 -*-
"""
mini-agent —— 一个用于学习的最小 AI agent。

包结构（每个文件对应一个职责，详见 README）：
    config.py   配置/profile 加载
    model.py    模型 HTTP 客户端（OpenAI 兼容协议）
    tools.py    工具基类 + bash/read/write
    policy.py   安全策略（哪些操作要先问用户）
    session.py  JSONL 持久化 + 断点恢复
    loop.py     Agent 主循环（心脏）

__init__.py 的作用：让 Python 把 agent/ 目录识别为一个「包」（package），
import agent.model 才合法。文件可以为空，这里顺便放个版本号。
"""

__version__ = "0.3.1rc1"
