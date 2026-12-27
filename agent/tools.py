"""基础工具及其输出交付协议。执行结果交给模型，计量信息单独写入运行日志。"""

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .delivery import ResultPolicy, ResultStore, ToolResult
from .metrics import delivery_sizes

# 单条工具输出的字符预算，独立于整次请求的上下文预算。
MAX_OUTPUT_CHARS = 8000


@dataclass
class ToolContext:
    """单次调用的工作目录、确认回调与计量状态。"""

    cwd: Path  # 当前工作目录（bash 在哪跑、相对路径基于哪）
    confirm: Callable[[str], bool]
    timeout: int = 60  # bash 命令超时秒数

    output_chars: int = MAX_OUTPUT_CHARS
    delivery: dict | None = field(default=None, init=False, repr=False)
    read_policy: ResultPolicy | None = field(default=None, repr=False)
    result_store: ResultStore | None = field(default=None, repr=False)
    recovery: dict | None = field(default=None, init=False, repr=False)

    def __post_init__(self):
        if type(self.output_chars) is not int or self.output_chars < 1:
            raise ValueError("output_chars 需要正整数")

    def deliver(self, text: str, *, exit_code=None) -> str:
        """只记录本次调用的大小和原生执行信号。保持工具字符串返回协议。"""
        result = truncate(text, self.output_chars)
        retained = min(len(text), self.output_chars)
        self.delivery = dict(
            mode="inline",
            limit=self.output_chars,
            exit_code=exit_code,
            status="ok" if exit_code in (None, 0) else "error",
            **delivery_sizes(len(text), retained, len(result)),
        )
        return result


def truncate(text: str, max_chars: int = MAX_OUTPUT_CHARS) -> str:
    """保留输出的首尾，省略标记的长度另计。"""
    if len(text) <= max_chars:
        return text
    head = max_chars * 2 // 3
    tail = max_chars - head
    notice = f"\n...[中间省略 {len(text) - max_chars} 字符]...\n"
    return text[:head] + notice + text[-tail:]


def decode_output(raw: bytes) -> str:
    """优先按 UTF-8、GBK 解码原始字节，避免系统编码与命令输出不一致时丢失输出。"""
    if not raw:
        return ""
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


class Tool:
    """工具实现需提供名称、参数约束和执行方法。"""

    name: str = ""
    description: str = ""
    params: dict = {}

    def run(self, args: dict, ctx: ToolContext) -> str:
        """执行一次调用并返回可交给模型的文本。"""
        raise NotImplementedError(f"工具 {self.name} 没有实现 run 方法")


class BashTool(Tool):
    name = "bash"
    description = (
        "在用户的电脑上执行一条 bash/shell 命令并返回输出。"
        "适合：列目录、搜索文件、运行脚本、git 操作、网络请求(curl)等。"
        "命令在工作目录中执行，超时会被终止。"
    )
    params = {
        "type": "object",
        "properties": {
            "command": {
                "type": "string",
                "description": "要执行的完整 shell 命令，例如 'ls -la' 或 'grep -rn TODO .'",
            },
        },
        "required": ["command"],
    }

    def run(self, args: dict, ctx: ToolContext) -> str:
        command = args.get("command", "").strip()
        if not command:
            return "Error: command 参数为空"

        try:
            result = subprocess.run(
                command,
                shell=True,
                cwd=str(ctx.cwd),
                capture_output=True,
                timeout=ctx.timeout,
            )
        except subprocess.TimeoutExpired:
            return f"Error: 命令超时（{ctx.timeout} 秒），已被终止。命令：{command}"
        except KeyboardInterrupt:
            # 将取消信号交给循环层，不能把执行结果未知的命令记成普通失败。
            raise

        # 保留尾部退出码，工具状态的解析依赖它。
        parts = []
        stdout = decode_output(result.stdout)
        stderr = decode_output(result.stderr)
        if stdout:
            parts.append(stdout)
        if stderr:
            parts.append(f"[stderr]\n{stderr}")
        parts.append(f"[exit code: {result.returncode}]")
        return ctx.deliver("\n".join(parts), exit_code=result.returncode)


