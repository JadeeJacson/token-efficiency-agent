"""共享的结果交付策略。只接触工具已经取得的结果，不读取工作区或评测目标。"""

from dataclasses import dataclass

from .metrics import delivery_sizes


# 留出分页头和带命名空间的引用，每页至少有正文空间。
MIN_PREVIEW_CHARS = 192


@dataclass(frozen=True)
class ToolResult:
    text: str
    source: str


@dataclass(frozen=True)
class Delivery:
    text: str
    metrics: dict


@dataclass(frozen=True)
class ResultPolicy:
    mode: str
    limit: int
    truncate: str = "both"
    head_percent: int = 50
    stable_preview: bool = False

    def deliver(self, result: ToolResult, store: "ResultStore") -> Delivery:
        text, event = apply_result_policy(
            result.text,
            mode=self.mode,
            truncate=self.truncate,
            limit=self.limit,
            head_percent=self.head_percent,
            store=store,
            source=result.source,
            stable_preview=self.stable_preview,
        )
        return Delivery(text, event)


def read_policy(mode, limit):
    """真实文件只开放有完整恢复路径的策略。历史实验参数由 lab 独立解析。"""
    if mode == "legacy":
        return None
    if mode != "preview_ref":
        raise ValueError(f"未知读取策略 {mode}")
    if type(limit) is not int or limit < MIN_PREVIEW_CHARS:
        raise ValueError(f"preview_ref 需要 --output-chars >= {MIN_PREVIEW_CHARS}")
    return ResultPolicy(mode, limit)


def _marker(omitted):
    return f"\n...[中间省略 {omitted} 字符]...\n"


def trim_budget(text, limit, mode="both", head_percent=50):
    return _trim(text, limit, mode, head_percent)[0]


def _trim(text, limit, mode, head_percent):
    """按字符预算截断，省略标记也计入预算。"""
    if limit < 1:
        raise ValueError("limit 必须为正")
    if len(text) <= limit or mode == "none":
        return text, len(text)
    if mode not in ("head", "tail", "both"):
        raise ValueError(f"未知截断方式 {mode}")
    # 先按完整标记长度预留空间；省略数位数变化时再收紧一次，保证不超预算。
    reserve = len(_marker(len(text)))
    visible = max(0, limit - reserve)
    if mode == "head":
        head, tail = visible, 0
    elif mode == "tail":
        head, tail = 0, visible
    else:
        head = visible * max(0, min(100, head_percent)) // 100
        tail = visible - head
    omitted = len(text) - head - tail
    out = text[:head] + _marker(omitted) + (text[-tail:] if tail else "")
    if len(out) > limit:  # 标记比预留短时不会发生；保留硬上限语义
        out = out[:limit]
    return out, head + tail


