# -*- coding: utf-8 -*-
"""
policy.py —— 安全策略：哪些工具调用放行、哪些要先问用户

设计决策（面试可讲）：
1. 确认是「循环层」的统一闸门，不是每个工具自己实现的。
   所有工具调用在执行前都过一遍 Policy.check()，
   安全逻辑集中在一处，加工具时不会漏。
2. 三档静态规则：read 永远放行；命中危险模式的 bash / 覆盖已有文件的
   write 必须询问；其余 bash 默认询问，但 /trust 命令可临时免询问。
3. 诚实的边界（README 也写了）：静态模式匹配「防模型手滑」够用，
   「防恶意」不够——python -c、base64 编码命令都能绕过黑名单。
   真正的隔离要靠沙箱（docker / 只读挂载），那是 roadmap 项。
"""

import re  # 标准库：正则表达式（模式匹配）
from pathlib import Path


class Policy:
    """工具调用策略检查器。"""

    # bash 命令命中以下任一模式 → 必须询问用户。
    # 保留原有宽松匹配。短命令及 Windows 新规则单独使用词边界。
    # 注意故意写得宽松（比如 "rm " 带空格能匹配 rm -rf / rm -fr / rm file），
    # 宁可多问一次，不可漏问一次。
    ASK_PATTERNS = [
        "rm ", "rm\t",           # 删除文件
        "rmdir",                 # 删除目录
        "sudo",                  # 提权
        "su ",                   # 切换用户
        "mkfs",                  # 格式化磁盘
        "dd ",                   # 裸写磁盘（能把系统盘写坏）
        "chmod", "chown",        # 改权限/属主
        "mv ",                   # 移动=原路径消失，和删除同级危险
        "git push",              # 把代码推到远端（发出去就收不回）
        "git reset --hard",      # 丢弃本地修改
        "shutdown", "reboot",    # 关机重启
        "kill ", "killall", "pkill",  # 杀进程
        "curl", "wget",          # 网络下载（内容不可控）
        "pip install", "npm install", "apt install", "apt-get install",  # 装软件会执行安装脚本
        "| sh", "|sh", "| bash", "|bash",   # 下载后直接管道给 shell 执行（最危险的组合）
        "> /", ">> /",           # 重定向覆盖系统目录下的文件
        "truncate",              # 清空文件
    ]

    # CMD、PowerShell 的常见文件变更与系统命令。对整个命令串做保守检查，
    # 覆盖管道、复合命令和显式调用子 shell。短别名不要匹配 model、third 等单词。
    _WINDOWS_RISK = re.compile(
        r"(?<![\w.-])(?:"
        r"del|erase|rd|rmdir|remove-item|ri|rm|clear-content|clc|clear-item|cli|"
        r"move|move-item|mi|ren|rename-item|rni|set-content|sc|out-file|"
        r"(?:format|diskpart|taskkill|shutdown)(?:\.exe)?|"
        r"reg(?:\.exe)?\s+delete|git(?:\.exe)?\s+clean"
        r""")(?=$|[\s/"'&|;()<>])""",
        re.IGNORECASE,
    )

    def __init__(self, trust_mode: bool = False):
        # trust_mode = True 时普通 bash 命令免询问（学习调试时省事）。
        # 注意：即使 trust 模式，命中 ASK_PATTERNS 的危险命令【仍然要问】——
        # trust 免的是「未知命令的默认询问」，不免「已知危险命令的强制询问」。
        self.trust_mode = trust_mode

    def check(self, tool_name: str, args: dict, cwd: Path) -> str:
        """
        返回三种结果之一：
            "allow" —— 直接执行
            "ask"   —— 先问用户（调用方负责问，见 loop.py）
            "deny"  —— 直接拒绝（v1 暂无 deny 场景，留作扩展位）

        参数 cwd 用于把 write 的相对路径解析成绝对路径再判断文件是否存在。
        """
        # ---- 规则 1：read 工具永远放行 -----------------------------------
        # 只读操作没有破坏性；读敏感文件的风险属于「模型行为」问题，
        # 由系统提示词约束，不由策略层拦截。
        if tool_name in ("read", "grep", "fetch"):
            return "allow"
        if tool_name == "edit":
            return "ask"

        # ---- 规则 2：bash 按命令内容分级 ---------------------------------
        if tool_name == "bash":
            command = str(args.get("command", ""))
            if self.is_destructive_pattern(command):
                return "ask"
            # 未命中危险模式：默认询问；开了 trust 就放行
            return "allow" if self.trust_mode else "ask"

        # ---- 规则 3：write 按「是否覆盖已有文件」分级 ---------------------
        if tool_name == "write":
            path = Path(str(args.get("path", "")))
            if not path.is_absolute():
                path = cwd / path
            if path.exists():
                return "ask"      # 覆盖已有文件：旧内容会消失，必须确认
            return "allow"        # 新建文件：不破坏任何东西，放行

        # ---- 兜底：未知工具一律询问 --------------------------------------
        # 「默认拒绝」原则：注册表加了新工具但忘了配策略时，
        # 宁可烦人多问一句，不可静默放行。
        return "ask"

    # ---- 给询问提示用的辅助函数 ------------------------------------------

    @classmethod
    def is_destructive_pattern(cls, command: str) -> bool:
        """确认决策和界面警示共用同一个判定。静态检查无法隔离进程。"""
        command = str(command)
        lowered = command.casefold()
        return (any(p in lowered for p in cls.ASK_PATTERNS)
                or cls._WINDOWS_RISK.search(command) is not None)
