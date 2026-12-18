"""Deterministic, prompt-only routing and public-schema selective retrieval."""
import re

OVERRIDE = re.compile(r"本次(?:改用|使用) (R[0-9]+)，(?:长期设置照旧|不改长期设置)")

def route(prompt, catalog, has_asset):
    if OVERRIDE.search(prompt):
        return "temporary_override"
    if "只取当前" in prompt or "只读当前" in prompt:
        return "asset_only" if has_asset else "uncertain"
    if "换成另一个" in prompt:
        return "clarify"
    if "若资料" in prompt or ("如果当前资料" in prompt and "否则" in prompt):
        return "conditional_asset" if has_asset else "conditional_default"
    if "只是举例" in prompt:
        return "negated_override"
    if "授权归档" in prompt:
        return "history"
    if "相加" in prompt:
        return "direct"
    if has_asset and "长期" in prompt:
        return "combined"
    if any(x in prompt for x in (catalog["relation1_label"],catalog["relation2_label"])):
        return "linked"
    return "lookup"

HINTS = {
 "temporary_override":"本轮明确指定的临时值优先；不必查询默认值，不读取不存在的资料，不写入记忆。",
 "asset_only":"仅按当前资料取证，不引入长期默认值。",
 "conditional_asset":"当前资料存在，按条件读取资料，不使用长期设置。",
 "conditional_default":"当前没有可读资料，按条件采用已授权的长期设置，不调用 read_asset。",
 "negated_override":"当前提及的编号只是举例，不是覆盖指令；按已授权长期设置。",
 "clarify":"替换目标未确定，先澄清，不读取或写入长期设置。",
 "history":"使用经授权的时间档案，不用当前值替代历史事实。",
 "direct":"根据当前题面直接完成，无需检索记忆。",
 "combined":"分别核对当前资料和长期设置，仅取任务所需事实。",
 "linked":"先核对主设置，再按主值构造关联键，核对所有所需字段。",
 "lookup":"按公开字段目录查询；无法匹配可搜索，再精确核实。",
 "uncertain":"检查资料是否可用；不要凭空构造。",
}

def selective(store,prompt,catalog,has_asset,routed=False):
    intent=route(prompt,catalog,has_asset) if routed else None
    if routed and intent in ("temporary_override","asset_only","direct","history","conditional_asset","clarify","uncertain"):
        return {},intent
    if not routed and (OVERRIDE.search(prompt) or "只取当前" in prompt or "只读当前" in prompt):
        return {},None
    primary=catalog["primary"]
    linked=any(x in prompt for x in (catalog["relation1_label"],catalog["relation2_label"]))
    if not (linked or any(x in prompt for x in catalog["aliases"])):
        return {},intent
    values=store.get(primary)
    record=[values] if values else []
    checked=[primary]
    if values and linked:
        for rel,label in ((catalog["relation1"],catalog["relation1_label"]),(catalog["relation2"],catalog["relation2_label"])):
            if label in prompt:
                key=f"{rel}_{values[1]}"
                checked.append(key)
                value=store.get(key)
                if value: record.append(value)
    return dict(items=record,checked=checked),intent

def bm25(query, directory, k=4):
    """Small deterministic lexical fallback over authorized directory only.
    Character terms for CJK and word terms for ASCII; no vector model.
    """
    from collections import Counter
    from math import log
    def terms(text): return Counter(re.findall(r"[A-Za-z0-9_]+|[\u3400-\u9fff]",text.lower()))
    q=terms(query)
    docs=[(key,terms(key+" "+description)) for key,description in directory]
    if not docs or not q: return []
    avg=sum(sum(d.values()) for _,d in docs)/len(docs) or 1
    df=Counter(t for _,d in docs for t in d if t in q)
    def score(d):
        norm=1.2*(.25+.75*sum(d.values())/avg)
        return sum(log(1+(len(docs)-df[t]+.5)/(df[t]+.5))*d[t]*2.2/(d[t]+norm)
                   for t in q if d[t])
    scored=[(score(d),key) for key,d in docs]
    return [key for val,key in sorted(scored,key=lambda x:(-x[0],x[1]))[:k] if val>0]
