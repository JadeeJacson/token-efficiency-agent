"""加载本地 TOML 连接配置。凭据优先取自环境变量，计价表只用于统计。"""

try:
    import tomllib
except ModuleNotFoundError:
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        raise SystemExit("需要 Python 3.11+，或先执行: pip install tomli")

import os
import json
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit


@dataclass
class Profile:
    """一个模型服务商的完整连接信息。"""

    name: str
    base_url: str
    model: str
    api_key: str = field(repr=False)  # 避免把密钥写入对象的调试输出
    reasoning_effort: str = ""

    enable_thinking: bool | None = None
    stream: bool = True
    include_usage: bool = True
    # 价格单位为元 / 百万 token。未声明价格时只汇总用量。
    prices: dict | None = None


def load_config(config_path: Path) -> dict:
    """读取配置文件，缺失时在创建客户端前退出。"""
    extra_path = config_path.with_name(config_path.name + ".providers.json")
    if not config_path.exists() and not extra_path.exists():
        raise SystemExit(
            f"找不到配置文件 {config_path}\n请先复制 config.example.toml 为 config.toml 并填入你的配置。"
        )
    if config_path.exists():
        with open(config_path, "rb") as stream:
            cfg = tomllib.load(stream)
    else:
        cfg = {"profiles": {}}
    if extra_path.exists():
        with open(extra_path, encoding="utf-8") as stream:
            extra = json.load(stream)
        cfg["profiles"] = {**cfg.get("profiles", {}), **extra.get("profiles", {})}
        if extra.get("default_profile"):
            cfg["default_profile"] = extra["default_profile"]
    return cfg


def get_profile(cfg: dict, name: str, *, allow_missing_key=False) -> Profile:
    """解析指定连接及其环境变量覆盖项，校验推理参数、流式选项和单价。"""
    profiles = cfg.get("profiles", {})

    if name not in profiles:
        available = ", ".join(profiles.keys()) or "（空）"
        raise SystemExit(f"配置里没有名为 '{name}' 的 profile。现有的：{available}")

    profile = profiles[name]
    base_url = (os.getenv(profile.get("base_url_env", "")) or profile["base_url"]).rstrip("/")
    model = os.getenv(profile.get("model_env", "")) or profile["model"]

    # 环境变量为空时才回退到本地配置。
    key_env_name = profile.get("api_key_env", "")
    api_key = os.environ.get(key_env_name, "") if key_env_name else ""

    if not api_key:
        api_key = profile.get("api_key", "")

    # 本地服务可省略密钥。
    is_local = urlsplit(base_url).hostname in ("localhost", "127.0.0.1", "::1")
    if not api_key and not is_local and not allow_missing_key:
        raise SystemExit(
            f"profile '{name}' 缺少 api_key。\n"
            f'PowerShell：$env:{key_env_name or "<你的环境变量名>"} = "sk-xxx"（或 Read-Host -AsSecureString 避免回显）\n'
            f"bash/zsh：export {key_env_name or '<你的环境变量名>'}=sk-xxx\n"
            f'或在 config.toml 的 [{name}] 段里直接写 api_key = "sk-xxx"（不推荐）'
        )

    reasoning_env = profile.get("reasoning_effort_env", "")
    reasoning_effort = os.environ.get(reasoning_env, "") if reasoning_env else ""
    if not reasoning_effort:
        reasoning_effort = profile.get("reasoning_effort", "")
    reasoning_effort = str(reasoning_effort).strip()
    if reasoning_effort not in {"", "none", "minimal", "low", "medium", "high", "xhigh", "max"}:
        raise SystemExit(
            f"profile '{name}' 的 reasoning_effort 不合法：{reasoning_effort}。"
            "可选值：none、minimal、low、medium、high、xhigh、max，或留空。"
        )

    prices = profile.get("prices")
    if prices is not None:
        if (
            not isinstance(prices, dict)
            or set(prices) != {"input", "cached", "output"}
            or not all(isinstance(price, (int, float)) and price >= 0 for price in prices.values())
        ):
            raise SystemExit(
                f"profile '{name}' 的 prices 需含 input/cached/output 三个非负数（元/百万 token）"
            )
    for flag in ("enable_thinking", "stream", "include_usage"):
        if flag in profile and not isinstance(profile[flag], bool):
            raise SystemExit(f"{flag} 请使用 TOML 布尔值 true / false")

    return Profile(
        name=name,
        base_url=base_url,
        model=model,
        api_key=api_key,
        reasoning_effort=reasoning_effort,
        enable_thinking=profile.get("enable_thinking"),
        stream=profile.get("stream", True),
        include_usage=profile.get("include_usage", True),
        prices=prices,
    )


def add_budget_arguments(parser):
    """交互入口与文件评测共用。Lab 的预算单位及作用范围不同。"""
    from .loop import MAX_CONTEXT_CHARS
    from .tools import MAX_OUTPUT_CHARS

    parser.add_argument(
        "--context-chars", type=int, default=MAX_CONTEXT_CHARS, help="消息 JSON 字符软预算，不含工具定义"
    )
    parser.add_argument("--keep-recent", type=int, default=6, help="保护最近几条消息，可填 0")
    parser.add_argument(
        "--read-delivery",
        choices=("legacy", "preview_ref"),
        default="legacy",
        help="read 使用原策略或限长预览加本次任务内 fetch，预览模式要求预算至少 192 字符",
    )
    parser.add_argument(
        "--output-chars",
        type=int,
        default=MAX_OUTPUT_CHARS,
        help="单次读取、搜索或命令输出的正文字符上限，preview_ref 的 read 和 fetch 包含说明",
    )
