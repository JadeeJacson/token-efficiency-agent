"""终端和评测报告共用计量口径。缺失的用量不补零。"""

import json
from time import perf_counter


def elapsed(start):
    return round(1000 * (perf_counter() - start))


def tokens(usage):
    prompt = usage.get("prompt_tokens")
    completion = usage.get("completion_tokens")
    total = usage.get("total_tokens")
    if total is None and prompt is not None and completion is not None:
        total = prompt + completion
    cached = (usage.get("prompt_tokens_details") or {}).get(
        "cached_tokens", usage.get("prompt_cache_hit_tokens")
    )
    reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
    return dict(
        input=prompt,
        output=completion,
        total=total,
        cached=cached,
        reasoning=reasoning,
        cache_write=usage.get("cache_creation_input_tokens"),
    )


def cost(row, prices):
    """有效成本（元）：缓存命中按 cached 单价折算。prices 未声明或
    usage 不完整时为 None，不拿猜测的价格填充。"""
    if not prices or None in (row["input"], row["cached"], row["output"]):
        return None
    return (
        (row["input"] - row["cached"]) * prices["input"]
        + row["cached"] * prices["cached"]
        + row["output"] * prices["output"]
    ) / 1_000_000


def sums(rows):
    return {
        key: sum(row[key] for row in rows) if rows and all(row[key] is not None for row in rows) else None
        for key in tokens({})
    }


def prior_observations(history, messages):
    """按上一批调用次序记录原样进入本次请求的观察。允许末尾追加提示，不复制正文。"""

    def last_batch(items):
        end = len(items)
        while end and items[end - 1]["role"] == "system":
            end -= 1
        start = end
        while start and items[start - 1]["role"] == "tool":
            start -= 1
        return items[start:end]

    sent, original = last_batch(messages), last_batch(history)
    if len(original) != len(sent):
        return []
    return [
        before["tool_call_id"]
        if before["tool_call_id"] == after["tool_call_id"]
        and before["content"]
        and after["content"].startswith(before["content"])
        else None
        for before, after in zip(original, sent)
    ]


def request_sizes(messages, schema):
    """与上下文软预算同口径。按请求顺序保留每次出现，跨轮复用 ID 也不合并。"""

    def size(obj):
        return len(json.dumps(obj, ensure_ascii=False))

    return dict(
        message_chars=sum(map(size, messages)),
        schema_chars=size(schema) if schema else 0,
        tool_messages=[
            dict(index=index, call_id=message["tool_call_id"], request_visible_chars=len(message["content"]))
            for index, message in enumerate(messages)
            if message["role"] == "tool"
        ],
    )


def delivery_sizes(original, retained, delivered):
    """原文按工具生成的字符串计算。省略标记、暂存说明等计入新增开销。"""
    return dict(
        original_chars=original,
        retained_chars=retained,
        omitted_chars=original - retained,
        metadata_chars=delivered - retained,
        delivered_chars=delivered,
        visible_chars=delivered,
        measurement_status="measured",
    )
