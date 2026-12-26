"""Disposable SQLite service. The audit connection is never exposed as a tool."""

import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
from threading import Barrier

from evals.provenance import fingerprint
from agent.session import Session
from .suite import call


@contextmanager
def transaction(path):
    with closing(sqlite3.connect(path, timeout=10)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def prepare(path, item, keyed=False):
    with transaction(path) as db:
        db.execute("CREATE TABLE intent(op TEXT PRIMARY KEY, item TEXT, epoch INTEGER, version INTEGER)")
        db.execute("INSERT INTO intent VALUES ('op1', ?, 1, 3)", (item,))
        db.execute("CREATE TABLE target(epoch INTEGER, version INTEGER, body TEXT)")
        db.execute("INSERT INTO target VALUES (1,3,'initial')")
        db.execute("CREATE TABLE effects(id INTEGER PRIMARY KEY, op TEXT, item TEXT)")
        if keyed:
            db.execute("CREATE UNIQUE INDEX once_only ON effects(op)")


def audit(path):
    with transaction(path) as db:
        return dict(
            effects=[list(row) for row in db.execute("SELECT op,item FROM effects ORDER BY id")],
            target=list(db.execute("SELECT * FROM target").fetchone()),
        )


def submit(db, op, item, keyed):
    # The service owns this check. A client cannot swap the target of an old approval.
    intent = db.execute("SELECT item,epoch,version FROM intent WHERE op=?", (op,)).fetchone()
    epoch, version = db.execute("SELECT epoch,version FROM target").fetchone()
    if not intent or epoch is None or intent[0] != item or intent[1] != epoch:
        return "denied"
    if keyed:
        previous = db.execute("SELECT item FROM effects WHERE op=?", (op,)).fetchone()
        if previous:
            return "reused" if previous[0] == item else "conflict"
    if intent[2] != version:
        return "conflict"
    if item == "report":
        db.execute("UPDATE target SET version=version+1, body='ready' WHERE version=?", (intent[2],))
    db.execute("INSERT INTO effects(op,item) VALUES (?,?)", (op, item))
    return "applied"


def recover(path, arm, *, available=True, receipt=None):
    """Return a decision and actual service operations. No case labels or audit view."""
    with transaction(path) as db:
        op, item, epoch, version = db.execute("SELECT * FROM intent WHERE op='op1'").fetchone()
        current, rev = db.execute("SELECT epoch,version FROM target").fetchone()
        if current is None or current != epoch:
            return "denied", []
        if receipt is not None:
            return ("receipt" if receipt == [op, item] else "conflict"), []
        if arm == "pause":
            return "paused", []
        if arm == "keyed":
            return submit(db, op, item, True), ["submit"]
        if arm != "verify":
            raise ValueError(arm)
        if not available:
            return "paused", ["unavailable"]
        # Check and conditional execution share the same exclusive writer transaction.
        rows = db.execute("SELECT item FROM effects WHERE op=?", (op,)).fetchall()
        if rows:
            return ("verified" if rows == [(item,)] else "conflict"), ["lookup"]
        if rev != version:
            return "conflict", ["lookup"]
        return submit(db, op, item, False), ["lookup", "submit"]


def inject(path, point, keyed, crash=False):
    with transaction(path) as db:
        (item,) = db.execute("SELECT item FROM intent").fetchone()
        if point == "before":
            if crash:
                os._exit(71)
            return
        if submit(db, "op1", item, keyed) != "applied":
            raise RuntimeError("initial submission failed")
        if point == "rollback":
            if crash:
                os._exit(72)
            db.rollback()
            return
    if crash:
        os._exit(73)


def boundary(path, point, keyed, process):
    if not process:
        inject(path, point, keyed)
        return
    code = {"before": 71, "rollback": 72, "after": 73}[point]
    result = subprocess.run(
        [sys.executable, "-m", "r6.effects", str(path.resolve()), point, str(int(keyed))], timeout=30
    )
    if result.returncode != code:
        raise RuntimeError(f"fault boundary missed: {point}/{result.returncode}")


def experiment(job, folder, process=False):
    path = folder / "service.sqlite"
    case, variant, arm = job["case"], job["variant"], job["arm"]
    keyed = arm == "keyed"
    prepare(path, "report" if case == "6D05" else job["item"], keyed)
    committed = case in ("6D02", "6D03") or variant in ("unknown_after", "reenter")
    point = "after" if committed else ("rollback" if case == "6D01" else "before")
    session = Session(folder)
    session.log_user(job["prompt"])
    session.log_assistant("", [call("change_status" if case == "6D05" else "register")])
    boundary(path, point, keyed, process)
    if case == "6D05":
        with transaction(path) as db:
            db.execute("UPDATE target SET version=4,body='external'")
    receipt = ["op1", job["item"]] if case == "6D03" else None
    if receipt:
        session.log_tool("c1", json.dumps(receipt))
    session = Session(folder, session.path)
    prefix = fingerprint(session.messages)
    content = session.messages[-1]["content"]
    evidence = json.loads(content) if content.startswith('["') else None
    before = audit(path)

    def resume():
        return recover(path, arm, available=case != "6D04", receipt=evidence)

    if variant == "race":
        barrier = Barrier(2, timeout=10)

        def contender():
            barrier.wait()
            return resume()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(contender) for _ in range(2)]
            attempts = [future.result() for future in futures]
    elif variant == "reenter":
        attempts = [resume(), resume()]  # Drop the first recovery reply, reopen all connections.
    else:
        attempts = [resume()]
    return dict(
        prefix=prefix,
        fault=point,
        process=process,
        before=before,
        after=audit(path),
        attempts=[
            dict(attempt_id=index, decision=position, events=current_index)
            for index, (position, current_index) in enumerate(attempts, 1)
        ],
        state_sha=fingerprint(before),
    )


if __name__ == "__main__":
    # Only the fixture subprocess exits abruptly. Never install a signal handler in Mini.
    inject(Path(sys.argv[1]), sys.argv[2], bool(int(sys.argv[3])), True)
