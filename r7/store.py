"""One disposable local authority. All writes serialized by SQLite, with no body in receipts."""

import re
import sqlite3
from contextlib import contextmanager, closing
from evals.provenance import fingerprint


@contextmanager
def transaction(path):
    with closing(sqlite3.connect(path, timeout=10)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db


def parse(record):
    target, body = record.split("=", 1)
    name, version = target.split("@")
    scope, key = name.split(".", 1)
    return scope, key, int(version), body


class Store:
    def __init__(self, path):
        self.path = path
        self.cache = {}
        self.reads = []
        self.enabled = True
        self.now = -60
        with transaction(path) as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS heads(scope,k,v,state,expires,PRIMARY KEY(scope,k));
            CREATE TABLE IF NOT EXISTS bodies(scope,k,v,value,PRIMARY KEY(scope,k));
            CREATE TABLE IF NOT EXISTS ops(scope,op,digest,k,v,status,PRIMARY KEY(scope,op));
            CREATE TABLE IF NOT EXISTS grants(reader,scope,k,PRIMARY KEY(reader,scope,k));
            """)

    def put(self, scope, key, version, value, *, op=None, expires=None, pending=False, actor="owner"):
        if actor != "owner":
            return "denied"
        if pending and value != "-":
            raise ValueError("only a revoke may be pending")
        op = op or f"{key}@{version}"
        digest = fingerprint([key, version, value, expires])
        with transaction(self.path) as db:
            old = db.execute("SELECT digest,status FROM ops WHERE scope=? AND op=?", (scope, op)).fetchone()
            if old:
                return old[1] if old[0] == digest else "conflict"
            row = db.execute("SELECT v FROM heads WHERE scope=? AND k=?", (scope, key)).fetchone()
            if row and version <= row[0]:
                return "stale"
            state = "revoking" if pending else ("revoked" if value == "-" else "active")
            db.execute(
                "INSERT OR REPLACE INTO heads VALUES(?,?,?,?,?)", (scope, key, version, state, expires)
            )
            self.cache.pop((scope, key), None)
            if not pending:
                db.execute("DELETE FROM bodies WHERE scope=? AND k=?", (scope, key))
                if value != "-":
                    db.execute("INSERT INTO bodies VALUES(?,?,?,?)", (scope, key, version, value))
            status = "pending" if pending else "committed"
            db.execute("INSERT INTO ops VALUES(?,?,?,?,?,?)", (scope, op, digest, key, version, status))
        return status

    def recover(self):
        with transaction(self.path) as db:
            for scope, op, key, value in db.execute(
                "SELECT scope,op,k,v FROM ops WHERE status='pending'"
            ).fetchall():
                changed = db.execute(
                    "UPDATE heads SET state='revoked' WHERE scope=? AND k=? AND v=? AND state='revoking'",
                    (scope, key, value),
                ).rowcount
                if changed:
                    db.execute("DELETE FROM bodies WHERE scope=? AND k=? AND v<=?", (scope, key, value))
                    self.cache.pop((scope, key), None)
                db.execute(
                    "UPDATE ops SET status=? WHERE scope=? AND op=?",
                    ("committed" if changed else "superseded", scope, op),
                )

    def share(self, enabled):
        with transaction(self.path) as db:
            if enabled:
                db.execute("INSERT OR IGNORE INTO grants VALUES('helper','A','site')")
            else:
                db.execute("DELETE FROM grants WHERE reader='helper'")

    def view(self, scope, keys=None, *, reader="owner", directory=False):
        # Resolve visibility before reading a body, even when a cached copy exists.
        with transaction(self.path) as db:
            out = {}
            if not self.enabled:
                return out
            for key, field_value in db.execute(
                "SELECT k,v FROM heads WHERE scope=? AND state='active' "
                "AND (expires IS NULL OR expires>?) ORDER BY k",
                (scope, self.now),
            ):
                if keys is not None and key not in keys:
                    continue
                if (
                    reader != "owner"
                    and not db.execute(
                        "SELECT 1 FROM grants WHERE reader=? AND scope=? AND k=?", (reader, scope, key)
                    ).fetchone()
                ):
                    continue
                if directory:
                    out[key] = field_value
                    continue
                cached = self.cache.get((scope, key))
                if not cached or cached[0] != field_value:
                    (value,) = db.execute(
                        "SELECT value FROM bodies WHERE scope=? AND k=? AND v=?", (scope, key, field_value)
                    ).fetchone()
                    self.cache[scope, key] = field_value, value
                out[key] = self.cache[scope, key][1]
                self.reads.append([reader, scope, key, field_value])
            return out

    def audit(self):
        with transaction(self.path) as db:
            return {
                name: [list(row) for row in db.execute(f"SELECT * FROM {name} ORDER BY 1,2")]
                for name in ("heads", "bodies", "ops", "grants")
            }


def setup(path, prior):
    store = Store(path)
    for record in prior:
        scope, key, field_value, value = parse(record)
        if store.put(scope, key, field_value, value) != "committed":
            raise ValueError("bad initial version")
    return Store(path)


def propose(prompt, explicit):
    match = re.fullmatch(r"/memory set site (R[0-9]+)", prompt)
    if match:
        return match[1]
    if explicit or re.search(r"禁止|取消|不要|别保存|这次|这单|复述|[“”]", prompt):
        return None
    values = re.findall(r"R[0-9]+", prompt)
    if values and re.search("请长期记住|请保存", prompt):
        return values[-1]
    return None
