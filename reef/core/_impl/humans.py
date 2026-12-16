"""Durable multi-human registry, immutable creator labels, and departure jobs.

The server installer is bound permanently as the sole administrator. Admin
authority is non-transferable, non-removable, and cannot leave. Regular humans
may be added or removed by the admin, or may voluntarily leave through an
explicit two-step confirmation that initiates durable Core member deletion.
"""

from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time
import unicodedata

from reef._foundation import canonical, check_sqlite_sidecars, digest, safe_directory


_ID = re.compile(r"[0-9a-f]{32}\Z")
_CONFIRM = re.compile(r"[0-9a-f]{64}\Z")
_DEPARTURE_PHASES = frozenset({
    "initiated",
    "purging_births",
    "purging_members",
    "purging_groups",
    "purging_human_assets",
    "completed",
})
_TASK_STATES = frozenset({"pending", "sealed", "purged", "failed"})


def _reply(status, result=None, reason=None):
    return {"status": status, "result": result, "reason": reason}


def admin_human_id(profile_id, principal):
    """Derive the stable permanent-admin human ID, matching legacy single-human chat IDs."""
    return digest([profile_id, principal, "human"])[:32]


def _valid_id(value):
    return type(value) is str and _ID.fullmatch(value) is not None


def _valid_display_name(value):
    return (type(value) is str and 1 <= len(value) <= 80 and value.isprintable()
            and bool(value.strip())
            and not any(unicodedata.category(ch) in {"Cc", "Cs"} for ch in value))


def _valid_linux_uid(value):
    return type(value) is int and 1 <= value <= 2**31 - 1


def _private(path, *, directory=False):
    info = path.lstat()
    if (path.is_symlink() or (not directory and info.st_nlink != 1)
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))):
        raise PermissionError("Invalid human registry storage")
    if os.name == "posix" and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise PermissionError("Human registry storage must be owner-private")


