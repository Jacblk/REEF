"""Core-owned device login attempts with durable, non-secret observations.

The live public entry URL stays in memory. Reopening a desktop observes the
same attempt; restarting Core leaves unfinished attempts unknown, never replayed.
"""

from contextlib import contextmanager
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time
import zlib

from reef._foundation import safe_directory, check_sqlite_sidecars, sqlite_busy_timeout
from .control_storage import RESERVE, headroom
from reef.brains import AuthRequired, RefreshUnknown


_ID = re.compile(r"[0-9a-f]{32}\Z")
_PENDING = {"starting", "waiting"}
_FAILURES = {"credential_subject_mismatch",
             "coding_cli_unavailable", "coding_cli_storage_consent_required", "coding_cli_login_required",
             "coding_cli_invalid_challenge",
             "copilot_storage_consent_required", "copilot_adapter_unavailable", "copilot_login_required"}


def _reply(status, result=None, reason=None):
    return {"status": status, "result": result, "reason": reason}


def _identifier(value):
    return type(value) is str and _ID.fullmatch(value) is not None


def _private(path, *, directory=False):
    value = path.lstat()
    if (path.is_symlink() or (not directory and value.st_nlink != 1)
            or not (stat.S_ISDIR(value.st_mode) if directory else stat.S_ISREG(value.st_mode))):
        raise PermissionError("Invalid sign-in storage")
    if os.name == "posix" and (value.st_uid != os.geteuid() or value.st_mode & 0o077):
        raise PermissionError("Sign-in storage must be owner-private")


