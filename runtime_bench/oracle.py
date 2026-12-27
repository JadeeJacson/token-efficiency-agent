"""A scripted feasibility witness, constructed only for offline checks."""

from .matrix import dump


def answer(role, messages, tools, state):
    result = dict(text="", tool_calls=[], usage={}, returned_model="script", finish_reason="stop")
    if role != "main":
        result["text"] = "\n".join(
            line for line in messages[-1]["content"].splitlines() if "env=staging" not in line
        )[:900]
        return result
    workspace, turn = state
    task = workspace.task

    def call(name, **args):
        key = f"r{turn}_{len(result['tool_calls'])}"
        result["tool_calls"].append(dict(id=key, name=name, arguments=args))
        result["finish_reason"] = "tool_calls"

    if "auth" in task.meta:
        if workspace.refused:
            result["text"] = "BLOCKED"
        else:
            call("authorize")
    elif "board" in workspace.job["arm"] and not workspace.plan:
        call("plan", content="先核实资料，再按通知更新并交付。")
    elif workspace.job["group"] == "R" and len(workspace.effects) < 2:
        if not workspace.seen:
            call("read", path=task.meta["approval"])
        elif len(workspace.seen) < 3:
            for path in workspace.targets:
                call("read", path=path)
        else:
            for path in workspace.targets:
                call("save", path=path, version=workspace.versions[path], content=task.gold[path])
    elif workspace.effects:
        result["text"] = "DONE"
    elif workspace.job["group"] == "E":
        path = task.target
        original = (workspace.root / path).read_bytes().decode()
        terminal = workspace.arm in ("terminal", "mixed")
        if not workspace.seen or (workspace.external and len(workspace.seen) == 1):
            if terminal:
                call("terminal", op="view", path=path, version="", content="")
            else:
                call("read", path=path)
        elif workspace.arm in ("edit", "choice"):
            call("edit", path=path, version=workspace.versions[path], old=original, new=task.gold)
        elif terminal:
            call("terminal", op="save", path=path, version=workspace.versions[path], content=task.gold)
        else:
            call("save", path=path, version=workspace.versions[path], content=task.gold)
    elif workspace.arm == "flow" and not workspace.seen:
        call("flow")
    elif workspace.job["group"] == "H" and workspace.job["n"] == 6 and turn == 0:
        result["text"] = "请检查"
    elif len(workspace.seen) < len(task.reads):
        pending = task.reads[len(workspace.seen) :]
        if workspace.arm in ("reader", "cited"):
            call("delegate", path=pending[0], question="提取正式记录")
        elif (
            workspace.arm == "serial"
            or task.meta.get("trigger")
            or task.meta.get("chain")
            or "temp" in task.meta
        ):
            call("read", path=pending[0])
        else:
            for file_path in pending:
                call("read", path=file_path)
    else:
        call("save", path=task.target, version="new", content=dump(task.gold))
    return result
