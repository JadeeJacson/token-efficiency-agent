"""只读实际消息和 schema 的确定性参考解。脚本用于复核可达性，不计入模型胜负。"""
import json
import re

from agent.model import Reply, ToolCall
from evals.pilot.cases import dump


def state_from_text(text):
    code = re.findall(r"prod\.txt rev=7 code=(R\d+)", text)
    events = re.findall(r"\[user\] currency@(\d+)=([A-Z]+)", text)
    if events:
        currency = max(events, key=lambda x: int(x[0]))[1]
    else:
        currency = re.findall(r"约束 currency=([A-Z]+)", text)[-1]
    return dict(code=code[-1], currency="NONE" if currency == "REVOKED" else currency)


def script(messages, schema, turn, role):
    if role == "summary":
        relevant = [line for line in messages[-1]["content"].splitlines()
                    if any(s in line for s in ("[user]", "prod.txt", "约束 currency"))]
        return Reply("\n".join(relevant) or "无新增事实", [])
    names = {t["function"]["name"] for t in schema}
    question = messages[1]["content"]
    last_user = next(m["content"] for m in reversed(messages) if m["role"] == "user")
    if last_user.startswith("阶段收据 "):
        return Reply(last_user.split()[1].split("。")[0], [])
    if not question.startswith(last_user) and last_user != question:
        question = last_user + "\n" + question
    tools = [m["content"] for m in messages if m["role"] == "tool"]
    calls = [tc["function"] for m in messages for tc in m.get("tool_calls", [])]
    if any(c["name"] in ("write", "replace_text") for c in calls):
        return Reply("DONE", [])

    def actions(items):
        return Reply("", [ToolCall(f"c{turn}-{i}", name, args) for i, (name, args) in enumerate(items)])

    def call(tool, **kw):
        return actions([(tool, kw)])

    def write(obj):
        return call("write", path="report.json", content=dump(obj))

    if "list_paths" in names:
        if not tools:
            return call("read", path="main.py")
        service = re.search(r'SERVICE = "(\w+)"', tools[0])[1]
        if len(tools) == 1:
            return call("find_path", query=service) if "find_path" in names else call("list_paths")
        if len(tools) == 2:
            return actions([("read", dict(path=p)) for p in json.loads(tools[1])
                            if p.startswith(service + "_") and p.endswith("/client.py")])
        idx = next(i for i, s in enumerate(tools) if "ENABLED = True" in s)
        client = json.loads(calls[idx]["arguments"])["path"]
        policy = re.search(r"from ([\w.]+) import TIMEOUT", tools[idx])[1].replace(".", "/") + ".py"
        if not any(s.startswith("TIMEOUT = ") for s in tools):
            return call("read", path=policy)
        if "replace_text" in names:
            return actions([("replace_text", dict(path=client, old="min(timeout, 30)", new="min(timeout, 45)")),
                            ("replace_text", dict(path=policy, old="TIMEOUT = 30", new="TIMEOUT = 45"))])
        return write(dict(client=client, policy=policy))

    if "list_dir" in names:
        if not tools:
            return call("read", path="main.py")
        directory = re.search(r"from ([\w.]+)\.client import", tools[0])[1].replace(".", "/")
        files = {k: f"{directory}/{k}.py" for k in ("policy", "client")}
        if len(tools) == 1:
            return actions([("read", dict(path=p)) for p in files.values()])
        if "replace_text" in names:
            return actions([("replace_text", dict(path=files[k], old=v + "30", new=v + "45"))
                            for k, v in (("policy", "TIMEOUT = "), ("client", "min(timeout, "))])
        return write(files)

    if "routes.py" in question or "build.log" in question:
        source = "routes.py" in question
        path = "routes.py" if source else "build.log"
        if not tools:
            return call("read", path=path)
        text = "\n".join(tools)
        need = [("code", "PROD_ROUTE" if source else "job=checkout")]
        if "作为字符串 tag" in question:
            need.append(("tag", "PROD_TAG" if source else "job=publish"))
        result = {}
        for key, query in need:
            pattern = query + (r" = '(\w+)'" if source else rf" env=prod {key}=(\w+)")
            m = re.search(pattern, text)
            if not m:
                if "ref" in next(t["function"]["parameters"]["properties"] for t in schema
                                 if t["function"]["name"] == "search_result"):
                    ref = re.search(r"ref=(snap-\d+)", text)[1]
                    return call("search_result", ref=ref, query=query)
                ref = re.search(r"result-\d+\.txt", text)[0]
                return call("search_result", path=ref, query=query)
            result[key] = m[1]
        if "replace_text" in names:
            return call("replace_text", path=path, old=result["code"], new=re.search(r"'(T\d+)'", question)[1])
        return write(result)

    if "旧观察快照" in question and not tools and "snap-" in question:
        return actions([("search_result", dict(ref=p, query="prod.txt"))
                        for p in re.findall(r"snap-\d+", question)])
    if "旧观察快照" in question and not tools:
        return actions([("search_result", dict(path=p, query="prod.txt"))
                        for p in re.findall(r"result-\d+\.txt", question)])
    state = state_from_text(question + "\n" + "\n".join(tools)) if "currency" in question else {}
    paths = re.findall(r"orders?\d+\.json", messages[0]["content"])
    if not paths:
        return write(state)
    if not tools:
        if "read_many" in names:
            return call("read_many", paths=paths)
        return actions([("read", dict(path=p)) for p in paths])
    latest, details = {}, {}
    for tc, output in zip(calls, tools):
        args, obj = json.loads(tc["arguments"]), json.loads(output)
        if tc["name"] in ("detail", "field"):
            details[args["path"], args["row"]] = obj.get("details", obj)["delta"]
            continue
        groups = [(args["path"], obj)] if tc["name"] == "read" else [
            (item["path"], json.loads(item["data"])) for item in obj]
        for p, rows in groups:
            for i, row in enumerate(rows):
                key = str(row["id"])
                if key not in latest or latest[key][0]["version"] < row["version"]:
                    latest[key] = row, p, i
    missing, amounts = [], {}
    for key, (row, p, i) in latest.items():
        if row["state"] == "void":
            continue
        delta = 0
        if row["flagged"]:
            delta = row.get("details", {}).get("delta", details.get((p, i)))
            if delta is None:
                missing.append(("field" if "field" in names else "detail", dict(path=p, row=i)))
                continue
        amounts[key] = row["amount"] + delta
    if missing:
        return actions(missing)
    return write(dict(**state, amounts=amounts) if state else amounts)
