# -*- coding: utf-8 -*-
"""
tools.py —— 工具定义：agent 的「手和脚」

模型本身只会说话，工具让它能【做事】：执行命令、读文件、写文件。

设计决策（面试可讲）：
1. 工具永远返回字符串（观察值），错误也作为字符串返回，绝不抛异常中断循环。
   模型看到 "Error: no such file" 会自己改正路径重试——这是 agent 韧性的来源。
2. 工具对「传输方式」无知：需要问用户时调用 ctx.confirm()，
   但 confirm 具体怎么问（终端里打 y/n？网页上弹框？）由外部注入。
   这叫「依赖注入」，以后换 UI 时工具代码零改动。
3. 只给 3 个正交的基础工具。bash 能覆盖 90% 场景（模型自己会组合
   grep/curl/python -c），read/write 单列是因为让模型少犯引号转义错误。
"""

import subprocess  # 标准库：执行外部命令（bash）
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .delivery import ResultPolicy, ResultStore, ToolResult
from .metrics import delivery_sizes

# 单条工具输出的最大字符数。超过就「砍中间、留头尾」。
# 为什么必须有这个：模型上下文窗口有限，一条 100KB 的命令输出
# （比如 cat 一个大文件）会瞬间挤爆历史，让后面的对话全被截掉。
MAX_OUTPUT_CHARS = 8000


# ---- 工具执行环境（依赖注入的载体）--------------------------------------

@dataclass
class ToolContext:
    """
    工具运行时需要的「环境能力」打包成一个对象传进去。

    为什么不直接用全局变量？——全局变量会让工具函数和 CLI 死死绑在一起，
    没法单独测试、没法换 UI。打包成参数传入，工具就变成纯粹的
    「给我环境和参数，还你结果」的函数，可测试性极强。
    """
    cwd: Path                              # 当前工作目录（bash 在哪跑、相对路径基于哪）
    confirm: Callable[[str], bool]         # 问用户 y/n 的函数，由 CLI 注入
    timeout: int = 60                      # bash 命令超时秒数

    output_chars: int = MAX_OUTPUT_CHARS
    delivery: dict | None = field(default=None, init=False, repr=False)
    read_policy: ResultPolicy | None = field(default=None, repr=False)
    result_store: ResultStore | None = field(default=None, repr=False)
    recovery: dict | None = field(default=None, init=False, repr=False)

    # ---- 高级特性讲解：Callable[[str], bool] ------------------------------
    # 类型注解里的 Callable 描述「一个函数长什么样」：
    # Callable[[参数类型们], 返回类型]。
    # Callable[[str], bool] = 接收一个字符串、返回布尔值的函数。
    # 这里 confirm 字段存的不是调用结果，而是【函数本身】——
    # Python 里函数是「一等公民」，可以像变量一样赋值、传参。

    def __post_init__(self):
        if type(self.output_chars) is not int or self.output_chars < 1:
            raise ValueError("output_chars 需要正整数")

    def deliver(self, text: str, *, exit_code=None) -> str:
        """只记录本次调用的大小和原生执行信号。保持工具字符串返回协议。"""
        result = truncate(text, self.output_chars)
        retained = min(len(text), self.output_chars)
        self.delivery = dict(mode="inline", limit=self.output_chars, exit_code=exit_code,
                             status="ok" if exit_code in (None, 0) else "error",
                             **delivery_sizes(len(text), retained, len(result)))
        return result


# ---- 截断函数：所有工具输出共用 -----------------------------------------

def truncate(text: str, max_chars: int = MAX_OUTPUT_CHARS) -> str:
    """
    超长文本砍中间、留头尾，并插入提示。

    为什么留头尾而不是只留头：命令输出的关键信息经常在末尾
    （比如报错在 stderr 尾部、统计结果在最后一行）。
    """
    if len(text) <= max_chars:
        return text
    head = max_chars * 2 // 3   # 头部占 2/3
    tail = max_chars - head     # 尾部占 1/3
    notice = f"\n...[中间省略 {len(text) - max_chars} 字符]...\n"
    return text[:head] + notice + text[-tail:]
    # ---- 高级特性讲解：切片 text[:head] / text[-tail:] -------------------
    # text[a:b] 取从下标 a 到 b（不含 b）的子串；
    # 省略 a（text[:b]）= 从头取；负数下标 -n = 倒数第 n 个字符，
    # text[-tail:] = 取最后 tail 个字符。切片永远不会越界报错，放心用。