class ReadTool(Tool):
    name = "read"
    description = (
        "读取一个 UTF-8 文本文件的内容，带行号返回。"
        "可用 offset/limit 只读文件的某一段（读大文件时避免输出爆炸）。"
    )
    params = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "文件路径，相对路径基于当前工作目录"},
            "offset": {"type": "integer", "description": "从第几行开始读（1-based），默认 1"},
            "limit": {"type": "integer", "description": "最多读多少行，默认 2000"},
        },
        "required": ["path"],
    }

    def run(self, args: dict, ctx: ToolContext) -> str:
        path = Path(args.get("path", ""))
        if not path.is_absolute():
            path = ctx.cwd / path

        offset = max(1, args.get("offset", 1) or 1)  # or 1 防模型传 null
        limit = min(args.get("limit", 2000) or 2000, 5000)  # 上限 5000 行防爆炸

        try:
            content = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return f"Error: 文件不存在: {path}"
        except IsADirectoryError:
            return f"Error: {path} 是目录不是文件。列目录请用 bash 执行 ls。"
        except UnicodeDecodeError:
            return f"Error: {path} 不是 UTF-8 文本文件（可能是二进制/图片）"

        lines = content.splitlines()
        if not lines:
            return f"（{path} 是空文件）"

        # 对外行号从 1 起算，工具内部使用半开区间。
        selected = lines[offset - 1 : offset - 1 + limit]
        numbered = "\n".join(f"{offset + index}\t{line}" for index, line in enumerate(selected))

        total = len(lines)
        end = offset - 1 + len(selected)
        footer = f"\n[显示第 {offset}-{end} 行 / 共 {total} 行]"
        raw = numbered + footer
        if ctx.read_policy is None:
            visible = ctx.deliver(raw)
            # 极小的默认预算可能只留下行号或页脚。
            head = len(raw) if len(raw) <= ctx.output_chars else ctx.output_chars * 2 // 3
            ctx.delivery["read_data"] = bool(selected and head > len(str(offset)) + 1)
        else:
            # 在默认截断之前交付。引用只指向本次 read 的页，不扩大读取范围。
            if ctx.result_store is None:
                return "Error: 当前任务没有暂存环境"
            delivered = ctx.read_policy.deliver(ToolResult(raw, args["path"]), ctx.result_store)
            ctx.delivery = delivered.metrics
            visible = delivered.text
            if ctx.delivery["ref"]:
                ctx.result_store.note_read(ctx.delivery["ref"], len(numbered))
            ctx.delivery["read_data"] = bool(selected and ctx.delivery["retained_chars"])
        return visible


class FetchTool(Tool):
    """只读当前 run 的内存快照，绝不打开 path 对应的磁盘文件。"""

    name = "fetch"
    description = "从本次任务的 read 预览引用分页取回原结果。path 填引用，offset 为从 0 起的字符位置。"
    params = {
        "type": "object",
        "required": ["path"],
        "additionalProperties": False,
        "properties": {"path": {"type": "string"}, "offset": {"type": "integer", "minimum": 0}},
    }

    def run(self, args, ctx):
        ref, offset = args.get("path"), args.get("offset", 0)
        if (
            not isinstance(ref, str)
            or type(offset) is not int
            or offset < 0
            or args.keys() - {"path", "offset"}
        ):
            return "Error: fetch 需要引用和非负整数 offset"
        if ctx.result_store is None:
            return "Error: 当前任务没有暂存结果"
        text, info = ctx.result_store.fetch(ref, offset, ctx.output_chars)
        ctx.recovery = dict(
            info,
            tool=self.name,
            ref=ref,
            char_limit=ctx.output_chars,
            **ctx.result_store.read_observation(ref, info),
        )
        return text


class WriteTool(Tool):
    name = "write"
    description = (
        "把内容写入文件（整文件覆盖式写入，文件不存在则创建）。"
        "修改已有文件前应先 read 看清内容。适合写代码文件、配置文件、笔记。"
    )
    params = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "要写入的文件路径"},
            "content": {"type": "string", "description": "完整的文件内容"},
        },
        "required": ["path", "content"],
    }

    def run(self, args: dict, ctx: ToolContext) -> str:
        path = Path(args.get("path", ""))
        if not path.is_absolute():
            path = ctx.cwd / path
        content = args.get("content", "")
        if not str(path).strip():
            return "Error: path 参数为空"

        # 覆盖确认已经在策略层完成，新建与覆盖分别记录。
        existed = path.exists()

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        except OSError as error:
            return f"Error: 写入失败: {error}"

        action = "覆盖" if existed else "创建"
        return f"已{action} {path}（{len(content)} 字符）"


def default_tools() -> dict[str, Tool]:
    """创建基础工具实例。可选工具由各预设按需注册。"""
    tools: list[Tool] = [BashTool(), ReadTool(), WriteTool()]
    return {tool.name: tool for tool in tools}
