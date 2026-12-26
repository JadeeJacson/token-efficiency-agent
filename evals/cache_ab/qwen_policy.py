"""Fixed provider request policy for Qwen Cloud PAYG, no network operations."""
from urllib.parse import urlsplit

MODEL="qwen3.8-flash"
HOSTS={"maas.qianwenaiapi.com","cn-beijing.maas.qianwenaiapi.com"}
TOLERANCE=10
OUTPUT_CHOICES=(2048,8192,12288)

def validate_output_cap(value):
    if type(value) is not int or value not in OUTPUT_CHOICES:raise ValueError("unsupported shared output cap")
    return value

def validate(model,endpoint,effort):
    if model==MODEL:
        u=urlsplit(endpoint)
        if u.hostname not in HOSTS or effort!="low":
            raise ValueError("Qwen3.8-flash requires Beijing MaaS and explicit low reasoning")
    elif effort not in (None,"default"):
        raise ValueError("Reasoning policy is not verified for this model")

def normalize_chat(request):
    """Convert only known text-chat protocol mismatches without changing tools or instructions.

    Qwen Chat supports system/user/assistant/tool, not developer. The benchmark
    uses plain text only. Never downgrade an explicitly strict tool or a forced
    tool selection, silently discard nontext content, or enable data storage.
    """
    out=dict(request)
    if "store" in out:
        if out["store"] is not False:raise ValueError("unsupported storage option")
        out.pop("store")
    if "messages" in out:
        if not isinstance(out["messages"],list):raise ValueError("invalid messages")
        messages=[]
        for i,m in enumerate(out["messages"]):
            if not isinstance(m,dict):raise ValueError("invalid message")
            row=dict(m)
            if row.get("role")=="developer":
                if i!=0:raise ValueError("nonleading developer role unsupported")
                row["role"]="system"
            if row.get("role") not in ("system","user","assistant","tool"):
                raise ValueError("unsupported message role")
            content=row.get("content")
            if isinstance(content,list):
                if not all(isinstance(p,dict) and set(p)=={"type","text"} and p["type"]=="text" and isinstance(p["text"],str) for p in content):
                    raise ValueError("nontext content unsupported by text benchmark")
                row["content"]="".join(p["text"] for p in content)
            messages.append(row)
        out["messages"]=messages
    if "tools" in out:
        if not isinstance(out["tools"],list):raise ValueError("invalid tools")
        tools=[]
        for t in out["tools"]:
            if not isinstance(t,dict) or t.get("type")!="function" or not isinstance(t.get("function"),dict):
                raise ValueError("unsupported tool type")
            tool=dict(t)
            func=dict(t["function"])
            if "strict" in func:
                if func["strict"] is not False:raise ValueError("unsupported strict tool definition")
                func.pop("strict")
            if func.get("name")=="search":
                raise ValueError("provider reserved tool name")
            tool["function"]=func
            tools.append(tool)
        out["tools"]=tools
    if out.get("tool_choice")=="required" or isinstance(out.get("tool_choice"),dict):
        raise ValueError("forced tool selection unsupported in thinking mode")
    return out


def verify_tool_history(messages):
    """Require one result for every pending assistant call before continuing."""
    pending=set()
    for m in messages:
        role=m["role"]
        if pending:
            if role!="tool" or m.get("tool_call_id") not in pending:
                raise ValueError("unmatched tool result")
            pending.remove(m["tool_call_id"])
        elif role=="tool":
            raise ValueError("unexpected tool result")
        if role=="assistant" and m.get("tool_calls"):
            ids=[t.get("id") for t in m["tool_calls"]]
            if any(not isinstance(x,str) or not x for x in ids) or len(set(ids))!=len(ids):
                raise ValueError("invalid assistant tool ids")
            pending=set(ids)
    if pending:raise ValueError("missing tool results")
    return True


def output_bound(kind,cap):
    return min(4096,cap) if kind=="session_title" else cap


def wire_request(request,model,endpoint,effort,output_cap=2048):
    """Normalize the billable thought+answer cap after the ledger reserves it.
    Provider documents up to 10 output-token variance: subtract 10 from the
    configured reservation and fail closed on the ledger's actual usage check.
    """
    validate(model,endpoint,effort)
    validate_output_cap(output_cap)
    if model!=MODEL:return dict(request)
    if request.get("model")!=model:raise ValueError("model changed before upstream")
    out=normalize_chat(request)
    if "messages" in out:verify_tool_history(out["messages"])
    bounds=[k for k in ("max_tokens","max_completion_tokens") if k in out]
    if len(bounds)!=1:raise ValueError("exactly one budget required")
    cap=out.pop(bounds[0])
    if __package__:
        from .accounting_ledger import classify
    else:
        from accounting_ledger import classify
    kind=classify(out) if out.get("messages") else "task"
    if type(cap) is not int or cap!=output_bound(kind,output_cap):raise ValueError("provider request must match the shared reserved completion bound")
    out.pop("thinking_budget",None)
    out.pop("thinking",None)
    for field in ("chat_template_kwargs","extra_body"):
        if field in out:
            value=out[field]
            if not isinstance(value,dict):raise ValueError("invalid nested settings")
            value={k:v for k,v in value.items() if k not in ("enable_thinking","reasoning_effort","thinking_budget","thinking","max_tokens","max_completion_tokens")}
            if value:out[field]=value
            else:out.pop(field)
    out.update(enable_thinking=True,reasoning_effort="low",max_completion_tokens=cap-TOLERANCE)
    return out

def audit_metadata(model,endpoint,effort,output_cap=2048):
    validate(model,endpoint,effort)
    validate_output_cap(output_cap)
    return {"reasoning_effort":"low","enable_thinking":True,"reserved_completion_tokens":output_cap,"title_reserved_tokens":output_bound("session_title",output_cap),
            "upstream_max_completion_tokens":output_cap-TOLERANCE,"provider_documented_variance":10,"chat_compatibility":"qwen-text-v1"} if model==MODEL else None
