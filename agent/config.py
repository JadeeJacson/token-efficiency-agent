# -*- coding: utf-8 -*-
"""
config.py —— 配置加载模块

职责：读取 config.toml，解析出一个个「profile」（模型服务商预设）。
一个 profile = base_url + model + api_key 三元组，
切换模型服务商 = 切换 profile，代码完全不用改。

设计决策（面试可讲）：
- api_key 永远不写进配置文件，文件里只写「去哪个环境变量取 key」。
  这样 config.toml 可以放心提交到 git，不会泄露密钥。
- 优先级：命令行参数 > 环境变量 > 配置文件（业界通用惯例）。
"""

# ---- 导入区讲解 --------------------------------------------------------
# tomllib 是 Python 3.11+ 自带的 TOML 文件解析库（标准库，无需安装）。
# 如果你的电脑 Python 版本低于 3.11，这里会 ImportError，
# 我们捕获它并给出友好提示（可以 pip install tomli 作为替代）。
try:
    import tomllib  # Python 3.11+ 自带
except ModuleNotFoundError:  # 低版本 Python 的退路
    try:
        import tomli as tomllib  # pip install tomli，接口和 tomllib 一样
    except ModuleNotFoundError:
        raise SystemExit(
            "需要 Python 3.11+，或先执行: pip install tomli"
        )

import os  # 标准库：读环境变量用
from dataclasses import dataclass, field  # 见下方讲解
from pathlib import Path  # 见下方讲解


# ---- 高级特性讲解：@dataclass ------------------------------------------
# dataclass 是 Python 的「数据类」装饰器。写上 @dataclass 后，
# Python 会自动帮你生成 __init__（构造函数）、__repr__（打印格式）等样板代码。
# 等价于手写：
#     class Profile:
#         def __init__(self, name, base_url, model, api_key):
#             self.name = name
#             ...
# 但只需要声明字段和类型，省掉大量重复代码。
@dataclass
class Profile:
    """一个模型服务商的完整连接信息。"""
    name: str       # profile 的名字，比如 "deepseek"
    base_url: str   # API 地址，比如 "https://api.deepseek.com"
    model: str      # 模型名，比如 "deepseek-chat"
    api_key: str = field(repr=False)    # 密钥（已经从环境变量里取出来的真实值）
    reasoning_effort: str = ""  # none / low / medium / high；空值不发送参数

    enable_thinking: bool | None = None
    stream: bool = True
    include_usage: bool = True
    # 每百万 token 单价（元）：input / cached / output。未声明则不折算成本，
    # 避免拿猜的价格算出看似精确的数字。缓存权重 = cached / input。
    prices: dict | None = None

    # ---- 高级特性讲解：类型注解（type hints）----------------------------
    # 上面每行末尾的 ": str" 是类型注解。它【不会】在运行时强制检查类型，
    # 作用是：1) 给人看，代码即文档；2) 给 IDE / 静态检查工具（mypy）看，
    # 能在你写代码时就发现类型错误。初学者可以把它当「注释的加强版」。


def load_config(config_path: Path) -> dict:
    """
    读取 TOML 配置文件，返回一个嵌套字典。

    TOML 长这样：
        [profiles.deepseek]
        base_url = "https://api.deepseek.com"
        model = "deepseek-chat"
        api_key_env = "DEEPSEEK_API_KEY"

    解析后变成：
        {"profiles": {"deepseek": {"base_url": ..., "model": ..., ...}}}
    """
    # ---- 高级特性讲解：with 语句（上下文管理器）--------------------------
    # with open(...) as f: 保证代码块结束时文件一定被关闭，
    # 哪怕中间抛出异常也不会泄露文件句柄。永远优先用 with 而不是裸 open。
    #
    # "rb" 表示以二进制模式读取——tomllib 官方要求传二进制文件对象，
    # 它自己负责按 UTF-8 解码，这样能正确处理各种编码的配置文件。
    if not config_path.exists():
        raise SystemExit(
            f"找不到配置文件 {config_path}\n"
            f"请先复制 config.example.toml 为 config.toml 并填入你的配置。"
        )
    with open(config_path, "rb") as f:
        return tomllib.load(f)


