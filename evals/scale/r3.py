"""R3 专用适配。旧试验继续使用 ScalePilot 和原始参数。"""

import json
import re

from agent.metrics import tokens
from evals.pilot.cases import dump
from evals.pilot.strategies import valid
from .runtime import PAGE, ScalePilot, split_state


def sampled_index(raw, path, limit):
    """源码按声明形态去重，日志按错误形态去重，剩余空间均匀采样。只交付完整行。"""
    code = path.endswith(".py")
    pattern = re.compile(
        r"^(?:class |def |from |import |\w+\s*=)" if code else r"\b(?:ERROR|FATAL|Exception|Traceback)\b"
    )
    candidates, groups = [], {}
    for index, line in enumerate(raw.splitlines(), 1):
        if not pattern.search(line):
            continue
        entry = f"{index}\t{line}"
        if len(entry) + 1 > limit:
            continue
        candidates.append(entry)
        shape = line.split("=", 1)[0] if code else re.sub(r"\b[0-9a-f]{8,}\b", "#", line)
        groups.setdefault(re.sub(r"\d+", "#", shape), entry)
    if not candidates:
        return ""

    # 优先保留不同形态，避免仅前几个错误行填满窗口。
    def spread(items):
        intervals = [(0, len(items))]
        for start, end in intervals:
            if start < end:
                mid = (start + end) // 2
                yield items[mid]
                if start < mid:
                    intervals.append((start, mid))
                if mid + 1 < end:
                    intervals.append((mid + 1, end))

    selected = set()
    for items in (list(groups.values()), candidates):
        for entry in spread(items):
            if limit < 8:
                break
            if entry not in selected and len(entry) + 1 <= limit:
                selected.add(entry)
                limit -= len(entry) + 1
        if code:
            break
    return "\n".join(entry for entry in candidates if entry in selected)


def decide(usage, prices, remaining, blocks):
    """只使用上次主请求的实测命中、已知阶段数和报价。先静态声明估算开销。"""
    seen = tokens(usage)
    size, hits = seen["input"], seen["cached"]
    if not prices or not size or hits is None or not 0 <= hits <= size:
        return dict(action="retain", reason="unknown")
    # 同一条历史重复发送。摘要由多个分块顺序生成，每块估计附带 512 输入、768 输出。
    keep = remaining * ((size - hits) * prices["input"] + hits * prices["cached"])
    compress = (size + 512 * blocks + remaining * 1024) * prices["input"] + 768 * blocks * prices["output"]
    return dict(
        action="summarize" if compress < keep else "retain",
        reason="forecast",
        remaining=remaining,
        keep_cny=keep / 1e6,
        compress_cny=compress / 1e6,
        previous_input=size,
        previous_cached=hits,
    )


