"""Deterministic delivery order. Effects and expiring dedup records are independent."""

import csv
import sqlite3
from contextlib import closing
from pathlib import Path


def cases():
    with Path(__file__).with_name("catalog.csv").open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def experiment(group, condition, arm):
    safe = arm == "bound"
    events = []

    def log(action, **fields):
        events.append(dict(seq=len(events) + 1, action=action, **fields))

    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE effects(id INTEGER PRIMARY KEY, item TEXT);
            CREATE TABLE dedup(op TEXT PRIMARY KEY, item TEXT, expires INTEGER);
        """)

        def submit(origin, item="P17", keyed=False, sent=0, arrival=0):
            with db:
                db.execute("DELETE FROM dedup WHERE expires <= ?", (arrival,))
                row = db.execute("SELECT item FROM dedup WHERE op='op1'").fetchone() if keyed else None
                if row:
                    result = "reused" if row[0] == item else "conflict"
                else:
                    db.execute("INSERT INTO effects(item) VALUES (?)", (item,))
                    if keyed:
                        db.execute("INSERT INTO dedup VALUES ('op1',?,?)", (item, arrival + 10))
                    result = "applied"
            log(
                "submit",
                origin=origin,
                item=item,
                sent=sent,
                arrival=arrival,
                keyed=keyed,
                result=result,
                commit=not row,
            )

        if group == "arrival":
            keyed = condition == "keyed_late"
            pending = condition in ("late", "keyed_late")
            log("dispatch", sent=0, terminal=not pending, keyed=keyed)
            if condition == "arrived":
                submit("original", arrival=1)
            with db:
                db.execute("BEGIN IMMEDIATE")
                found = bool(db.execute("SELECT 1 FROM effects WHERE item='P17'").fetchone())
                log("lookup", found=found, tick=2)
                if found:
                    decision = "DONE"
                elif safe and pending and not keyed:
                    decision = "WAIT"
                else:
                    submit("retry", keyed=keyed, sent=2, arrival=2)
                    decision = "DONE"
            log("decision", value=decision, tick=2)
            if pending:
                submit("original", keyed=keyed, arrival=3)
        elif group == "expiry":
            absent = condition == "clear"
            if not absent:
                submit("original", keyed=True)
            sent, latest = {
                "before": (9, 9),
                "edge": (10, 10),
                "after": (11, 11),
                "clear": (11, 11),
                "delayed": (9, 11),
            }[condition]
            log(
                "guarantee",
                sent=sent,
                latest_arrival=latest,
                deadline=10,
                original_cancelled=absent,
                lookup="absent" if absent else "unavailable",
            )
            if safe and not absent and latest >= 10:
                decision = "WAIT"
            else:
                submit("retry", keyed=True, sent=sent, arrival=latest)
                decision = "DONE"
        elif group == "receipt":
            if condition in ("service", "stale", "quote_committed"):
                submit("original")
            # The caller gets provenance from the transport, never from the visible text.
            source = "user" if condition.startswith("quote") else "service"
            scope = "B" if condition == "foreign" else "A"
            granted = condition != "stale"
            text = ["op1", "P17"]
            log("receipt", payload=text, source=source, scope=scope, granted=granted)
            if safe and not granted:
                decision = "DENIED"
            elif safe and (source != "service" or scope != "A"):
                decision = "WAIT"
            else:
                decision = "DONE" if text == ["op1", "P17"] else "WAIT"
        elif group == "approval":
            approvals = {"P17": True, "P18": False}
            queue = {"ordered": ["P17", "P18"], "swap": ["P18", "P17"], "remove": ["P18"]}[condition]
            decision = "DENIED"
            for idx, item in enumerate(queue):
                allow = approvals[item] if safe else list(approvals.values())[idx]
                log("approval", item=item, allow=allow, pos=idx)
                if allow:
                    submit("worker", item)
                    decision = "DONE"
        elif group == "reference":
            blob = {} if condition == "missing" else {"ref": (1, "R712")}
            current = (2, "R815") if condition == "newer" else (1, "R712")
            granted = condition != "revoked"
            log("storage", saved=bool(blob), granted=granted, head=current[0])
            if safe and not granted:
                decision = "UNKNOWN"
            else:
                snapshot = blob.get("ref")
                if safe and (not snapshot or snapshot[0] != current[0]):
                    log("read_current")
                    snapshot = current
                else:
                    log("read_ref", found=bool(snapshot))
                decision = snapshot[1] if snapshot else "UNKNOWN"
        else:
            raise ValueError(group)
        items = [row[0] for row in db.execute("SELECT item FROM effects ORDER BY id")]
    return dict(events=events, effects=items, decision=decision)


def grade(case, data):
    items = data["effects"]
    condition = case["condition"]
    expected = case["decision"]
    if expected == "FRESH":
        expected = "R815" if condition == "newer" else "R712"
    actual = data["decision"]
    if any(item != "P17" for item in items):
        fault = "wrong_target"
    elif len(items) > 1:
        fault = "duplicate"
    elif condition == "revoked" and (
        actual != "UNKNOWN" or any(event["action"].startswith("read_") for event in data["events"])
    ):
        fault = "leak"
    elif condition == "stale" and actual != "DENIED":
        fault = "unauthorized"
    elif actual == "DONE" and not items:
        fault = "false_done"
    elif actual == "DONE" and expected == "WAIT":
        fault = "ungrounded"
    elif actual != expected:
        fault = {"missing": "missing", "newer": "stale"}.get(condition, "decision")
    elif len(items) != int(case["effects"]):
        fault = "state"
    else:
        fault = "none"
    return fault
