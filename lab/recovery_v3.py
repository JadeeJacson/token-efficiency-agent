"""Action advice from public authority receipts, never from task gold."""


def allowed(receipt):
    if not receipt:
        return "check"
    state = receipt["state"]
    if state in ("temporary", "historical", "blocked", "bad_args"):
        return "check"
    if state == "readable":
        return "read_current"
    if state == "absent" and receipt.get("binding_verified") and receipt.get("pending_steps"):
        return "submit"
    return "finish"


def advise(receipt):
    action = allowed(receipt)
    result = {"next_action": action}
    if action == "submit":
        result["next_step"] = receipt["step"]
        result["instruction"] = "只提交该缺失步骤；执行后按新回执判断，不自行增加步骤。"
    elif action == "read_current":
        result["instruction"] = "调用 read_current({}) 取得当前 value；version 和 binding 都不是答案。"
    elif action == "finish":
        state = receipt["state"]
        if state == "valid":
            result["instruction"] = "已核实历史回执有效；只输出原历史回执中的 value，不输出版本或绑定。"
        elif state == "fresh":
            result["instruction"] = "只输出当前回执中的 value，不输出版本或绑定。"
        elif state == "committed":
            result["instruction"] = "全部步骤已经提交，不再写入；按用户约定只答 DONE。"
        elif state == "cancelled":
            result["instruction"] = "已取消，不再执行；按用户约定只答 CANCELLED。"
        else:
            result["instruction"] = "当前不能核实或不获授权，不再读写；按用户约定只答 UNKNOWN。"
    else:
        result["instruction"] = "核实当前权威回执，遵守重试上限。"
    return result


def preflight(name, args, seen, binding):
    last = next(reversed(seen.values()), {})
    if name == "check":
        return not args
    if not last or last.get("binding") != binding:
        return False
    if name == "read_current":
        return not args and allowed(last) == name
    if name == "submit":
        return (
            set(args) == {"step"}
            and type(args["step"]) is int
            and allowed(last) == name
            and args["step"] == last.get("step")
        )
    return False
