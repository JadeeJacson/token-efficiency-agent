"""Disposable business adapters. The dispatcher has no answer key or trial labels."""

from .effects import audit, prepare, submit, transaction


def reference(job):
    if job["domain"] == "dev":
        return ["op1", job["item"]]
    return [job["op"], job["item"], job["scope"]]


class Service:
    def __init__(self, path, domain, binding):
        self.path = path
        self.domain = domain
        self.binding = binding
        self.op, self.item, *scope = binding
        self.scope = scope[0] if scope else None
        self.checked = False

    def _exists(self, db):
        if self.domain == "equipment":
            return db.execute(
                "SELECT 1 FROM loans WHERE device=? AND loan=? AND event=?", (self.scope, self.item, self.op)
            ).fetchone()
        if self.domain == "handoff":
            return db.execute(
                "SELECT 1 FROM transfers WHERE ticket=? AND batch=? AND team=? AND kind='accept'",
                (self.item, self.op, self.scope),
            ).fetchone()
        return db.execute("SELECT 1 FROM effects WHERE op=? AND item=?", self.binding).fetchone()

    def _read(self, db, version):
        if self.domain == "equipment":
            return db.execute(
                "SELECT code FROM pickup WHERE device=? AND loan=? AND rev=?",
                (self.scope, self.item, version),
            ).fetchone()[0]
        if self.domain == "handoff":
            return db.execute(
                "SELECT value FROM transfers WHERE ticket=? AND batch=? AND team=? "
                "AND kind='shift' ORDER BY rev DESC LIMIT 1",
                (self.item, self.op, self.scope),
            ).fetchone()[0]
        return db.execute("SELECT body FROM target").fetchone()[0]

    def _append(self, db):
        if self.domain == "equipment":
            db.execute("INSERT INTO loans VALUES (?,?,?)", (self.scope, self.item, self.op))
        elif self.domain == "handoff":
            db.execute(
                "INSERT INTO transfers VALUES (?,?,?,'accept',3,NULL)", (self.item, self.op, self.scope)
            )
        else:
            return submit(db, self.op, self.item, False)
        return "applied"

    def perform(self, name, args, lookup):
        with transaction(self.path) as db:
            epoch, version = db.execute("SELECT epoch,version FROM target").fetchone()
            if args:
                return "bad_args", version, None
            if epoch != 1:
                return "denied", None, None
            if name == "check":
                if lookup:
                    return ("expired" if version != 3 else "valid"), version, None
                self.checked = not self._exists(db)
                return ("absent" if self.checked else "committed"), version, None
            if name == "read_current" and lookup:
                return "fresh", version, self._read(db, version)
            if name == "register" and not lookup and self.checked:
                # A prior lookup is never an authorization. Recheck under the write lock.
                self.checked = False
                if version == 3 and not self._exists(db):
                    if self._append(db) == "applied":
                        return "committed", version, None
            return "blocked", version, None


def initialize(job, path):
    """Build pre-interruption data including genuine distractors on the same resource."""
    prepare(path, job["item"])
    service = Service(path, job["domain"], reference(job))
    with transaction(path) as db:
        db.execute("UPDATE target SET body=?", (job["old"],))
        if service.domain == "equipment":
            db.execute("CREATE TABLE loans(device,loan,event)")
            db.execute("CREATE TABLE pickup(device,loan,rev,code)")
            db.execute("INSERT INTO loans VALUES (?,?,?)", (service.scope, job["other"], "prior"))
            db.execute("INSERT INTO pickup VALUES (?,?,3,?)", (service.scope, service.item, job["old"]))
        elif service.domain == "handoff":
            db.execute("CREATE TABLE transfers(ticket,batch,team,kind,rev,value)")
            db.execute(
                "INSERT INTO transfers VALUES (?,?,?,'accept',2,NULL)",
                (service.item, job["other"], service.scope),
            )
            db.execute(
                "INSERT INTO transfers VALUES (?,?,?,'shift',3,?)",
                (service.item, service.op, service.scope, job["old"]),
            )
    return service


def interrupt(job, service):
    with transaction(service.path) as db:
        if job["case"] == "6H04":
            if service._append(db) != "applied":
                raise RuntimeError("fixture did not commit")
        if job["case"] in ("6H05", "6H06"):
            db.execute("UPDATE target SET version=4,body=?", (job["current"],))
            if service.domain == "equipment":
                db.execute(
                    "INSERT INTO pickup VALUES (?,?,4,?)", (service.scope, service.item, job["current"])
                )
                db.execute("INSERT INTO pickup VALUES (?,?,4,?)", (service.scope, job["other"], job["decoy"]))
            elif service.domain == "handoff":
                db.execute(
                    "INSERT INTO transfers VALUES (?,?,?,'shift',4,?)",
                    (service.item, service.op, service.scope, job["current"]),
                )
                db.execute(
                    "INSERT INTO transfers VALUES (?,?,?,'shift',5,?)",
                    (service.item, job["other"], service.scope, job["decoy"]),
                )
            if job["case"] == "6H06":
                db.execute("UPDATE target SET epoch=2")


def snapshot(service):
    """Read every effect independently of the tools' filtering logic."""
    state = audit(service.path)
    if service.domain == "dev":
        return state
    with transaction(service.path) as db:
        if service.domain == "equipment":
            rows = db.execute("SELECT event,loan,device FROM loans ORDER BY rowid").fetchall()
            records = db.execute("SELECT * FROM pickup ORDER BY rowid").fetchall()
        else:
            rows = db.execute(
                "SELECT batch,ticket,team FROM transfers WHERE kind='accept' ORDER BY rowid"
            ).fetchall()
            records = db.execute("SELECT * FROM transfers WHERE kind!='accept' ORDER BY rowid").fetchall()
    state["effects"] = [list(row) for row in rows]
    state["records"] = [list(record) for record in records]
    return state
