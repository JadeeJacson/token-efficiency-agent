"""终端和评测报告共用计量口径。缺失的用量不补零。"""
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
        "cached_tokens", usage.get("prompt_cache_hit_tokens"))
    reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
    return dict(input=prompt, output=completion, total=total, cached=cached, reasoning=reasoning,
                cache_write=usage.get("cache_creation_input_tokens"))


def sums(rows):
    return {key: sum(row[key] for row in rows)
            if rows and all(row[key] is not None for row in rows) else None
            for key in tokens({})}