class CoreSignIn:
    """Use under the Core execution owner; this class never launches a browser.

    access_for_account and on_success are trusted Core adapters. Only the former
    supplies device challenges. The latter registers the verified identity.
    The default login deadline is five minutes, independent of UI lifetime.
    """

    def __init__(self, root, *, access_for_account, on_success, clock=time.time_ns,
                 timeout_seconds=300, default_owner_id=None):
        if (not callable(access_for_account) or not callable(on_success) or not callable(clock)
                or type(timeout_seconds) not in (int, float) or not math.isfinite(timeout_seconds)
                or not .01 <= timeout_seconds <= 600):
            raise ValueError("Invalid sign-in dependencies or timeout")
        self.root = Path(root).absolute()
        self.root.mkdir(mode=0o700, exist_ok=True)
        safe_directory(self.root)
        _private(self.root, directory=True)
        self._path = self.root / "attempts.sqlite3"
        try:
            descriptor = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        self._access, self._success, self._clock = access_for_account, on_success, clock
        self._timeout = timeout_seconds
        self._default_owner_id = default_owner_id
        self._lock = threading.RLock()
        self._live, self._workers = {}, {}
        self._closed = False
        with self._database() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                operation_id TEXT PRIMARY KEY, account_id TEXT NOT NULL,
                state TEXT NOT NULL, reason TEXT, created_at_ns INTEGER NOT NULL,
                updated_at_ns INTEGER NOT NULL, expires_at_ns INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS cancellations (
                operation_id TEXT PRIMARY KEY, target_operation_id TEXT NOT NULL,
                result TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS login_receipts (
                operation_id TEXT PRIMARY KEY, account_id TEXT NOT NULL,
                state TEXT NOT NULL, reason TEXT, created_at_ns INTEGER NOT NULL,
                updated_at_ns INTEGER NOT NULL, expires_at_ns INTEGER NOT NULL) WITHOUT ROWID""")
            db.execute("""CREATE TABLE IF NOT EXISTS attempt_owners (
                operation_id TEXT PRIMARY KEY, owner_human_id TEXT NOT NULL)""")
            db.execute("CREATE TABLE IF NOT EXISTS status_revision (revision INTEGER NOT NULL)")
            db.execute("INSERT INTO status_revision SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM status_revision)")
            db.execute("CREATE INDEX IF NOT EXISTS open_logins ON attempts(account_id) "
                       "WHERE state IN ('starting','waiting')")
            db.execute("CREATE INDEX IF NOT EXISTS recent_logins ON login_receipts(created_at_ns DESC,operation_id)")
            db.execute("""CREATE INDEX IF NOT EXISTS unpacked_cancellations ON cancellations(operation_id)
                          WHERE typeof(result)='text' AND instr(result,'"known"')>0""")
            db.execute("CREATE INDEX IF NOT EXISTS settled_attempts ON attempts(operation_id) "
                       "WHERE state NOT IN ('starting','waiting','unknown')")
            if db.execute("UPDATE attempts SET state='unknown',reason='core_restarted',updated_at_ns=? "
                          "WHERE state IN ('starting','waiting')", (self._clock(),)).rowcount:
                db.execute("UPDATE status_revision SET revision=revision+1")

        self.compact()

    def compact(self):
        """Pack settled rows in small transactions. Unknown attempts retain their original state."""
        if headroom(self.root)["admission_closed"]:
            return
        with self._lock, self._database() as db:
            settled = db.execute("SELECT operation_id FROM attempts "
                                 "WHERE state NOT IN ('starting','waiting','unknown') LIMIT 128").fetchall()
            db.executemany("INSERT INTO login_receipts SELECT * FROM attempts WHERE operation_id=?", settled)
            db.executemany("DELETE FROM attempts WHERE operation_id=?", settled)
            rows = db.execute("SELECT operation_id,result FROM cancellations WHERE typeof(result)='text' "
                              """AND instr(result,'"known"')>0 LIMIT 128""").fetchall()
            for row in rows:
                if json.loads(row["result"])["status"] == "known":
                    db.execute("UPDATE cancellations SET result=? WHERE operation_id=?",
                               (zlib.compress(row["result"].encode("ascii")), row["operation_id"]))

    @staticmethod
    def _attempt(db, operation_id):
        return db.execute("SELECT * FROM attempts WHERE operation_id=? UNION ALL "
                          "SELECT * FROM login_receipts WHERE operation_id=?", (operation_id, operation_id)).fetchone()

    @staticmethod
    def _owner_of(db, operation_id):
        row = db.execute("SELECT owner_human_id FROM attempt_owners WHERE operation_id=?",
                         (operation_id,)).fetchone()
        return None if row is None else row["owner_human_id"]

    def _owned_by(self, db, operation_id, owner_human_id, default_owner_id=None):
        if owner_human_id is None:
            return True
        fallback = self._default_owner_id if default_owner_id is None else default_owner_id
        actual = self._owner_of(db, operation_id)
        effective = actual if actual is not None else fallback
        return effective == owner_human_id

    @contextmanager
    def _database(self):
        _private(self._path)
        check_sqlite_sidecars(self._path)
        database = sqlite3.connect(self._path, timeout=sqlite_busy_timeout(5))
        database.row_factory = sqlite3.Row
        try:
            database.execute("PRAGMA synchronous=FULL")
            with database:
                yield database
        finally:
            database.close()

    def _view(self, row, *, include_url=False):
        result = dict(row)
        live = self._live.get(row["operation_id"])
        if include_url and row["state"] == "waiting" and live is not None:
            result.update(device_code=live.device_code, verification_uri=live.verification_uri)
        return result

    def lookup(self, operation_id, *, include_url=False, owner_human_id=None, default_owner_id=None):
        if not _identifier(operation_id):
            return _reply("rejected", reason="invalid_operation_id")
        with self._lock, self._database() as db:
            row = self._attempt(db, operation_id)
            if row is None or not self._owned_by(db, operation_id, owner_human_id, default_owner_id):
                return _reply("unknown", reason="login_attempt_not_found")
            return _reply("known", self._view(row, include_url=include_url))

    def status_window(self, *, start=0, limit=128, target=None, owner_human_id=None, default_owner_id=None):
        with self._lock, self._database() as db:
            db.execute("BEGIN")
            if target:
                item = self._attempt(db, target)
                rows = ([dict(item)]
                        if item and self._owned_by(db, target, owner_human_id, default_owner_id) else [])
                total = len(rows)
            elif owner_human_id is None:
                total = db.execute("SELECT (SELECT count(*) FROM attempts)+"
                                   "(SELECT count(*) FROM login_receipts)").fetchone()[0]
                rows = [dict(row) for row in db.execute(
                    "SELECT * FROM (SELECT * FROM attempts UNION ALL SELECT * FROM login_receipts) "
                    "ORDER BY state IN ('starting','waiting') DESC,state='unknown' DESC,"
                    "created_at_ns DESC,operation_id LIMIT ? OFFSET ?", (limit, start))]
            else:
                all_rows = [dict(row) for row in db.execute(
                    "SELECT * FROM (SELECT * FROM attempts UNION ALL SELECT * FROM login_receipts) "
                    "ORDER BY state IN ('starting','waiting') DESC,state='unknown' DESC,"
                    "created_at_ns DESC,operation_id")
                    if self._owned_by(db, row["operation_id"], owner_human_id, default_owner_id)]
                total = len(all_rows)
                rows = all_rows[start:start + limit]
            return rows, total, db.execute("SELECT revision FROM status_revision").fetchone()[0]

    def snapshot(self):
        return self.status_window()[0]

    def busy(self, account_id):
        """Cancellation settles before the old worker releases its profile."""
        with self._lock:
            return any(item["account_id"] == account_id for item in self._workers.values())

    def begin(self, operation_id, account_id, *, allow_plaintext=False, owner_human_id=None):
        if not _identifier(operation_id) or not _identifier(account_id):
            return _reply("rejected", reason="invalid_identifier")
        if owner_human_id is not None and not _identifier(owner_human_id):
            return _reply("rejected", reason="invalid_identifier")
        with self._lock:
            with self._database() as db:
                prior = self._attempt(db, operation_id)
                if prior:
                    existing_owner = self._owner_of(db, operation_id)
                    if prior["account_id"] != account_id or (
                            owner_human_id is not None and existing_owner not in (None, owner_human_id)):
                        return _reply("rejected", reason="operation_id_conflict")
                    return _reply("known", self._view(prior, include_url=True))
                if db.execute("SELECT 1 FROM cancellations WHERE operation_id=?", (operation_id,)).fetchone():
                    return _reply("rejected", reason="operation_id_conflict")
                if self._closed:
                    return _reply("rejected", reason="sign_in_stopping")
                if (self.busy(account_id)
                        or db.execute("SELECT 1 FROM attempts WHERE account_id=? AND state IN "
                                      "('starting','waiting')", (account_id,)).fetchone()):
                    return _reply("rejected", reason="login_already_pending")
                if headroom(self.root, reserve=RESERVE + 65536 * (len(self._workers) + 1))["admission_closed"]:
                    return _reply("rejected", reason="login_storage_headroom")
                now = self._clock()
                db.execute("UPDATE status_revision SET revision=revision+1")
                db.execute("INSERT INTO attempts VALUES (?,?,'starting',NULL,?,?,?)",
                           (operation_id, account_id, now, now,
                            now + int(self._timeout * 1_000_000_000)))
                if owner_human_id is not None:
                    db.execute("INSERT INTO attempt_owners VALUES (?,?)", (operation_id, owner_human_id))
            worker = threading.Thread(target=self._run, args=(operation_id, account_id, allow_plaintext),
                                      name="reef-sign-in", daemon=True)
            self._workers[operation_id] = {"thread": worker, "account_id": account_id}
            try:
                worker.start()
            except Exception:
                self._workers.pop(operation_id, None)
                self._record(operation_id, "failed", "login_start_failed")
            return self.lookup(operation_id, include_url=True)

    @staticmethod
    def _cancel_receipt(row):
        raw = row["result"]
        return json.loads(zlib.decompress(raw) if isinstance(raw, bytes) else raw)

    def cancellation(self, operation_id):
        """Inspect an existing cancellation without attempting any login effect."""
        with self._lock, self._database() as db:
            row = db.execute("SELECT * FROM cancellations WHERE operation_id=?", (operation_id,)).fetchone()
            if row:
                return row["target_operation_id"], self._cancel_receipt(row)
            return None

    def cancel(self, operation_id, target_operation_id, *, owner_human_id=None, default_owner_id=None):
        if not _identifier(operation_id) or not _identifier(target_operation_id):
            return _reply("rejected", reason="invalid_identifier")
        with self._lock:
            with self._database() as db:
                prior = db.execute("SELECT * FROM cancellations WHERE operation_id=?", (operation_id,)).fetchone()
                if prior:
                    if prior["target_operation_id"] != target_operation_id:
                        return _reply("rejected", reason="operation_id_conflict")
                    if not self._owned_by(db, target_operation_id, owner_human_id, default_owner_id):
                        return _reply("unknown", reason="login_attempt_not_found")
                    return self._cancel_receipt(prior)
                if self._attempt(db, operation_id):
                    return _reply("rejected", reason="operation_id_conflict")
                row = self._attempt(db, target_operation_id)
                if row is None or not self._owned_by(db, target_operation_id, owner_human_id, default_owner_id):
                    return _reply("unknown", reason="login_attempt_not_found")
                # Record the cancellation identity before making its live effect.
                provisional = _reply("unknown", reason="cancellation_unconfirmed")
                db.execute("INSERT INTO cancellations VALUES (?,?,?)",
                           (operation_id, target_operation_id, json.dumps(provisional)))
            reason = "login_already_finished"
            if row["state"] in _PENDING:
                attempt = self._live.get(target_operation_id)
                if attempt is None or attempt.cancel():
                    self._record(target_operation_id, "cancelled", "login_cancelled")
                    reason = None
                else:
                    reason = "login_completion_pending"
            result = self.lookup(target_operation_id)["result"]
            result["cancel_operation_id"] = operation_id
            reply = _reply("known", result, reason)
            with self._database() as db:
                db.execute("UPDATE cancellations SET result=? WHERE operation_id=?",
                           (zlib.compress(json.dumps(reply, separators=(",", ":")).encode("ascii")), operation_id))
            return reply

    def _record(self, operation_id, state, reason=None):
        with self._database() as db:
            db.execute("UPDATE status_revision SET revision=revision+1")
            db.execute("UPDATE attempts SET state=?,reason=?,updated_at_ns=? WHERE operation_id=?",
                       (state, reason, self._clock(), operation_id))
            if state not in _PENDING and state != "unknown":
                db.execute("INSERT INTO login_receipts SELECT * FROM attempts WHERE operation_id=?", (operation_id,))
                db.execute("DELETE FROM attempts WHERE operation_id=?", (operation_id,))

    def _run(self, operation_id, account_id, allow_plaintext):
        attempt = None
        committed = False
        state, reason = "unknown", "login_unconfirmed"
        try:
            access = self._access(account_id)
            attempt = (access.begin_login(allow_plaintext=True) if allow_plaintext is True
                       else access.begin_login())
            with self._lock:
                current = self.lookup(operation_id)["result"]
                if self._closed or current["state"] == "cancelled":
                    attempt.cancel()
                    state, reason = "cancelled", "login_cancelled"
                    return
                self._live[operation_id] = attempt
                self._record(operation_id, "waiting")
                remaining = max(0, (current["expires_at_ns"] - self._clock()) / 1_000_000_000)
            result = attempt.finish(timeout_seconds=remaining)
            if type(result) is not dict or result.get("state") != "ready":
                raise RefreshUnknown("login_unconfirmed")
            committed = True
            self._success(account_id)
            state, reason = "succeeded", None
        except AuthRequired as error:
            code = str(error)
            if code == "login_cancelled":
                state, reason = "cancelled", code
            elif code == "login_callback_timeout":
                state, reason = "timed_out", code
            else:
                state, reason = "failed", code if code in _FAILURES else "login_authorization_failed"
        except (KeyError, ValueError, PermissionError):
            state, reason = "failed", "account_unavailable"
        except RefreshUnknown:
            state, reason = "unknown", "login_unconfirmed"
        except Exception:
            state, reason = "unknown", "login_unconfirmed"
        finally:
            if attempt is not None:
                attempt.close()
            with self._lock:
                try:
                    current = self.lookup(operation_id)["result"]
                    if current["state"] == "cancelled":
                        state, reason = "cancelled", "login_cancelled"
                    elif committed and state != "succeeded":
                        state, reason = "unknown", "account_registration_unconfirmed"
                    self._record(operation_id, state, reason)
                finally:
                    self._live.pop(operation_id, None)
                    self._workers.pop(operation_id, None)

    def close(self):
        with self._lock:
            self._closed = True
            for attempt in self._live.values():
                attempt.cancel()
            workers = [item["thread"] for item in self._workers.values()]
        for worker in workers:
            worker.join()
