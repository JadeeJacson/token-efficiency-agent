"""Read-only recovery inspector: never issues a provider request or resumes."""

from decimal import Decimal
import hashlib
import json
from pathlib import Path
from .accounting_ledger import count, money


def inspect_journal(path: Path):
    raw = path.read_bytes()
    if not raw or not raw.endswith(b"\n"):
        raise ValueError("incomplete journal; manual audit required")
    rows = [json.loads(line) for line in raw.splitlines()]
    header = rows[0]
    if header.get("event") != "header" or header.get("schema") != 1:
        raise ValueError("unknown journal schema")
    pending = None
    unresolved = []
    requests = settled = total = 0
    amount = Decimal(0)
    stopped = False
    caps = header["caps"]
    for row in rows[1:]:
        evt = row["event"]
        if stopped:
            raise ValueError("event after stop")
        if evt == "pending":
            if pending or unresolved or row["seq"] != requests + 1:
                raise ValueError("unexpected pending sequence")
            requests += 1
            if count(row["reserved_tokens"]) == 0:
                raise ValueError("bad reservation")
            money(row["reserved_amount"])
            pending = row
        elif evt in ("settled", "unknown"):
            if not pending or row["seq"] != pending["seq"]:
                raise ValueError("unmatched response")
            if evt == "unknown":
                unresolved.append(
                    dict(
                        seq=pending["seq"],
                        state="unknown",
                        reserved_tokens=pending["reserved_tokens"],
                        reserved_amount=pending["reserved_amount"],
                    )
                )
                stopped = True
            else:
                usage = row["usage"]
                if count(usage["input"]) + count(usage["output"]) != count(usage["total"]):
                    raise ValueError("bad usage")
                if (
                    count(usage["cached"]) > usage["input"]
                    or row.get("returned_model_hash") != header["model_hash"]
                ):
                    raise ValueError("bad accounted response")
                charge = (
                    Decimal(usage["input"] - usage["cached"]) * money(header["prices"]["input"])
                    + Decimal(usage["cached"]) * money(header["prices"]["cached"])
                    + Decimal(usage["output"]) * money(header["prices"]["output"])
                ) / Decimal(1000000)
                if charge != money(row["amount"]):
                    raise ValueError("bad charge")
                settled += 1
                total += usage["total"]
                amount += charge
            pending = None
        elif evt == "stop":
            if pending:
                raise ValueError("stop with outstanding request")
            stopped = True
        else:
            raise ValueError("unknown journal event")
    if pending:
        unresolved.append(
            dict(
                seq=pending["seq"],
                state="pending",
                reserved_tokens=pending["reserved_tokens"],
                reserved_amount=pending["reserved_amount"],
            )
        )
    return dict(
        journal_sha256=hashlib.sha256(raw).hexdigest(),
        requests=requests,
        settled=settled,
        known_tokens=total,
        known_amount=str(amount),
        unresolved=unresolved,
        requires_audit=bool(unresolved),
        resume_allowed=False,
    )
