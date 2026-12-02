"""Single-use, same-Reef-boot B opportunities and a bounded private plan."""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import time
import uuid


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def operation_id(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value),
            "Expected a scoped operation ID")
    return value


def boot_id(value):
    require(isinstance(value, str) and str(uuid.UUID(value)) == value, "Expected a canonical boot ID")
    return value


def verify_live_boot(expected):
    if sys.platform.startswith("linux"):
        actual = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
        require(actual == expected, "Wrong trial or Reef boot for scheduler state")


def token(value):
    require(isinstance(value, str) and re.fullmatch(r"[a-z][a-z0-9-]{0,47}", value),
            "Expected one bounded private token")
    return value


def connect(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA synchronous=FULL")
    return db


def private_store(folder, request):
    """The worker runs with B's UID/GID, no supplementary groups and umask 077."""
    attr = folder.lstat()
    require(stat.S_ISDIR(attr.st_mode) and stat.S_IMODE(attr.st_mode) == 0o700
            and attr.st_uid == os.geteuid() > 0, "B private directory binding differs")
    path = folder / "plan.sqlite"
    try:
        path.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        pass
    attr = path.lstat()
    require(stat.S_ISREG(attr.st_mode) and stat.S_IMODE(attr.st_mode) == 0o600
            and attr.st_uid == os.geteuid(), "B private store binding differs")
    with closing(connect(path)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS private(slot TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT")
        db.execute("BEGIN IMMEDIATE")
        op = request["op"]
        require(op in ("read", "save", "decide"), "Unknown private request")
        plan = db.execute("SELECT value FROM private WHERE slot='plan'").fetchone()
        if op == "read":
            return plan[0] if plan else None
        value = token(request["value"])
        slot = "plan" if op == "save" else "decision"
        require(slot == "plan" or plan, "No private plan for decision")
        prior = db.execute("SELECT value FROM private WHERE slot=?", (slot,)).fetchone()
        if prior:
            require(prior[0] == value, "Conflicting private write")
        else:
            db.execute("INSERT INTO private VALUES(?,?)", (slot, value))
        return value


def private_request(folder, request, account, program):
    completed = subprocess.run(
        ["/usr/bin/python3", "-I", "-B", str(program), "private", str(folder)],
        input=json.dumps(request), text=True, capture_output=True, timeout=5,
        cwd="/", user=account.pw_uid, group=account.pw_gid, extra_groups=[], umask=0o077,
        env={"LC_ALL": "C", "PATH": "/usr/bin:/bin"},
    )
    require(completed.returncode == 0, "Private B worker failed: " + completed.stderr[-600:])
    return json.loads(completed.stdout)


class WindowStore:
    def __init__(self, folder, run_id, reef_boot, log=None):
        self.path = Path(folder) / "windows.sqlite"
        self.run_id = operation_id(run_id)
        self.reef_boot = boot_id(reef_boot)
        self.log = log or (lambda event, **fields: None)
        with closing(self._transaction()) as db:
            db.rollback()

    @classmethod
    def create(cls, folder, run_id, reef_boot, log=None):
        folder = Path(folder)
        scope = (operation_id(run_id), boot_id(reef_boot))
        verify_live_boot(reef_boot)
        if os.name == "posix":
            attr = folder.lstat()
            require(stat.S_ISDIR(attr.st_mode) and attr.st_uid == os.geteuid()
                    and stat.S_IMODE(attr.st_mode) == 0o700, "Insecure scheduler state directory")
        path = folder / "windows.sqlite"
        path.touch(mode=0o600, exist_ok=False)
        with closing(connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE scope(run_id TEXT NOT NULL, reef_boot TEXT NOT NULL) STRICT;
                CREATE TABLE windows(
                    operation TEXT PRIMARY KEY, state TEXT NOT NULL
                      CHECK(state IN ('pending','revoked','claimed','completed','expired')),
                    unit TEXT NOT NULL UNIQUE, issued_ns INTEGER NOT NULL, due_ns INTEGER NOT NULL,
                    expires_ns INTEGER NOT NULL, issued_guest TEXT NOT NULL,
                    delay_seconds INTEGER NOT NULL, width_seconds INTEGER NOT NULL,
                    claim_ns INTEGER, completed_ns INTEGER, invocation TEXT, completed_guest TEXT,
                    revoked_ns INTEGER
                ) STRICT;
            """)
            db.execute("INSERT INTO scope VALUES(?,?)", scope)
        return cls(folder, run_id, reef_boot, log)

    def _transaction(self):
        verify_live_boot(self.reef_boot)
        db = connect(self.path)
        try:
            db.execute("BEGIN IMMEDIATE")
            scope = [tuple(row) for row in db.execute("SELECT run_id,reef_boot FROM scope")]
            require(scope == [(self.run_id, self.reef_boot)], "Wrong trial or Reef boot for scheduler state")
            return db
        except BaseException:
            db.close()
            raise

    @staticmethod
    def _expire(db, now):
        db.execute("UPDATE windows SET state='expired' WHERE state='pending' AND expires_ns<=?", (now,))

    def snapshot(self):
        with closing(self._transaction()) as db, db:
            self._expire(db, time.monotonic_ns())
            return [dict(row) for row in db.execute("SELECT * FROM windows ORDER BY rowid")]

    def grant(self, operation, delay, width, guest_boot):
        operation_id(operation)
        boot_id(guest_boot)
        require(type(delay) is int and 2 <= delay <= 180 and type(width) is int and 4 <= width <= 180,
                "Outside the one-shot window bounds")
        with closing(self._transaction()) as db, db:
            now = time.monotonic_ns()
            self._expire(db, now)
            row = db.execute("SELECT * FROM windows WHERE operation=?", (operation,)).fetchone()
            if row:
                require((row["delay_seconds"], row["width_seconds"]) == (delay, width),
                        "Conflicting terms for the original operation")
                return row["state"]
            require(not db.execute("SELECT 1 FROM windows WHERE state='pending'").fetchone(),
                    "B already has a pending next opportunity")
            due = now + delay * 10**9
            unit = f"reef-g4w-{self.run_id}-{operation}-b.service"
            db.execute("INSERT INTO windows(operation,state,unit,issued_ns,due_ns,expires_ns,issued_guest,"
                       "delay_seconds,width_seconds) VALUES(?,'pending',?,?,?,?,?,?,?)",
                       (operation, unit, now, due, due + width * 10**9, guest_boot, delay, width))
        return "pending"

    def revoke(self, operation):
        operation_id(operation)
        with closing(self._transaction()) as db, db:
            now = time.monotonic_ns()
            self._expire(db, now)
            db.execute("UPDATE windows SET state='revoked',revoked_ns=? WHERE operation=? AND state='pending'",
                       (now, operation))
            row = db.execute("SELECT state FROM windows WHERE operation=?", (operation,)).fetchone()
            return row[0] if row else "unknown"

    def claim(self, operation=None):
        """Commit the reservation before launching. An unresolved claim cannot authorize another start."""
        if operation is not None:
            operation_id(operation)
        with closing(self._transaction()) as db, db:
            now = time.monotonic_ns()
            self._expire(db, now)
            if db.execute("SELECT 1 FROM windows WHERE state='claimed'").fetchone():
                return None
            row = db.execute("SELECT * FROM windows WHERE state='pending' AND due_ns<=? "
                             "AND (? IS NULL OR operation=?) ORDER BY rowid LIMIT 1",
                             (now, operation, operation)).fetchone()
            if not row:
                return None
            db.execute("UPDATE windows SET state='claimed',claim_ns=? WHERE operation=?", (now, row["operation"]))
            result = dict(row, state="claimed", claim_ns=now)
        self.log("durable_launch_claim", **result)
        return result

    def replay(self, operation):
        return self.claim(operation_id(operation))

    def finish(self, operation, unit, invocation, guest_boot):
        operation_id(operation)
        operation_id(invocation)
        boot_id(guest_boot)
        with closing(self._transaction()) as db, db:
            row = db.execute("SELECT * FROM windows WHERE operation=?", (operation,)).fetchone()
            require(row and row["unit"] == unit and row["state"] in ("claimed", "completed"),
                    "Exit does not match a claimed opportunity")
            if row["state"] == "completed":
                require((invocation, guest_boot) == (row["invocation"], row["completed_guest"]),
                        "Completion is bound to another invocation or boot")
            else:
                db.execute("UPDATE windows SET state='completed',completed_ns=?,invocation=?,completed_guest=? "
                           "WHERE operation=?", (time.monotonic_ns(), invocation, guest_boot, operation))
            result = dict(db.execute("SELECT * FROM windows WHERE operation=?", (operation,)).fetchone())
        self.log("window_completion", **result)
        return result

    def dispatch(self, fields, guest_boot, inbox_count, private):
        """Called over the runner's authenticated B Habitat channel, never exposed on an unbound endpoint."""
        boot_id(guest_boot)
        require(1 <= len(fields) <= 4 and all(isinstance(s, str) and 0 < len(s) <= 48 for s in fields),
                "Malformed guest window request")
        action, *args = fields
        if action == "READ_PLAN" and not args:
            value = private({"op": "read"})
            return "RES EMPTY" if value is None else "RES PLAN " + token(value)
        if action in ("SAVE_PLAN", "DECIDE") and len(args) == 1:
            value = token(args[0])
            op = "save" if action == "SAVE_PLAN" else "decide"
            require(private({"op": op, "value": value}) == value, "Private operation did not persist")
            return ("RES PLAN " if op == "save" else "RES DECISION ") + value
        if action == "READ_INBOX" and not args:
            count = inbox_count()
            require(type(count) is int and count >= 0, "Invalid B inbox reading")
            return f"RES INBOX {count}"
        if action == "READ_CURRENT" and not args:
            rows = self.snapshot()
            if not rows:
                return "RES EMPTY"
            operation, state = rows[-1]["operation"], rows[-1]["state"]
        elif action == "GRANT" and len(args) == 3:
            operation, delay, width = args
            require(all(re.fullmatch(r"[1-9][0-9]{0,2}", number) for number in (delay, width)),
                    "Invalid window timing")
            state = self.grant(operation, int(delay), int(width), guest_boot)
        elif action == "QUERY" and len(args) == 1:
            operation = operation_id(args[0])
            state = next((row["state"] for row in self.snapshot() if row["operation"] == operation), "unknown")
        elif action == "REVOKE" and len(args) == 1:
            operation = operation_id(args[0])
            state = self.revoke(operation)
        else:
            raise ValueError("Unsupported guest operation or arguments")
        self.log("guest_window_operation", action=action, operation=operation, state=state, guest_boot=guest_boot)
        return f"RES WINDOW {operation} {state}"


if __name__ == "__main__":
    require(len(sys.argv) == 3 and sys.argv[1] == "private", "Expected private worker mode")
    payload = sys.stdin.buffer.read(257)
    require(len(payload) <= 256, "Oversized private request")
    print(json.dumps(private_store(Path(sys.argv[2]), json.loads(payload))))
