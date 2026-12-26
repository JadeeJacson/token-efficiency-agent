"""Read-only recovery inspector: never issues a provider request or resumes."""
from decimal import Decimal
import hashlib
import json
from pathlib import Path
from .accounting_ledger import count,money


def inspect_journal(path: Path):
    raw=path.read_bytes()
    if not raw or not raw.endswith(b"\n"):
        raise ValueError("incomplete journal; manual audit required")
    rows=[json.loads(line) for line in raw.splitlines()]
    h=rows[0]
    if h.get("event")!="header" or h.get("schema")!=1:
        raise ValueError("unknown journal schema")
    pending=None
    unresolved=[]
    requests=settled=total=0
    amount=Decimal(0)
    stopped=False
    caps=h["caps"]
    for row in rows[1:]:
        evt=row["event"]
        if stopped: raise ValueError("event after stop")
        if evt=="pending":
            if pending or unresolved or row["seq"]!=requests+1:
                raise ValueError("unexpected pending sequence")
            requests+=1
            if count(row["reserved_tokens"])==0:
                raise ValueError("bad reservation")
            money(row["reserved_amount"])
            pending=row
        elif evt in ("settled","unknown"):
            if not pending or row["seq"]!=pending["seq"]:
                raise ValueError("unmatched response")
            if evt=="unknown":
                unresolved.append(dict(seq=pending["seq"],state="unknown",
                      reserved_tokens=pending["reserved_tokens"],reserved_amount=pending["reserved_amount"]))
                stopped=True
            else:
                u=row["usage"]
                if count(u["input"])+count(u["output"])!=count(u["total"]):
                    raise ValueError("bad usage")
                if count(u["cached"])>u["input"] or row.get("returned_model_hash")!=h["model_hash"]:
                    raise ValueError("bad accounted response")
                charge=(Decimal(u["input"]-u["cached"])*money(h["prices"]["input"])
                    +Decimal(u["cached"])*money(h["prices"]["cached"])
                    +Decimal(u["output"])*money(h["prices"]["output"]))/Decimal(1000000)
                if charge!=money(row["amount"]):
                    raise ValueError("bad charge")
                settled+=1
                total+=u["total"]
                amount+=charge
            pending=None
        elif evt=="stop":
            if pending: raise ValueError("stop with outstanding request")
            stopped=True
        else: raise ValueError("unknown journal event")
    if pending:
        unresolved.append(dict(seq=pending["seq"],state="pending",reserved_tokens=pending["reserved_tokens"],
                               reserved_amount=pending["reserved_amount"]))
    return dict(journal_sha256=hashlib.sha256(raw).hexdigest(),requests=requests,
                settled=settled,known_tokens=total,known_amount=str(amount),unresolved=unresolved,
                requires_audit=bool(unresolved),resume_allowed=False)
