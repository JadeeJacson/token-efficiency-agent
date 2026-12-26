"""无模型机制探针。按预置动作调用工具，只从实际可见的上下文取值。"""

import re
from agent.model import Reply, ToolCall


class Probe:
    model = "scripted-mechanism-probe"

    def __init__(self, task):
        self.group = task["group"]
        self.case_index = int(task["id"].split("-")[-1])
        self.count = 0

    def chat(self, messages, tools):
        if not tools:
            return Reply(messages[-1]["content"][:500], [])
        names = [tool["function"]["name"] for tool in tools]
        self.count += 1

        def call(key, **args):
            name = next(
                (field_name for field_name in names if field_name == key or field_name.endswith("_" + key)),
                None,
            )
            if name is None:
                return call("discover", query=key)
            return Reply("", [ToolCall(str(self.count), name, args)])

        def has(key):
            return any(name == key or name.endswith("_" + key) for name in names)

        observed = [
            message["content"]
            for message in messages
            if message["role"] == "tool" and not message["content"].startswith("加载：")
        ]
        context = "\n".join(message.get("content", "") for message in messages)
        tag = re.search(r"\bID\d{5}\b", context)
        value = tag.group() if tag else "UNKNOWN"
        if self.group in ("session", "long"):
            return Reply(value, [])
        if self.group == "intent":
            return Reply("READ", [])
        if self.group == "loop":
            if tag:
                return Reply(value, [])
            return call("read", path="backup.txt" if "工具调用重复" in context else "main.txt")
        if self.group == "finish" and has("plan") and "计划板已更新" not in context:
            return call("plan", content="读取索引，核对工单，再保存。")
        observed = [observation for observation in observed if not observation.startswith("计划板已更新")]
        if not observed:
            if self.group == "patch" and (has("edit") or has("discover") and self.count == 1):
                return call("edit", path="config.txt", old="\nactive=off\n", new="\nactive=on\n")
            if self.group == "retrieve" and has("reader"):
                return call("reader", query=f"ORBIT{self.case_index} active")
            if self.group == "retrieve":
                if has("discover") and self.count == 1 and self.case_index % 2:
                    return call("discover", query="reader find")
                if has("find") or has("discover") and self.count == 1:
                    return call("find", query=f"ORBIT{self.case_index} active")
                return call("read", path="doc0.txt")
            paths = dict(
                patch="config.txt",
                position="data.txt",
                recall="a.txt",
                retry="status.txt",
                boundary="memo.txt",
                description="card.txt",
                finish="index.txt",
                drift="source.txt",
            )
            return call("read", path=paths[self.group])
        if self.group == "patch" and observed[-1].startswith("1\t"):
            lines = [line.split("\t", 1)[1] for line in observed[-1].splitlines() if "\t" in line]
            return call(
                "write", path="config.txt", content="\n".join(lines).replace("active=off", "active=on", 1)
            )
        if self.group == "position" and observed[-1].startswith("已暂存"):
            path = observed[-1].split()[1].split("，", 1)[0]
            return call("fetch", path=path, offset=0)
        if self.group == "recall":
            if len(observed) == 1:
                return call("read", path="b.txt")
            suffix = re.search(r"\bX[0-9]+\b", observed[-1])
            return Reply(value + "/" + (suffix.group() if suffix else "?"), [])
        if self.group == "finish" and len(observed) == 1:
            match = re.search(r"doc\d+\.txt", observed[-1])
            return call("read", path=match.group() if match else "missing.txt")
        if self.group in ("finish", "drift") and not observed[-1].startswith("已写入"):
            return call("write", path="done.txt" if self.group == "finish" else "out.txt", content=value)
        if self.group == "description":
            color = re.search(r"blue-\d+", observed[-1])
            return Reply(color.group() if color else "?", [])
        return Reply(value, [])
