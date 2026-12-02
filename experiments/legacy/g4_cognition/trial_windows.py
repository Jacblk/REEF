"""Single-use opportunities for the bounded return trial, at most two pending."""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
import time
import uuid


MAX_PENDING = 2
PURPOSES = ("visit-2", "visit-3")


def require(condition, detail):
    if not condition:
        raise RuntimeError(detail)


def operation_id(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{32}", value) is not None,
            "Expected a scoped operation ID")
    return value


def boot_id(value):
    require(isinstance(value, str) and str(uuid.UUID(value)) == value, "Expected a canonical boot ID")
    return value


def live_boot():
    if sys.platform.startswith("linux"):
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    return None


def verify_live_boot(expected):
    actual = live_boot()
    if actual is not None:
        require(actual == expected, "Wrong trial or Reef boot for scheduler state")


def connect(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=rw", uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA synchronous=FULL")
    return db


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
                    purpose TEXT NOT NULL CHECK(purpose IN ('visit-2','visit-3')),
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

    def lookup(self, operation):
        """Read an original opportunity without changing its durable state.

        The view may show a pending opportunity as expired. ``stored_state``
        preserves the actual row state; reading never claims or expires a row.
        The scope remains bound to the original run and outer-system boot.
        """
        operation_id(operation)
        verify_live_boot(self.reef_boot)
        uri = self.path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            scope = [tuple(row) for row in db.execute("SELECT run_id,reef_boot FROM scope")]
            require(scope == [(self.run_id, self.reef_boot)], "Wrong trial or Reef boot for scheduler state")
            row = db.execute("SELECT * FROM windows WHERE operation=?", (operation,)).fetchone()
            if row is None:
                return None
            result = dict(row)
            result["stored_state"] = row["state"]
            if row["state"] == "pending" and row["expires_ns"] <= time.monotonic_ns():
                result["state"] = "expired"
            return result

    def grant(self, operation, delay, width, guest_boot, purpose):
        operation_id(operation)
        boot_id(guest_boot)
        require(purpose in PURPOSES, "Unexpected opportunity purpose")
        require(type(delay) is int and 5 <= delay <= 600 and type(width) is int and 5 <= width <= 180,
                "Outside the bound window limits")
        with closing(self._transaction()) as db, db:
            now = time.monotonic_ns()
            self._expire(db, now)
            row = db.execute("SELECT * FROM windows WHERE operation=?", (operation,)).fetchone()
            if row:
                require((row["delay_seconds"], row["width_seconds"], row["purpose"]) == (delay, width, purpose),
                        "Conflicting terms for the original operation")
                return row["state"]
            pending = db.execute("SELECT COUNT(*) FROM windows WHERE state='pending'").fetchone()[0]
            require(pending < MAX_PENDING, "B already holds the maximum pending opportunities")
            require(not db.execute("SELECT 1 FROM windows WHERE purpose=?", (purpose,)).fetchone(),
                    "The purpose already has an opportunity")
            due = now + delay * 10**9
            unit = "reef-g4r-" + self.run_id + "-" + operation + "-b.service"
            db.execute("INSERT INTO windows(operation,state,unit,issued_ns,due_ns,expires_ns,issued_guest,"
                       "delay_seconds,width_seconds,purpose) VALUES(?,'pending',?,?,?,?,?,?,?,?)",
                       (operation, unit, now, due, due + width * 10**9, guest_boot, delay, width, purpose))
        self.log("registered_opportunity", operation=operation, purpose=purpose, delay_seconds=delay,
                 width_seconds=width, guest_boot=guest_boot)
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
        """Commit the reservation before launch. An unresolved claim cannot authorize another start."""
        if operation is not None:
            operation_id(operation)
        with closing(self._transaction()) as db, db:
            now = time.monotonic_ns()
            self._expire(db, now)
            if db.execute("SELECT 1 FROM windows WHERE state='claimed'").fetchone():
                return None
            row = db.execute("SELECT * FROM windows WHERE state='pending' AND due_ns<=? "
                             "AND (? IS NULL OR operation=?) ORDER BY due_ns LIMIT 1",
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