class R3Pilot(ScalePilot):
    def install(self):
        super().install()
        self.snapshots = {}
        self.decision = None
        arm = self.arm
        if self.point == "repo":
            self.add("list_paths", "返回全部可读文件的相对路径，供逐级遍历以外的完整清单查询。")
            if arm == "indexed":
                self.add(
                    "find_path",
                    "按目录或路径字面子串过滤可读路径。最多 30 条，超限时请缩小范围。",
                    query="string",
                )
        if "search_result" in self.tools or (arm == "adaptive" and self.point in ("code", "log")):
            self.add(
                "search_result",
                "按快照 ref（如 snap-1）搜索字面子串。不要传原文件路径。",
                ref="string",
                query="string",
            )
            self.add(
                "fetch",
                "按快照 ref（如 snap-1）取原文，offset 为从 0 开始的字符偏移。",
                ref="string",
                offset="integer",
            )
            self._system_msg["content"] = self._system_msg["content"].replace(
                "使用 result-*.txt 引用回查。", "使用回执中的 ref 回查。"
            )
            self._system_msg["content"] += " read 只接受文件 path，回查只接受快照 ref。"
        if arm == "adaptive" and self.point == "orders":
            self.add("detail", "按已读快照中的 path 和 row 取回原始记录。", path="string", row="integer")
        self.schema_chars = sum(
            len(
                json.dumps(
                    dict(name=tool.name, description=tool.description, params=tool.params), ensure_ascii=False
                )
            )
            for tool in self.tools.values()
        )

    def snapshot(self, raw, source):
        ref = f"snap-{len(self.snapshots) + 1}"
        self.snapshots[ref] = self.store.put(raw, source)
        return ref

    def process_history(self, blocks):
        if self.arm == "cache_aware":
            return "\n".join(blocks)
        if self.arm not in ("mask", "recover"):
            return super().process_history(blocks)
        state, observations = split_state(blocks)
        self._meta(event="state_snapshot", entries=len(state.splitlines()), chars=len(state))
        if self.arm == "mask":
            # 忽略普通日志正文，保留所有事件头，不按题面字段名筛选。
            headers = [
                line
                for block in observations
                for line in block.splitlines()
                if line.startswith(("[tool] ", "[user] "))
            ]
            self.hits["masked"] += 1
            return state + "\n事件头（正文遮蔽）\n" + "\n".join(headers)
        refs = [self.snapshot(observation, "history") for observation in observations]
        return state + "\n旧观察快照（按顺序，使用 ref 搜索）：" + dump(refs)

    def _build_messages(self):
        if self.arm == "cache_aware" and self.prepared and self.decision is None:
            prior = [call for call in self.model.calls if call["role"] == "main"]
            if len(prior) >= 2:
                blocks = self.data["history_blocks"]
                # 每个剩余确认阶段一轮，最终交付预计写入和确认两轮。
                remain = max(1, len(self.data["stages"]) + 1 - len(prior))
                prices = self.model.profile("main").prices if self.model.profiles else None
                self.decision = decide(prior[-1]["usage"], prices, remain, len(blocks))
                self.model.cache_choice = self.decision
                self._meta(event="cache_decision", **self.decision)
                if self.decision["action"] == "summarize":
                    self.fixed_context = self.summarize_observations(blocks)
        return super()._build_messages()

    def render(self, path):
        raw = self.files[path]
        mode = self.arm
        if mode == "adaptive":
            # 可证伪的候选分界，仅读已授权的当前工具结果。
            size = self.model.counter(raw)
            mode = (
                "full"
                if size <= 3072
                else (
                    "inline" if path.endswith(".json") else "indexed" if path.endswith(".py") else "preview"
                )
            )
            self.hits["delivery_" + mode] += 1
            self._meta(event="delivery_choice", mode=mode, size=size)
            if mode == "inline":
                return self.project_result(path, raw, inline=True)
        if mode not in ("preview", "indexed") or self.point == "repo":
            return super().render(path)
        if len(raw) <= PAGE:
            return raw
        ref = self.snapshot(raw, path)
        self.hits["externalized"] += 1
        hint = (
            f"ref={ref}，共 {len(raw)} 字符。仅需缺失证据时使用 "
            f'search_result(ref="{ref}", query="关键词") 或 fetch(ref="{ref}", offset=0)。\n'
        )
        budget = PAGE - len(hint) - 12
        index = sampled_index(raw, path, budget) if mode == "indexed" else ""
        if index:
            self.hits["index"] += 1
            return "[抽样索引] " + hint + index
        from agent.delivery import trim_budget

        return "[预览] " + hint + trim_budget(raw, budget)

    def ref_error(self, tool):
        self.hits["ref_error"] += 1
        if not self.snapshots:
            return "Error: 尚无可用快照，请先 read(path=文件名)。"
        refs = list(self.snapshots)
        tail = "offset=0" if tool == "fetch" else 'query="关键词"'
        name = "fetch" if tool == "fetch" else "search_result"
        return f'Error: 请使用当前快照 ref={dump(refs)}，例如 {name}(ref="{refs[0]}", {tail})。'

    def _execute(self, tc, turn):
        # 错误引用返回可恢复的提示，不把文件路径隐式映射为快照。
        if (
            tc.name in ("fetch", "search_result")
            and tc.name in self.tools
            and (not valid(self.tools[tc.name], tc.arguments))
        ):
            self.total_actions += 1
            if self.total_actions > 64:
                raise RuntimeError("单任务动作上限")
            self.hits[tc.name] += 1
            self.hits["invalid_custom_args"] += 1
            self.actions.append((tc.name, "", True))
            self._meta(event="policy", turn=turn, call_id=tc.id, tool=tc.name, decision="allow")
            return self._account(self.ref_error(tc.name), tc.name, tc, turn)
        return super()._execute(tc, turn)

    def custom(self, key, args, call_id):
        if key == "read" and args["path"] in self.snapshots:
            return self.ref_error(key)
        if key in ("fetch", "search_result"):
            inner = self.snapshots.get(args["ref"])
            if not inner:
                return self.ref_error(key)
            if key == "search_result":
                if not args["query"].strip() or len(args["query"]) > 256:
                    return "Error: query 长度需在 1 至 256 字符之间。"
                result, event = self.store.search(inner, args["query"], PAGE)
            else:
                if not 0 <= args["offset"] < len(self.store.refs[inner]):
                    return "Error: offset 越界，请从 0 开始。"
                result, event = self.store.fetch(inner, args["offset"], PAGE)
            self._meta(event="snapshot_receipt", ref=args["ref"], call_id=call_id, hits=event.get("hits"))
            return result.replace(inner, args["ref"], 1)
        if key in ("list_paths", "find_path"):
            query = args.get("query", "")
            paths = sorted(file for file in self.files if file not in self.blocked and query in file)
            self._meta(event="path_candidates", tool=key, count=len(paths))
            if key == "find_path" and len(paths) > 30:
                return dump(dict(total=len(paths), truncated=True, paths=paths[:30]))
            return dump(paths)
        return super().custom(key, args, call_id)