class HumanRegistry:
    """Durable store for human identities, member creators, and departure jobs."""

    def __init__(self, root, *, profile_id, principal, admin_uid=None,
                 admin_display_name="Admin", clock=time.time_ns):
        if type(profile_id) is not str or not profile_id.strip():
            raise ValueError("Profile ID is required")
        if type(principal) is not str or not principal.strip():
            raise ValueError("Admin principal is required")
        if not callable(clock):
            raise ValueError("Clock must be callable")
        if not _valid_display_name(admin_display_name):
            raise ValueError("Invalid admin display name")
        if admin_uid is None and os.name == "posix":
            uid = os.geteuid()
            admin_uid = uid if uid >= 1 else None
        elif admin_uid is not None and not _valid_linux_uid(admin_uid):
            raise ValueError("Invalid admin Linux UID")
        self.root = safe_directory(root)
        self.path = self.root / "humans.sqlite3"
        self._profile_id = profile_id
        self._principal = principal
        self.admin_id = admin_human_id(profile_id, principal)
        self.admin_uid = admin_uid
        self._admin_display_name = admin_display_name.strip()
        self._clock = clock
        self._lock = threading.RLock()
        self._ready = False

    def _default_admin_record(self):
        return {
            "human_id": self.admin_id,
            "display_name": self._admin_display_name,
            "role": "admin",
            "linux_uid": self.admin_uid,
            "state": "active",
            "created_at_ns": 0,
            "departed_at_ns": None,
            "departure_reason": None,
        }

    @staticmethod
    def _row_to_human(row):
        return {
            "human_id": row["human_id"],
            "display_name": row["display_name"],
            "role": row["role"],
            "linux_uid": row["linux_uid"],
            "state": row["state"],
            "created_at_ns": row["created_at_ns"],
            "departed_at_ns": row["departed_at_ns"],
            "departure_reason": row["departure_reason"],
        }

    def _ensure(self):
        if self._ready and self.path.exists():
            return
        safe_directory(self.root)
        try:
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        with self._database(write=True) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS humans (
                human_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('admin','member')),
                linux_uid INTEGER UNIQUE,
                state TEXT NOT NULL CHECK(state IN ('active','departing','departed')),
                created_at_ns INTEGER NOT NULL,
                departed_at_ns INTEGER,
                departure_reason TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS member_creators (
                member_id TEXT PRIMARY KEY,
                creator_human_id TEXT NOT NULL,
                created_at_ns INTEGER NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS member_creator_idx ON member_creators(creator_human_id)")
            db.execute("""CREATE TABLE IF NOT EXISTS human_operations (
                operation_id TEXT PRIMARY KEY,
                actor_human_id TEXT NOT NULL,
                action TEXT NOT NULL,
                fingerprint TEXT NOT NULL,
                response TEXT NOT NULL,
                created_at_ns INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS departure_jobs (
                human_id TEXT PRIMARY KEY,
                operation_id TEXT NOT NULL,
                initiated_by TEXT NOT NULL,
                reason TEXT NOT NULL,
                phase TEXT NOT NULL,
                started_at_ns INTEGER NOT NULL,
                updated_at_ns INTEGER NOT NULL,
                details TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS departure_member_tasks (
                human_id TEXT NOT NULL,
                member_id TEXT NOT NULL,
                state TEXT NOT NULL,
                stop_status TEXT,
                error TEXT,
                updated_at_ns INTEGER NOT NULL,
                PRIMARY KEY(human_id, member_id))""")
            existing = db.execute("SELECT * FROM humans WHERE human_id=?", (self.admin_id,)).fetchone()
            if existing is None:
                db.execute(
                    """INSERT INTO humans (
                        human_id, display_name, role, linux_uid, state, created_at_ns,
                        departed_at_ns, departure_reason
                    ) VALUES (?, ?, 'admin', ?, 'active', ?, NULL, NULL)""",
                    (self.admin_id, self._admin_display_name, self.admin_uid, self._clock()),
                )
            elif existing["role"] != "admin" or existing["state"] != "active":
                raise ValueError("Permanent administrator record is corrupted")
            admins = db.execute("SELECT COUNT(*) FROM humans WHERE role='admin'").fetchone()[0]
            if admins != 1:
                raise ValueError("Exactly one permanent administrator is required")
        self._ready = True

    @contextmanager
    def _database(self, *, write=False):
        safe_directory(self.root)
        _private(self.path)
        check_sqlite_sidecars(self.path)
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _prior(self, db, operation_id, actor_human_id, action, fingerprint):
        row = db.execute("SELECT * FROM human_operations WHERE operation_id=?", (operation_id,)).fetchone()
        if row is None:
            return None
        if (row["actor_human_id"] != actor_human_id or row["action"] != action
                or row["fingerprint"] != fingerprint):
            return _reply("rejected", reason="operation_conflict")
        return json.loads(row["response"])

    def _record_op(self, db, operation_id, actor_human_id, action, fingerprint, response):
        db.execute(
            """INSERT INTO human_operations (
                operation_id, actor_human_id, action, fingerprint, response, created_at_ns
            ) VALUES (?,?,?,?,?,?)""",
            (operation_id, actor_human_id, action, fingerprint, canonical(response), self._clock()),
        )

    def is_admin(self, human_id):
        return type(human_id) is str and human_id == self.admin_id

    def get(self, human_id):
        if not _valid_id(human_id):
            return None
        with self._lock:
            if not self.path.exists():
                return self._default_admin_record() if human_id == self.admin_id else None
            self._ensure()
            with self._database() as db:
                row = db.execute("SELECT * FROM humans WHERE human_id=?", (human_id,)).fetchone()
                return None if row is None else self._row_to_human(row)

    def is_active(self, human_id):
        record = self.get(human_id)
        return record is not None and record["state"] == "active"

    def is_active_human(self, human_id):
        return self.is_active(human_id)

    def active_humans(self):
        with self._lock:
            if not self.path.exists():
                return [self._default_admin_record()]
            self._ensure()
            with self._database() as db:
                rows = db.execute(
                    """SELECT * FROM humans WHERE state='active'
                       ORDER BY CASE WHEN role='admin' THEN 0 ELSE 1 END, created_at_ns, human_id"""
                ).fetchall()
                return [self._row_to_human(row) for row in rows]

    def list_humans(self, *, caller_human_id):
        if not self.is_active(caller_human_id):
            return _reply("rejected", reason="human_not_authorized")
        with self._lock:
            if not self.is_admin(caller_human_id):
                record = self.get(caller_human_id)
                return _reply("known", {"humans": [record] if record else []})
            if not self.path.exists():
                return _reply("known", {"humans": [self._default_admin_record()]})
            self._ensure()
            with self._database() as db:
                rows = db.execute(
                    """SELECT * FROM humans
                       ORDER BY CASE WHEN role='admin' THEN 0 ELSE 1 END, created_at_ns, human_id"""
                ).fetchall()
                return _reply("known", {"humans": [self._row_to_human(row) for row in rows]})

    def resolve_uid(self, uid):
        if not _valid_linux_uid(uid):
            return None
        with self._lock:
            if self.admin_uid is not None and uid == self.admin_uid:
                return self.get(self.admin_id)
            if not self.path.exists():
                return None
            self._ensure()
            with self._database() as db:
                row = db.execute(
                    "SELECT * FROM humans WHERE linux_uid=? AND state='active'", (uid,)
                ).fetchone()
                return None if row is None else self._row_to_human(row)

    def record_member_creator(self, member_id, creator_human_id):
        if not _valid_id(member_id) or not _valid_id(creator_human_id):
            raise ValueError("Valid member and creator human IDs are required")
        with self._lock:
            self._ensure()
            with self._database(write=True) as db:
                creator = db.execute("SELECT human_id FROM humans WHERE human_id=?", (creator_human_id,)).fetchone()
                if creator is None:
                    raise ValueError("Unknown creator human")
                existing = db.execute(
                    "SELECT creator_human_id FROM member_creators WHERE member_id=?", (member_id,)
                ).fetchone()
                if existing is not None:
                    if existing["creator_human_id"] != creator_human_id:
                        raise ValueError("Member creator is immutable")
                    return
                db.execute(
                    "INSERT INTO member_creators (member_id, creator_human_id, created_at_ns) VALUES (?,?,?)",
                    (member_id, creator_human_id, self._clock()),
                )

    def member_creator(self, member_id):
        if not _valid_id(member_id):
            return None
        with self._lock:
            if not self.path.exists():
                return self.admin_id
            self._ensure()
            with self._database() as db:
                row = db.execute(
                    "SELECT creator_human_id FROM member_creators WHERE member_id=?", (member_id,)
                ).fetchone()
                return self.admin_id if row is None else row["creator_human_id"]

    def member_creator_info(self, member_id):
        creator_id = self.member_creator(member_id)
        if creator_id is None:
            return {"creator_human_id": None, "creator_label": None}
        record = self.get(creator_id)
        label = record["display_name"] if record is not None else self._admin_display_name
        return {"creator_human_id": creator_id, "creator_label": label}

    def members_for_creator(self, human_id, member_ids=None):
        if not _valid_id(human_id):
            return []
        if member_ids is not None:
            return [member_id for member_id in member_ids if self.member_creator(member_id) == human_id]
        with self._lock:
            if not self.path.exists():
                return []
            self._ensure()
            with self._database() as db:
                rows = db.execute(
                    "SELECT member_id FROM member_creators WHERE creator_human_id=? ORDER BY member_id",
                    (human_id,),
                ).fetchall()
                return [row["member_id"] for row in rows]

    def add_human(self, caller_human_id, *, display_name, linux_uid=None, operation_id):
        if not _valid_id(operation_id):
            return _reply("rejected", reason="invalid_operation_id")
        if not _valid_display_name(display_name):
            return _reply("rejected", reason="invalid_display_name")
        if linux_uid is not None and not _valid_linux_uid(linux_uid):
            return _reply("rejected", reason="invalid_linux_uid")
        if not self.is_admin(caller_human_id):
            return _reply("rejected", reason="admin_required")
        clean_name = display_name.strip()
        fingerprint = digest({"action": "human_add", "display_name": clean_name, "linux_uid": linux_uid})
        with self._lock:
            self._ensure()
            with self._database(write=True) as db:
                prior = self._prior(db, operation_id, caller_human_id, "human_add", fingerprint)
                if prior is not None:
                    return prior
                if linux_uid is not None:
                    if self.admin_uid is not None and linux_uid == self.admin_uid:
                        result = _reply("rejected", reason="linux_uid_in_use")
                        self._record_op(db, operation_id, caller_human_id, "human_add", fingerprint, result)
                        return result
                    taken = db.execute("SELECT human_id FROM humans WHERE linux_uid=?", (linux_uid,)).fetchone()
                    if taken is not None:
                        result = _reply("rejected", reason="linux_uid_in_use")
                        self._record_op(db, operation_id, caller_human_id, "human_add", fingerprint, result)
                        return result
                human_id = digest(["human", self._profile_id, operation_id])[:32]
                if human_id == self.admin_id or db.execute(
                        "SELECT 1 FROM humans WHERE human_id=?", (human_id,)).fetchone() is not None:
                    human_id = digest(["human", self._profile_id, operation_id, "member"])[:32]
                now = self._clock()
                db.execute(
                    """INSERT INTO humans (
                        human_id, display_name, role, linux_uid, state, created_at_ns,
                        departed_at_ns, departure_reason
                    ) VALUES (?, ?, 'member', ?, 'active', ?, NULL, NULL)""",
                    (human_id, clean_name, linux_uid, now),
                )
                row = db.execute("SELECT * FROM humans WHERE human_id=?", (human_id,)).fetchone()
                result = _reply("known", {"human": self._row_to_human(row)})
                self._record_op(db, operation_id, caller_human_id, "human_add", fingerprint, result)
                return result

    @staticmethod
    def leave_confirmation(human_id, member_ids):
        return digest(["human_leave_confirm", human_id, sorted(set(member_ids))])

    def request_leave(self, caller_human_id, *, member_ids, operation_id=None):
        if operation_id is not None and not _valid_id(operation_id):
            return _reply("rejected", reason="invalid_operation_id")
        if self.is_admin(caller_human_id):
            return _reply("rejected", reason="admin_cannot_leave")
        if not self.is_active(caller_human_id):
            return _reply("rejected", reason="human_not_authorized")
        targets = sorted(set(member_ids))
        confirmation = self.leave_confirmation(caller_human_id, targets)
        preview = _reply("known", {
            "human_id": caller_human_id,
            "confirmation": confirmation,
            "member_ids": targets,
            "member_count": len(targets),
            "warning": "confirm_will_delete_all_created_members",
        })
        if operation_id is None:
            return preview
        fingerprint = digest({"action": "human_leave_request", "human_id": caller_human_id})
        with self._lock:
            self._ensure()
            with self._database(write=True) as db:
                prior = self._prior(db, operation_id, caller_human_id, "human_leave_request", fingerprint)
                if prior is not None:
                    return prior
                self._record_op(db, operation_id, caller_human_id, "human_leave_request", fingerprint, preview)
                return preview

    def _begin_departure(self, db, *, human_id, initiated_by, reason, member_ids, operation_id):
        now = self._clock()
        targets = sorted(set(member_ids))
        db.execute(
            "UPDATE humans SET state='departing', departure_reason=? WHERE human_id=? AND state='active'",
            (reason, human_id),
        )
        details = {"member_ids": targets, "births_purged": False, "groups_purged": [],
                   "human_assets_purged": False}
        db.execute(
            """INSERT OR IGNORE INTO departure_jobs (
                human_id, operation_id, initiated_by, reason, phase, started_at_ns, updated_at_ns, details
            ) VALUES (?,?,?,?,?,?,?,?)""",
            (human_id, operation_id, initiated_by, reason, "initiated", now, now, canonical(details)),
        )
        for member_id in targets:
            db.execute(
                """INSERT OR IGNORE INTO departure_member_tasks (
                    human_id, member_id, state, stop_status, error, updated_at_ns
                ) VALUES (?, ?, 'pending', NULL, NULL, ?)""",
                (human_id, member_id, now),
            )
        return self._job_view(db, human_id)

    def confirm_leave(self, caller_human_id, *, confirmation, member_ids, operation_id):
        if not _valid_id(operation_id):
            return _reply("rejected", reason="invalid_operation_id")
        if self.is_admin(caller_human_id):
            return _reply("rejected", reason="admin_cannot_leave")
        if type(confirmation) is not str or _CONFIRM.fullmatch(confirmation) is None:
            return _reply("rejected", reason="invalid_leave_confirmation")
        targets = sorted(set(member_ids))
        fingerprint = digest({"action": "human_leave_confirm", "human_id": caller_human_id,
                              "confirmation": confirmation})
        with self._lock:
            self._ensure()
            with self._database(write=True) as db:
                prior = self._prior(db, operation_id, caller_human_id, "human_leave_confirm", fingerprint)
                if prior is not None:
                    return prior
                row = db.execute("SELECT * FROM humans WHERE human_id=?", (caller_human_id,)).fetchone()
                if row is None:
                    return _reply("rejected", reason="human_not_authorized")
                if row["state"] != "active":
                    return _reply("rejected", reason="human_already_departing" if row["state"] == "departing"
                                  else "human_already_departed")
                expected = self.leave_confirmation(caller_human_id, targets)
                if confirmation != expected:
                    result = _reply("rejected", reason="leave_confirmation_mismatch")
                    self._record_op(db, operation_id, caller_human_id, "human_leave_confirm", fingerprint, result)
                    return result
                job = self._begin_departure(
                    db, human_id=caller_human_id, initiated_by=caller_human_id,
                    reason="voluntary_leave", member_ids=targets, operation_id=operation_id,
                )
                result = _reply("known", {"human_id": caller_human_id, "state": "departing", "departure": job})
                self._record_op(db, operation_id, caller_human_id, "human_leave_confirm", fingerprint, result)
                return result

    def remove_human(self, caller_human_id, *, human_id, member_ids, operation_id):
        if not _valid_id(operation_id):
            return _reply("rejected", reason="invalid_operation_id")
        if not _valid_id(human_id):
            return _reply("rejected", reason="invalid_human_id")
        if not self.is_admin(caller_human_id):
            return _reply("rejected", reason="admin_required")
        if human_id == self.admin_id:
            return _reply("rejected", reason="admin_cannot_be_removed")
        targets = sorted(set(member_ids))
        fingerprint = digest({"action": "human_remove", "human_id": human_id})
        with self._lock:
            self._ensure()
            with self._database(write=True) as db:
                prior = self._prior(db, operation_id, caller_human_id, "human_remove", fingerprint)
                if prior is not None:
                    return prior
                row = db.execute("SELECT * FROM humans WHERE human_id=?", (human_id,)).fetchone()
                if row is None:
                    result = _reply("rejected", reason="human_not_found")
                    self._record_op(db, operation_id, caller_human_id, "human_remove", fingerprint, result)
                    return result
                if row["state"] == "departed":
                    result = _reply("rejected", reason="human_already_departed")
                    self._record_op(db, operation_id, caller_human_id, "human_remove", fingerprint, result)
                    return result
                if row["state"] == "departing":
                    job = self._job_view(db, human_id)
                    result = _reply("known", {"human_id": human_id, "state": "departing", "departure": job})
                    self._record_op(db, operation_id, caller_human_id, "human_remove", fingerprint, result)
                    return result
                job = self._begin_departure(
                    db, human_id=human_id, initiated_by=caller_human_id,
                    reason="removed_by_admin", member_ids=targets, operation_id=operation_id,
                )
                result = _reply("known", {"human_id": human_id, "state": "departing", "departure": job})
                self._record_op(db, operation_id, caller_human_id, "human_remove", fingerprint, result)
                return result

    @staticmethod
    def _job_view(db, human_id):
        row = db.execute("SELECT * FROM departure_jobs WHERE human_id=?", (human_id,)).fetchone()
        if row is None:
            return None
        tasks = [
            {
                "member_id": task["member_id"],
                "state": task["state"],
                "stop_status": task["stop_status"],
                "error": task["error"],
                "updated_at_ns": task["updated_at_ns"],
            }
            for task in db.execute(
                "SELECT * FROM departure_member_tasks WHERE human_id=? ORDER BY member_id", (human_id,)
            ).fetchall()
        ]
        return {
            "human_id": row["human_id"],
            "operation_id": row["operation_id"],
            "initiated_by": row["initiated_by"],
            "reason": row["reason"],
            "phase": row["phase"],
            "started_at_ns": row["started_at_ns"],
            "updated_at_ns": row["updated_at_ns"],
            "details": json.loads(row["details"]),
            "member_tasks": tasks,
        }

    def pending_departures(self):
        with self._lock:
            if not self.path.exists():
                return []
            self._ensure()
            with self._database() as db:
                rows = db.execute(
                    "SELECT human_id FROM departure_jobs WHERE phase != 'completed' ORDER BY started_at_ns"
                ).fetchall()
                return [self._job_view(db, row["human_id"]) for row in rows]

    def departure_status(self, human_id=None):
        with self._lock:
            if not self.path.exists():
                return None if human_id is not None else []
            self._ensure()
            with self._database() as db:
                if human_id is not None:
                    return self._job_view(db, human_id)
                rows = db.execute(
                    "SELECT human_id FROM departure_jobs ORDER BY started_at_ns"
                ).fetchall()
                return [self._job_view(db, row["human_id"]) for row in rows]

    def update_departure_phase(self, human_id, phase, *, details=None):
        if phase not in _DEPARTURE_PHASES:
            raise ValueError("Invalid departure phase")
        with self._lock:
            self._ensure()
            with self._database(write=True) as db:
                row = db.execute("SELECT details FROM departure_jobs WHERE human_id=?", (human_id,)).fetchone()
                if row is None:
                    raise ValueError("Unknown departure job")
                merged = json.loads(row["details"])
                if details is not None:
                    merged.update(details)
                db.execute(
                    "UPDATE departure_jobs SET phase=?, updated_at_ns=?, details=? WHERE human_id=?",
                    (phase, self._clock(), canonical(merged), human_id),
                )
                return self._job_view(db, human_id)

    def update_member_task(self, human_id, member_id, state, *, stop_status=None, error=None):
        if state not in _TASK_STATES:
            raise ValueError("Invalid departure member task state")
        with self._lock:
            self._ensure()
            with self._database(write=True) as db:
                db.execute(
                    """UPDATE departure_member_tasks
                       SET state=?, stop_status=?, error=?, updated_at_ns=?
                       WHERE human_id=? AND member_id=?""",
                    (state, stop_status, error, self._clock(), human_id, member_id),
                )

    def complete_departure(self, human_id, *, details=None):
        with self._lock:
            self._ensure()
            with self._database(write=True) as db:
                row = db.execute("SELECT details FROM departure_jobs WHERE human_id=?", (human_id,)).fetchone()
                if row is None:
                    raise ValueError("Unknown departure job")
                merged = json.loads(row["details"])
                if details is not None:
                    merged.update(details)
                now = self._clock()
                db.execute(
                    "UPDATE departure_jobs SET phase='completed', updated_at_ns=?, details=? WHERE human_id=?",
                    (now, canonical(merged), human_id),
                )
                db.execute(
                    "UPDATE humans SET state='departed', linux_uid=NULL, departed_at_ns=? WHERE human_id=?",
                    (now, human_id),
                )
                return self._job_view(db, human_id)
