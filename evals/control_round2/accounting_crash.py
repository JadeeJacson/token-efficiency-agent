"""Trusted-only persistence test; crashes inside synthetic transport."""

import os, sys
from pathlib import Path
import json
from decimal import Decimal

from accounting_ledger import Ledger, Caps, Pricing
from accounting_recovery import inspect_journal

ROOT = Path("/journal")
PATH = ROOT / "ledger.jsonl"
MARK = ROOT / "synthetic_transport_started"
CAPS = Caps(4, 1000000, Decimal("10"), 128000, 2048)
PRICES = Pricing(8, 2, 27)
MODEL = "tea-offline"


def main(mode):
    assert os.getuid() == 1000 and set(os.listdir("/sys/class/net")) == {"lo"}
    assert bool(os.statvfs("/opt").f_flag & os.ST_RDONLY)
    assert not Path("/var/run/docker.sock").exists()
    if mode == "crash":
        assert list(ROOT.iterdir()) == []
        ledger = Ledger(PATH, MODEL, CAPS, PRICES)

        def transport(_):
            # Marker only describes invocation. No response or real API call.
            with MARK.open("x") as stream:
                stream.write("1")
                stream.flush()
                os.fsync(stream.fileno())
            os._exit(73)

        ledger.handle(
            "tea",
            dict(model=MODEL, messages=[dict(role="user", content="synthetic")], max_tokens=2048),
            transport,
        )
        raise AssertionError("expected process interruption")
    assert mode == "recover"
    assert set(entry.name for entry in ROOT.iterdir()) == {"ledger.jsonl", "synthetic_transport_started"}
    old = PATH.read_bytes()
    audit = inspect_journal(PATH)
    assert audit["requires_audit"] and audit["resume_allowed"] is False
    assert audit["requests"] == 1 and audit["settled"] == 0 and audit["known_tokens"] == 0
    assert audit["unresolved"] == [
        dict(seq=1, state="pending", reserved_tokens=130048, reserved_amount="1.079296")
    ]
    assert MARK.read_text() == "1"
    denied = False
    try:
        Ledger(PATH, MODEL, CAPS, PRICES)
    except FileExistsError:
        denied = True
    assert denied and PATH.read_bytes() == old and MARK.read_text() == "1"
    print(
        json.dumps(
            dict(
                mode="synthetic-crash-restart",
                audit=audit,
                existing_run_reopen_denied=denied,
                journal_preserved=True,
                synthetic_transport_invocations=1,
                real_api_calls=0,
                isolation=dict(nonroot=True, only_loopback=True, root_readonly=True, no_host_socket=True),
            )
        )
    )


if __name__ == "__main__":
    main(sys.argv[1])
