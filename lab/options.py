"""阶段是预设，单变量可以覆盖。不需要为每个组合复制代码。"""
from dataclasses import dataclass, asdict, replace


@dataclass(frozen=True)
class Options:
    description: str = "full"
    edit: str = "rewrite"
    result: str = "inline"
    truncate: str = "both"
    limit: int = 1600
    namespace: str = "flat"
    loading: str = "eager"
    discovery: str = "keyword"
    retrieval: str = "none"
    layout: str = "prefix"
    compression: str = "none"
    budget: int = 4000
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


CHOICES = dict(description="full brief", edit="rewrite patch", result="inline file",
               truncate="head tail both", namespace="flat scoped", loading="eager defer",
               discovery="keyword vector", retrieval="none grep vector window", layout="prefix suffix",
               compression="none drop extract linked", memory="none session persistent relevant latest",
               hook="off before_model before_tool after_tool", dispatch="serial parallel",
               plan="off prompt external", worker="off reader", permission="workspace declared",
               interrupt="continue stop", recovery="observe retry", repeat="off warn stop stalled")
LIMITS = {"memory_k": (1, 100), "turns": (1, 64), "attempts": (1, 5), "budget": (64, 500000), "limit": (64, 50000)}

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
