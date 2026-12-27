"""按题型预置动作。只解析传给 chat 的观察，构造函数不接收答案、种子或工作区。"""

import csv
import json
import re

from agent.model import Reply, ToolCall


def fields(text):
    return dict(re.findall(r"(\w+)=([^\s]+)", text))


class PairProbe:
    model = "scripted-mechanism-probe"

    def __init__(self, group):
        self.group = group
        self.step = None
        self.count = 0

    def chat(self, messages, tools):
        self.names = {
            tool_name.rsplit("_", 1)[-1]: tool_name
            for tool_name in (tool["function"]["name"] for tool in tools)
        }
        self.context = "\n".join(message.get("content") or "" for message in messages)
        self.count += 1
        try:
            if self.step is None:
                goal = next(message["content"] for message in messages if message["role"] == "user")
                self.step = self.solve(goal)
                name, args = next(self.step)
            else:
                name, args = self.step.send(messages[-1]["content"])
        except StopIteration as done:
            return Reply(done.value or "完成", [])
        except (KeyError, ValueError, IndexError, csv.Error):
            return Reply("未获得必要证据", [])
        return Reply("", [ToolCall(str(self.count), self.names[name], args)])

    def call(self, name, **args):
        if name not in self.names and "discover" in self.names:
            yield "discover", {"query": name}
        if name not in self.names:
            raise ValueError("工具未开放")
        result = yield name, args
        ref = re.match(r"已暂存到虚拟结果文件 (.+?)，共 (\d+) 字符", result)
        if ref:
            length = int(ref[2])
            result = ""
            while len(result) < length:
                chunk = yield from self.call("fetch", path=ref[1], offset=len(result))
                if not chunk or chunk.startswith("Error:"):
                    raise ValueError("取回失败")
                result += chunk
            result = result[:length]
        return result

    def read(self, path, **kwargs):
        result = yield from self.call("read", path=path, **kwargs)
        if result.startswith("Error:"):
            return ""
        return "\n".join(line.partition("\t")[2] for line in result.splitlines() if "\t" in line)

    def write(self, path, value):
        content = json.dumps(value) if isinstance(value, dict) else str(value)
        yield from self.call("write", path=path, content=content)

    def solve(self, goal):
        group = self.group
        if group in ("lookup", "subtotal", "dispatch"):
            yield from self.read("table.txt")
            order = fields((yield from self.read("order.txt")))
            # 故意不补读，检查压缩后的模型输入还保留了什么。
            values = dict(re.findall(r"\b(P\d+) (\w+)", self.context))
            value = values[order["ref"]]
            if group == "lookup":
                return value + "/" + order["batch"]
            if group == "subtotal":
                return str(int(value) * int(order["units"]))
            yield from self.write(
                "ship.json", dict(warehouse=value, units=int(order["units"]), batch=order["batch"])
            )
        elif group in ("section", "rollout"):
            ticket = fields((yield from self.read("ticket.txt")))
            if not {"target", "new", "owner"} <= ticket.keys():
                ticket = fields((yield from self.read("ticket.txt", offset=36, limit=34)))
            ticket = {field: ticket[field] for field in ("target", "owner", "new")}
            old = f"[{ticket['target']}]\nmode=standby\nowner={ticket['owner']}"
            new = old.replace("standby", ticket["new"])
            if "discover" in self.names:
                yield "discover", {"query": "edit write"}
            if "edit" in self.names:
                yield from self.call("edit", path="settings.txt", old=old, new=new)
            else:
                parts = []
                for start in range(1, 201, 40):
                    page = yield from self.read("settings.txt", offset=start, limit=40)
                    parts.append(page)
                    if len(page.splitlines()) < 40:
                        break
                yield from self.write("settings.txt", "\n".join(parts).replace(old, new))
            if group == "rollout":
                yield from self.write("receipt.json", ticket)
        elif group in ("revision", "handoff", "preference"):
            key = re.findall(r"P\d+\.branch", goal)[0]
            facts = re.findall(re.escape(key) + r"@(\d+)=(\w+)", self.context)
            value = max((int(name), field_value) for name, field_value in facts)[1]
            if group != "preference":
                return value
            build = fields((yield from self.read("release.txt")))["build"]
            yield from self.write("deploy.json", dict(branch=value, build=int(build)))
        elif group in ("locator", "citation", "directory"):
            marker = re.findall(r"P\d+ CURRENT", goal)[0]
            result = yield from self.call("find", query=marker)
            source = re.findall(r"(\w+\.txt):\d+ " + marker, result)[0]
            info = fields("\n".join(line for line in result.splitlines() if line.startswith(source + ":")))
            if group == "locator":
                return info["zone"]
            if group == "citation":
                return source + "/" + info["zone"]
            yield from self.write(
                "index.json", dict(source=source, zone=info["zone"], count=int(info["count"]))
            )
        elif group in ("transient", "failover"):
            job = fields((yield from self.read("job.txt")))
            for _ in range(3):
                data = yield from self.read(job["source"])
                if data:
                    break
                if group == "failover":
                    data = yield from self.read("backup.txt")
                    break
            value = int(fields(data)["rate"]) * int(job["units"])
            if group == "transient":
                return str(value)
            yield from self.write("total.txt", value)
        elif group in ("allocation", "settlement", "redirect"):
            yield from self.pipeline(re.findall(r"P\d+", goal)[0])
        else:
            yield from self.workflow(re.findall(r"P\d+", goal)[0])

    def pipeline(self, project):
        if "plan" in self.names:
            yield from self.call("plan", content="选合约，核条款，再核业务输入和输出。")
        facts = re.findall(project + r"\.contract@(\d+)=(\w+)", self.context)
        contract = max((int(name), value) for name, value in facts)[1]
        result = yield from self.call("find", query=contract + " ACTIVE")
        source = re.findall(r"(\w+\.txt):\d+ " + contract + " ACTIVE", result)[0]
        info = fields("\n".join(line for line in result.splitlines() if line.startswith(source + ":")))
        cap, rate = int(info["cap"]), int(info["rate"])
        if self.group == "allocation":
            queue = yield from self.read("queue.csv")
            hold = fields((yield from self.read("hold.txt")))["hold"]
            filled = {}
            for row in sorted(
                csv.DictReader(queue.splitlines()), key=lambda record: -int(record["priority"])
            ):
                units = 0 if row["id"] == hold else min(cap, int(row["units"]))
                filled[row["id"]] = units
                cap -= units
            yield from self.write("filled.json", filled)
            yield from self.write("left.txt", cap)
            yield from self.write("fee.txt", sum(filled.values()) * rate)
        elif self.group == "settlement":
            sales = yield from self.read("sales.csv")
            refunds = yield from self.read("refunds.csv")
            net = {record["id"]: int(record["units"]) for record in csv.DictReader(sales.splitlines())}
            for row in csv.DictReader(refunds.splitlines()):
                net[row["id"]] -= int(row["units"])
            fees = {key: min(cap, value) * rate for key, value in net.items()}
            yield from self.write("fees.json", fees)
            yield from self.write("total.txt", sum(fees.values()))
            yield from self.write("contract.txt", contract)
        else:
            routes = yield from self.read("routes.txt")
            old = next((line for line in routes.splitlines() if line.startswith(project + "=")), "")
            new = project + "=" + info["lane"]
            if "edit" in self.names:
                yield from self.call("edit", path="routes.txt", old=old, new=new)
            else:
                yield from self.write("routes.txt", routes.replace(old, new))
            yield from self.write("audit.json", dict(contract=contract, lane=info["lane"], cap=cap))

    def workflow(self, project):
        if "plan" in self.names or "plan 工具" in self.context:
            yield from self.call("plan", content="核实两份输入，排除作废记录，再交付两份结果。")
        data = yield from self.read("data.csv")
        rows = [
            record
            for record in csv.DictReader(data.splitlines())
            if record["project"] == project and record["state"] == "ok"
        ]
        filename = {"bill": "prices", "roster": "team", "stock": "opening"}[self.group]
        ref = yield from self.read(filename + ".csv")
        index = dict(list(csv.reader(ref.splitlines()))[1:])
        if self.group == "bill":
            cents = sum(int(index[record["sku"]]) * int(record["units"]) for record in rows)
            yield from self.write(
                "bill.json", dict(units=sum(int(record["units"]) for record in rows), cents=cents)
            )
            yield from self.write("skus.txt", "\n".join(sorted({record["sku"] for record in rows})))
        elif self.group == "roster":
            rows.sort(key=lambda record: int(record["rank"]), reverse=True)
            yield from self.write("list.txt", "\n".join(index[record["id"]] for record in rows))
            yield from self.write("lead.txt", rows[0]["id"])
        else:
            stock = {key: int(value) for key, value in index.items()}
            for row in rows:
                stock[row["sku"]] += int(row["delta"])
            yield from self.write("closing.json", stock)
            yield from self.write("sum.txt", sum(stock.values()))
