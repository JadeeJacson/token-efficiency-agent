"""阶段是预设，单变量可以覆盖。不需要为每个组合复制代码。"""
from dataclasses import dataclass, asdict, replace


@dataclass(frozen=True)
class Options:
    description: str = "full"
    edit: str = "rewrite"
    result: str = "inline"
    truncate: str = "both"
    limit: int = 1600
    head_percent: int = 50
    # 单个 trial 累计交付给模型的工具文本字符上限；0 表示不启用（历史实验口径）。
    # M05 正式组固定为 9000，见 docs/m05-evaluation-v1.md。
    delivery_cap: int = 0
    namespace: str = "flat"
    loading: str = "eager"
    discovery: str = "keyword"
    retrieval: str = "none"
    layout: str = "prefix"
    compression: str = "none"
    budget: int = 4000
    trigger: str = "threshold"
    keep_recent: int = 6
    summary_limit: int = 2400
    memory: str = "none"
    memory_k: int = 3
    hook: str = "off"
    dispatch: str = "serial"
    plan: str = "off"
    worker: str = "off"
    permission: str = "workspace"
    interrupt: str = "continue"
    recovery: str = "observe"
    repeat: str = "warn"
    turns: int = 8
    attempts: int = 2


CHOICES = dict(description="full brief", edit="rewrite patch",
               result="inline file preview_ref preview_ref_search preview_ref_search_only preview_ref_hybrid",
               truncate="none head tail both", namespace="flat scoped", loading="eager defer",
               discovery="keyword vector", retrieval="none grep vector window", layout="prefix suffix",
               compression="none drop extract linked clear summary summary_ref summary_provenance", trigger="threshold rewrite", memory="none session persistent relevant latest",
               hook="off before_model before_tool after_tool", dispatch="serial parallel",
               plan="off prompt external", worker="off reader", permission="workspace declared",
               interrupt="continue stop", recovery="observe retry", repeat="off warn stop stalled")
LIMITS = {"memory_k": (1, 100), "turns": (1, 64), "attempts": (1, 5), "budget": (64, 500000), "limit": (64, 50000),
          "head_percent": (0, 100), "keep_recent": (0, 64), "summary_limit": (256, 20000),
          "delivery_cap": (0, 500000)}

BASE = Options()
TOOLS = replace(BASE, edit="patch", retrieval="grep")
CONTEXT = replace(TOOLS, compression="extract", budget=1800, memory="session")
GUARDED = replace(CONTEXT, permission="declared", recovery="retry", hook="before_tool")
RESEARCH = replace(GUARDED, retrieval="vector", memory="relevant", plan="external")
TEAM = replace(RESEARCH, worker="reader", namespace="scoped", loading="defer")
PRESETS = dict(base=BASE, tools=TOOLS, context=CONTEXT, guarded=GUARDED,
               research=RESEARCH, team=TEAM)


def resolve(name, overrides):
    if name not in PRESETS:
        raise ValueError(f"未知预设 {name}")
    values = asdict(PRESETS[name])
    for key, value in overrides.items():
        if key in LIMITS:
            lo, hi = LIMITS[key]
            if not isinstance(value, (str, int)) or isinstance(value, bool) or not lo <= int(value) <= hi:
                raise ValueError(f"{key} 要在 {lo} 到 {hi} 之间")
            value = int(value)
        elif key not in CHOICES or value not in CHOICES[key].split():
            raise ValueError(f"无效设置 {key}={value}")
        values[key] = value
    return Options(**values)