# ---- 输出解码：子进程字节 → 文本 ------------------------------------------

def decode_output(raw: bytes) -> str:
    """
    把子进程输出的字节解码成文本。

    为什么不用 text=True：它让 Python 按系统 locale 编码解码（中文 Windows 是
    GBK），一旦命令输出是另一种编码，reader 线程就在 fh.read() 抛
    UnicodeDecodeError；而 subprocess.run 主线程照常返回，stdout 变成 None，
    模型只看到 "[exit code: 0]" 却没有输出——最难查的静默失败。
    这里拿原始字节自己解：先 utf-8，再 gbk，都不行才替换脏字节。
    """
    if not raw:
        return ""
    for encoding in ("utf-8", "gbk"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


# ---- 工具基类 ------------------------------------------------------------

class Tool:
    """
    所有工具的基类。子类只需覆盖 4 个类属性和 run 方法。

    params 字段是 JSON Schema——一种「描述 JSON 数据长什么样」的国际标准，
    大模型 API 用它来理解工具参数。格式看着繁琐，照葫芦画瓢即可。
    """
    name: str = ""            # 工具名（模型调用时用的标识符）
    description: str = ""     # 给模型看的说明书——质量直接决定模型会不会用、用得对不对
    params: dict = {}         # 参数的 JSON Schema

    def run(self, args: dict, ctx: ToolContext) -> str:
        """执行工具，返回字符串结果。子类必须覆盖（否则用这个默认实现报错）。"""
        # ---- 高级特性讲解：NotImplementedError ----------------------------
        # 基类里故意抛错的方法 = 「子类你必须实现我」。
        # 忘了实现时程序会立刻带着清晰信息崩溃，而不是安静地跑出错误结果。
        raise NotImplementedError(f"工具 {self.name} 没有实现 run 方法")


# ---- 工具一：bash（执行 shell 命令）--------------------------------------

class BashTool(Tool):
    name = "bash"
    description = (
        "在用户的电脑上执行一条 bash/shell 命令并返回输出。"
        "适合：列目录、搜索文件、运行脚本、git 操作、网络请求(curl)等。"
        "命令在工作目录中执行，超时会被终止。"
    )
    # JSON Schema 讲解：type=object 表示参数是一个字典；
    # properties 描述每个键；required 列出必填键。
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
            # ---- 高级特性讲解：subprocess.run -----------------------------
            # Python 执行外部命令的标准方式。参数逐个说：
            #   shell=True        通过 shell 解释命令（才能用管道 | 和通配符 *）
            #                     ⚠ 这也是「危险命令能跑」的原因，所以才有 policy.py
            #   cwd=ctx.cwd       在哪个目录下执行
            #   capture_output=True  捕获 stdout/stderr 到变量，而不是打到屏幕
            #                     拿到的是 bytes，交给 decode_output 解码
            #   timeout=ctx.timeout 超时秒数，到点抛 TimeoutExpired 并杀掉进程
            result = subprocess.run(
                command,
                shell=True,
                cwd=str(ctx.cwd),
                capture_output=True,
                timeout=ctx.timeout,
            )
        except subprocess.TimeoutExpired:
            # 超时不是崩溃，是一条值得让模型知道的观察值：它会改用更快的命令
            return f"Error: 命令超时（{ctx.timeout} 秒），已被终止。命令：{command}"
        except KeyboardInterrupt:
            # 用户按 Ctrl+C 取消。注意：这里【不】吞掉它——
            # 重新 raise 让上层循环统一处理成「用户取消」观察值（见 loop.py）
            raise

        # 拼输出：stdout 为主，stderr 有内容就附上，最后加退出码。
        # 退出码 0 = 成功；非 0 = 失败。模型靠它判断命令成没成。
        parts = []
        stdout = decode_output(result.stdout)
        stderr = decode_output(result.stderr)
        if stdout:
            parts.append(stdout)
        if stderr:
            parts.append(f"[stderr]\n{stderr}")
        parts.append(f"[exit code: {result.returncode}]")
        return ctx.deliver("\n".join(parts), exit_code=result.returncode)


# ---- 工具二：read（读文本文件）-------------------------------------------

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
        # 路径解析：把相对路径接到工作目录上，得到绝对路径。
        # Path 是面向对象的路径类型（比字符串拼 "/" 安全，自动处理平台差异）。
        path = Path(args.get("path", ""))
        if not path.is_absolute():
            path = ctx.cwd / path   # Path 对象用 / 运算符拼路径，很优雅

        offset = max(1, args.get("offset", 1) or 1)   # or 1 防模型传 null
        limit = min(args.get("limit", 2000) or 2000, 5000)  # 上限 5000 行防爆炸

        try:
            # read_text 一次读整个文件。encoding="utf-8" 显式指定编码，
            # 不指定的话 Windows 默认 GBK、Linux 默认 UTF-8，行为不一致。
            content = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return f"Error: 文件不存在: {path}"
        except IsADirectoryError:
            return f"Error: {path} 是目录不是文件。列目录请用 bash 执行 ls。"
        except UnicodeDecodeError:
            return f"Error: {path} 不是 UTF-8 文本文件（可能是二进制/图片）"

        lines = content.splitlines()  # 按行切成列表（自动处理 \n 和 \r\n）
        if not lines:
            return f"（{path} 是空文件）"

        # 取 [offset-1 : offset-1+limit] 这一段（列表下标从 0 开始所以 -1）
        selected = lines[offset - 1 : offset - 1 + limit]
        # 带行号输出：模型引用代码位置时能对上号，也方便你人工核对
        numbered = "\n".join(
            f"{offset + i}\t{line}" for i, line in enumerate(selected)
        )
        # ---- 高级特性讲解：enumerate 与生成器表达式 -----------------------
        # enumerate(列表) 同时给出下标和元素：for i, line in ...
        # f"{...}" 是 f-string 格式化字符串，{} 里可以直接嵌表达式。
        # 整个 "...\n".join(x for x in ...) 是「生成器表达式」，
        # 和列表推导式几乎一样，只是不会先构造完整列表，省内存。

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
    params = {"type": "object", "required": ["path"], "additionalProperties": False,
              "properties": {"path": {"type": "string"}, "offset": {"type": "integer", "minimum": 0}}}

    def run(self, args, ctx):
        ref, offset = args.get("path"), args.get("offset", 0)
        if (not isinstance(ref, str) or type(offset) is not int or offset < 0
                or args.keys() - {"path", "offset"}):
            return "Error: fetch 需要引用和非负整数 offset"
        if ctx.result_store is None:
            return "Error: 当前任务没有暂存结果"
        text, info = ctx.result_store.fetch(ref, offset, ctx.output_chars)
        ctx.recovery = dict(info, tool=self.name, ref=ref, char_limit=ctx.output_chars,
                            **ctx.result_store.read_observation(ref, info))
        return text


# ---- 工具三：write（写文件）----------------------------------------------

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

        # 「覆盖已有文件」比「新建文件」危险得多（旧内容直接没了），
        # 所以 policy.py 规定：目标文件已存在 → 必须先问用户。
        existed = path.exists()

        try:
            # 创建父目录：parents=True 递归创建，exist_ok=True 已存在不报错。
            # 没有这行，写 a/b/c.txt 而 a/b/ 不存在时会 FileNotFoundError。
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        except OSError as e:
            # OSError 是所有文件系统错误的父类（权限不足、磁盘满、路径非法...）
            return f"Error: 写入失败: {e}"

        action = "覆盖" if existed else "创建"
        return f"已{action} {path}（{len(content)} 字符）"


# ---- 工具注册表 -----------------------------------------------------------

def default_tools() -> dict[str, Tool]:
    """
    返回默认工具集：{名字: 实例} 的字典。

    为什么返回字典而不是列表：循环里收到 tool_call 后要按名字 O(1) 查找，
    字典查找正是干这个的。以后加工具 = 在这里多注册一行。
    """
    tools: list[Tool] = [BashTool(), ReadTool(), WriteTool()]
    return {t.name: t for t in tools}