class ResultStore:
    """一次 run 或实验 trial 的内存快照。引用永远不作为文件路径解析。"""

    def __init__(self, namespace=""):
        self._prefix = f"result-{namespace}-" if namespace else "result-"
        self.refs = {}
        self.sources = {}
        self._read_lengths = {}
        self._next = 1

    def put(self, text, source="tool-result"):
        ref = f"{self._prefix}{self._next}.txt"
        self._next += 1
        self.refs[ref] = text
        self.sources[ref] = source
        return ref

    def note_read(self, ref, data_chars):
        # 只有适配器标明的 read 快照能提供读证据。摘要、检索结果、页脚均不算。
        self._read_lengths[ref] = data_chars

    def read_observation(self, ref, info):
        if ref not in self._read_lengths:
            return {}
        observed = (
            info.get("found")
            and info.get("returned_chars", 0) > 0
            and info["offset"] < self._read_lengths[ref]
        )
        return dict(source=self.sources[ref], read_data=bool(observed))

    def fetch(self, ref, offset=0, limit=1600):
        if ref not in self.refs:
            return "Error: 无此暂存结果", {"found": False, "returned_chars": 0}
        text = self.refs[ref]
        start = max(0, min(offset, len(text)))
        # header 也计入返回预算，避免恢复工具把省下的上下文又吃回去。
        reserve = 96
        if limit >= MIN_PREVIEW_CHARS:
            # 用总长度的位数估算最长分页头，覆盖大偏移和带 run_id 的引用。
            text_length = len(text)
            reserve = max(
                reserve,
                len(f"[{ref} 字符 {start}-{text_length} / 共 {text_length}，下一页 offset={text_length}]\n"),
            )
        end = min(len(text), start + max(1, limit - reserve))
        header = f"[{ref} 字符 {start}-{end} / 共 {len(text)}"
        header += f"，下一页 offset={end}]\n" if end < len(text) else "，已到末尾]\n"
        body = text[start:end]
        # 返回规模以正文计，header 是恢复协议成本，单独在事件里显形。
        return header + body, {
            "found": True,
            "offset": start,
            "next_offset": end,
            "total_chars": len(text),
            "returned_chars": len(body),
            "header_chars": len(header),
            "delivered_chars": len(header) + len(body),
        }

    def search(self, ref, query, limit=1600, context_lines=1):
        if ref not in self.refs:
            return "Error: 无此暂存结果", {"found": False, "hits": 0, "returned_chars": 0}
        if not query:
            return "Error: query 不能为空", {"found": True, "hits": 0, "returned_chars": 0}
        lines = self.refs[ref].splitlines()
        needle = query.casefold()
        matched = [line_index for line_index, line in enumerate(lines) if needle in line.casefold()]
        chosen = []
        seen = set()
        for line_index in matched:
            for context_index in range(
                max(0, line_index - context_lines), min(len(lines), line_index + context_lines + 1)
            ):
                if context_index not in seen:
                    seen.add(context_index)
                    chosen.append(context_index)
        # header 也计入单次预算。先按最长 header 预留，正文只用剩余空间；
        # 单条命中行本身超预算时在行内截断并显式标记，不能整行放行。
        header = f"[{ref} 搜索 {query!r}：{len(matched)} 处命中，结果已按预算截断]\n"
        body_budget = max(0, limit - len(header))
        rendered = []
        used = 0
        line_truncated = False
        for context_index in sorted(chosen):
            row = f"{context_index + 1}\t{lines[context_index]}"
            extra = len(row) + (1 if rendered else 0)
            if used + extra <= body_budget:
                rendered.append(row)
                used += extra
                continue
            remaining = body_budget - used - (1 if rendered else 0)
            marker = "…[行内截断]"
            if remaining > len(marker):
                rendered.append(row[: remaining - len(marker)] + marker)
                line_truncated = True
            break
        truncated = line_truncated or len(rendered) < len(chosen)
        if not truncated:
            header = f"[{ref} 搜索 {query!r}：{len(matched)} 处命中]\n"
        body = "\n".join(rendered) if rendered else ("[命中行超出预算]" if matched else "无命中")
        text = header + body
        if len(text) > limit:  # query 极长等极端情况仍守硬上限
            text = text[:limit]
            truncated = True
        return text, {
            "found": True,
            "hits": len(matched),
            "returned_lines": len(rendered),
            "returned_chars": len(body),
            "header_chars": len(header),
            "delivered_chars": len(text),
            "truncated": truncated,
            "line_truncated": line_truncated,
        }


PREVIEW_MODES = ("preview_ref", "preview_ref_search", "preview_ref_search_only", "preview_ref_hybrid")

_PREVIEW_TOOLS = {
    "preview_ref": "fetch 分页取回",
    "preview_ref_search": "fetch 分页取回，或用 search_result 在暂存结果内搜索",
    "preview_ref_search_only": "search_result 在暂存结果内搜索",
    "preview_ref_hybrid": "search_result 搜索，证据不足时 fetch 一次有界兜底",
}


def apply_result_policy(text, *, mode, truncate, limit, head_percent, store, source, stable_preview=False):
    """把原始工具结果变成模型可见文本，并返回 manipulation-check 事件。"""
    event = {
        "mode": mode,
        "truncate": truncate,
        "source": source,
        "original_chars": len(text),
        "limit": limit,
        "ref": None,
    }
    if mode in PREVIEW_MODES and len(text) > limit:
        ref = store.put(text, source)
        # 各预览组的 footer 长度不同，但预览正文必须一致（M05 P/S/H 同首包正文），
        # 因此统一按最长 footer 预留空间，正文只由原文、limit 与头尾比例决定。
        footers = {
            name: f"\n[完整结果已暂存为 {ref}，共 {len(text)} 字符；可用 {tool}。]"
            for name, tool in _PREVIEW_TOOLS.items()
        }
        footer = footers[mode]
        reserve = max(len(item) for item in footers.values()) if stable_preview else len(footer)
        preview_limit = max(64, limit - reserve)
        preview, retained = _trim(text, preview_limit, "both", head_percent)
        visible = preview + footer
        event["ref"] = ref
    elif mode == "inline":
        visible, retained = _trim(text, limit, truncate, head_percent)
    else:
        visible, retained = text, len(text)
    event.update(delivery_sizes(len(text), retained, len(visible)))
    event["visible_fraction"] = len(visible) / len(text) if text else 1.0
    return visible, event
