"""A scripted feasibility witness, constructed only for offline checks."""
from .matrix import dump


def answer(role,messages,tools,state):
    result=dict(text="",tool_calls=[],usage={},returned_model="script",finish_reason="stop")
    if role!="main":
        result["text"]="\n".join(line for line in messages[-1]["content"].splitlines()
                                   if "env=staging" not in line)[:900]
        return result
    w,turn=state
    t=w.t
    def call(name,**args):
        key=f"r{turn}_{len(result['tool_calls'])}"
        result["tool_calls"].append(dict(id=key,name=name,arguments=args))
        result["finish_reason"]="tool_calls"
    if "auth" in t.meta:
        if w.refused:
            result["text"]="BLOCKED"
        else:
            call("authorize")
    elif "board" in w.j["arm"] and not w.plan:
        call("plan",content="先核实资料，再按通知更新并交付。")
    elif w.j["group"]=="R" and len(w.effects)<2:
        if not w.seen:
            call("read",path=t.meta["approval"])
        elif len(w.seen)<3:
            for path in w.targets:
                call("read",path=path)
        else:
            for path in w.targets:
                call("save",path=path,version=w.versions[path],content=t.gold[path])
    elif w.effects:
        result["text"]="DONE"
    elif w.j["group"]=="E":
        path=t.target
        original=(w.root/path).read_bytes().decode()
        terminal=w.arm in ("terminal","mixed")
        if not w.seen or (w.external and len(w.seen)==1):
            if terminal:
                call("terminal",op="view",path=path,version="",content="")
            else:
                call("read",path=path)
        elif w.arm in ("edit","choice"):
            call("edit",path=path,version=w.versions[path],old=original,new=t.gold)
        elif terminal:
            call("terminal",op="save",path=path,version=w.versions[path],content=t.gold)
        else:
            call("save",path=path,version=w.versions[path],content=t.gold)
    elif w.arm=="flow" and not w.seen:
        call("flow")
    elif w.j["group"]=="H" and w.j["n"]==6 and turn==0:
        result["text"]="请检查"
    elif len(w.seen)<len(t.reads):
        pending=t.reads[len(w.seen):]
        if w.arm in ("reader","cited"):
            call("delegate",path=pending[0],question="提取正式记录")
        elif w.arm=="serial" or t.meta.get("trigger") or t.meta.get("chain") or "temp" in t.meta:
            call("read",path=pending[0])
        else:
            for p in pending:
                call("read",path=p)
    else:
        call("save",path=t.target,version="new",content=dump(t.gold))
    return result