def get_profile(cfg: dict, name: str) -> Profile:
    """
    从配置字典中取出指定名字的 profile，并把 api_key 从环境变量解析出来。

    参数:
        cfg:  load_config 返回的整个配置字典
        name: 想要的 profile 名字，比如 "deepseek"
    """
    profiles = cfg.get("profiles", {})
    # ---- 高级特性讲解：dict.get(key, default) ----------------------------
    # 普通写法 cfg["profiles"] 在键不存在时会抛 KeyError 崩溃；
    # .get() 则在键不存在时安静地返回默认值（这里是空字典 {}）。
    # 处理「可能缺失」的数据时用 .get()，处理「必须存在」的数据时用 []
    # （让它尽早崩溃暴露问题，而不是带着错误数据继续跑）。

    if name not in profiles:
        available = ", ".join(profiles.keys()) or "（空）"
        raise SystemExit(
            f"配置里没有名为 '{name}' 的 profile。现有的：{available}"
        )

    p = profiles[name]
    base_url = (os.getenv(p.get("base_url_env", "")) or p["base_url"]).rstrip("/")  # 去掉末尾斜杠，避免拼出 //chat
    model = os.getenv(p.get("model_env", "")) or p["model"]

    # ---- api_key 解析：环境变量优先，配置文件兜底 ------------------------
    # 推荐方式：配置里写 api_key_env = "DEEPSEEK_API_KEY"，
    # 真实密钥放在环境变量里（export DEEPSEEK_API_KEY=sk-xxx）。
    key_env_name = p.get("api_key_env", "")
    api_key = os.environ.get(key_env_name, "") if key_env_name else ""

    # 兜底：允许直接在配置里写 api_key（仅限本地学习，不要提交到 git！）
    if not api_key:
        api_key = p.get("api_key", "")

    # 本地模型（如 Ollama）通常不需要 key，所以只在 URL 不像本地地址时才强制要求
    is_local = "localhost" in base_url or "127.0.0.1" in base_url
    if not api_key and not is_local:
        raise SystemExit(
            f"profile '{name}' 缺少 api_key。\n"
            f"PowerShell：$env:{key_env_name or '<你的环境变量名>'} = \"sk-xxx\"（或 Read-Host -AsSecureString 避免回显）\n"
            f"bash/zsh：export {key_env_name or '<你的环境变量名>'}=sk-xxx\n"
            f"或在 config.toml 的 [{name}] 段里直接写 api_key = \"sk-xxx\"（不推荐）"
        )

    reasoning_env = p.get("reasoning_effort_env", "")
    reasoning_effort = os.environ.get(reasoning_env, "") if reasoning_env else ""
    if not reasoning_effort:
        reasoning_effort = p.get("reasoning_effort", "")
    reasoning_effort = str(reasoning_effort).strip()
    if reasoning_effort not in {"", "none", "minimal", "low", "medium", "high", "xhigh", "max"}:
        raise SystemExit(
            f"profile '{name}' 的 reasoning_effort 不合法：{reasoning_effort}。"
            "可选值：none、minimal、low、medium、high、xhigh、max，或留空。"
        )

    prices = p.get("prices")
    if prices is not None:
        if not isinstance(prices, dict) or set(prices) != {"input", "cached", "output"} \
                or not all(isinstance(v, (int, float)) and v >= 0 for v in prices.values()):
            raise SystemExit(f"profile '{name}' 的 prices 需含 input/cached/output 三个非负数（元/百万 token）")
    for flag in ("enable_thinking", "stream", "include_usage"):
        if flag in p and not isinstance(p[flag], bool):
            raise SystemExit(f"{flag} 请使用 TOML 布尔值 true / false")

    return Profile(
        name=name,
        base_url=base_url,
        model=model,
        api_key=api_key,
        reasoning_effort=reasoning_effort,
        enable_thinking=p.get("enable_thinking"),
        stream=p.get("stream", True),
        include_usage=p.get("include_usage", True),
        prices=prices,
    )


def add_budget_arguments(parser):
    """交互入口与文件评测共用。Lab 的预算单位及作用范围不同。"""
    from .loop import MAX_CONTEXT_CHARS
    from .tools import MAX_OUTPUT_CHARS

    parser.add_argument("--context-chars", type=int, default=MAX_CONTEXT_CHARS,
                        help="消息 JSON 字符软预算，不含工具定义")
    parser.add_argument("--keep-recent", type=int, default=6, help="保护最近几条消息，可填 0")
    parser.add_argument("--read-delivery", choices=("legacy", "preview_ref"), default="legacy",
                        help="read 使用原策略或限长预览加本次任务内 fetch，预览模式要求预算至少 192 字符")
    parser.add_argument("--output-chars", type=int, default=MAX_OUTPUT_CHARS,
                        help="单次读取、搜索或命令输出的正文字符上限，preview_ref 的 read 和 fetch 包含说明")
