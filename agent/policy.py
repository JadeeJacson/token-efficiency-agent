"""基础交互审批规则。只判断是否需要确认，不提供文件系统或进程隔离。"""

import re
from pathlib import Path


class Policy:
    """工具调用策略检查器。"""

    # 保留既有的宽松匹配。短命令和 Windows 别名用词边界减少误报。
    ASK_PATTERNS = [
        "rm ",
        "rm\t",  # 删除文件
        "rmdir",  # 删除目录
        "sudo",  # 提权
        "su ",  # 切换用户
        "mkfs",  # 格式化磁盘
        "dd ",  # 裸写磁盘（能把系统盘写坏）
        "chmod",
        "chown",  # 改权限/属主
        "mv ",  # 移动=原路径消失，和删除同级危险
        "git push",  # 把代码推到远端（发出去就收不回）
        "git reset --hard",  # 丢弃本地修改
        "shutdown",
        "reboot",  # 关机重启
        "kill ",
        "killall",
        "pkill",  # 杀进程
        "curl",
        "wget",  # 网络下载（内容不可控）
        "pip install",
        "npm install",
        "apt install",
        "apt-get install",  # 装软件会执行安装脚本
        "| sh",
        "|sh",
        "| bash",
        "|bash",
        "> /",
        ">> /",
        "truncate",
    ]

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
        # 信任模式只放行未命中风险规则的命令。
        self.trust_mode = trust_mode

    def check(self, tool_name: str, args: dict, cwd: Path) -> str:
        """返回 allow、ask 或 deny。相对写入路径按运行目录判断是否覆盖已有文件。"""
        # 基础预设允许读取，工作区范围由具体工具和上层策略限制。
        if tool_name in ("read", "grep", "fetch"):
            return "allow"
        if tool_name == "edit":
            return "ask"

        if tool_name == "bash":
            command = str(args.get("command", ""))
            if self.is_destructive_pattern(command):
                return "ask"
            return "allow" if self.trust_mode else "ask"

        if tool_name == "write":
            path = Path(str(args.get("path", "")))
            if not path.is_absolute():
                path = cwd / path
            if path.exists():
                return "ask"
            return "allow"

        # 新增工具没有显式规则时仍需确认。
        return "ask"

    @classmethod
    def is_destructive_pattern(cls, command: str) -> bool:
        """确认决策和界面警示共用同一个判定。静态检查无法隔离进程。"""
        command = str(command)
        lowered = command.casefold()
        return (
            any(pattern in lowered for pattern in cls.ASK_PATTERNS)
            or cls._WINDOWS_RISK.search(command) is not None
        )
