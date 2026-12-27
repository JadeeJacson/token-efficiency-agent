"""Reassemble contiguous evidence emitted by the fetch tool."""

from collections import defaultdict
import json
import re

PAGE = re.compile(
    r"\[(result-[a-f0-9]+-\d+\.txt) 字符 (\d+)-(\d+) / 共 (\d+)"
    r"，(?:下一页 offset=(\d+)|已到末尾)\]\n"
)


def fetch_pages(request):
    calls = {}
    for message in request["messages"]:
        if message["role"] == "assistant":
            calls = {call["id"]: call["function"] for call in message.get("tool_calls", [])}
        if message["role"] != "tool":
            continue
        call = calls.get(message["tool_call_id"])
        if not call or call.get("name") != "fetch":
            continue
        match = PAGE.match(message["content"])
        if not match:
            continue
        try:
            args = json.loads(call["arguments"])
        except (ValueError, TypeError):
            continue
        if not isinstance(args, dict):
            continue
        ref, first, last, total, next_page = match.groups()
        first, last, total = int(first), int(last), int(total)
        body = message["content"][match.end() :]
        if (
            args.get("path") == ref
            and args.get("offset", 0) == first
            and 0 <= first < last <= total
            and last - first == len(body)
            and (int(next_page) == last < total if next_page else last == total)
        ):
            yield (ref, total), first, body


def contiguous(requests):
    pages = defaultdict(set)
    for request in requests:
        for key, offset, body in fetch_pages(request):
            pages[key].add((offset, body))
    for parts in pages.values():
        spans = []
        valid = True
        for offset, body in sorted(parts):
            if not spans or offset > spans[-1][0] + len(spans[-1][1]):
                spans.append((offset, body))
                continue
            start, prefix = spans[-1]
            overlap = min(len(body), start + len(prefix) - offset)
            if prefix[offset - start : offset - start + overlap] != body[:overlap]:
                valid = False
                break
            spans[-1] = start, prefix + body[overlap:]
        if valid:
            yield from (body for _, body in spans)
