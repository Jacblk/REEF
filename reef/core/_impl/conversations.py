"""Private messages, per-member retention and durable wake identities.

The caller supplies a trusted principal. This store never authenticates a
caller-provided identity, starts a model, or treats a saved message as a reply.
"""

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import threading
import time

from reef._foundation import canonical, digest, safe_directory


HISTORY_BYTES = 1_073_741_824
HISTORY_NS = 168 * 3600 * 1_000_000_000
RECEIPT_NS = 30 * 86400 * 1_000_000_000
MESSAGE_BYTES = 8192
ATTRIBUTED_BYTES = 4096
_ID = re.compile(r"[0-9a-f]{32}\Z")
_REASON = re.compile(r"[a-z0-9_]{1,100}\Z")
_UNRESOLVED = frozenset({"pending", "dispatching", "admitted", "running", "held", "unknown"})


def _identifier(value):
    if type(value) is not str or _ID.fullmatch(value) is None:
        raise ValueError("A stable conversation identity is required")
    return value


def _reply(status, result=None, reason=None):
    return {"status": status, "result": result, "reason": reason}


def _private(path, *, directory=False):
    observed = path.lstat()
    if (path.is_symlink() or (not directory and observed.st_nlink != 1)
            or not (stat.S_ISDIR(observed.st_mode) if directory else stat.S_ISREG(observed.st_mode))):
        raise PermissionError("Redirected conversation storage")
    if os.name == "posix" and (observed.st_uid != os.geteuid() or observed.st_mode & 0o077):
        raise PermissionError("Conversation storage must be owner-private")


class ConversationStore:
    """One transaction orders retention, physical admission and original receipts.

    ``history_bytes`` bounds each member's logical history. Every association is
    charged the complete serialized message envelope plus 4096 attributed bytes
    for its retention row, metadata and indexes. Stable conversation identities
    and original-operation receipts have their own finite control allowance.
    SQLite page occupancy and filesystem headroom are checked independently.
    No body is retained in the control records.
    """

    def __init__(self, root, *, human_id, member_available, clock=time.time_ns,
                 history_bytes=HISTORY_BYTES, physical_bytes=16 * 1024**3,
                 headroom_bytes=128 * 1024**2, control_bytes=128 * 1024**2,
                 max_receipts=262144, disk_free=None):
        self.root = safe_directory(root)
        self.human_id = _identifier(human_id)
        if not callable(member_available) or not callable(clock):
            raise ValueError("Conversation authority and clock are required")
        for value, minimum in ((history_bytes, 1), (physical_bytes, 131072),
                               (headroom_bytes, 0), (control_bytes, 4096), (max_receipts, 1)):
            if type(value) is not int or value < minimum:
                raise ValueError("Invalid conversation capacity")
        self.member_available, self.clock = member_available, clock
        self._local = threading.local()
        self.history_bytes, self.physical_bytes = history_bytes, physical_bytes
        self.headroom_bytes, self.control_bytes = headroom_bytes, control_bytes
        self.max_receipts = max_receipts
        self.disk_free = disk_free or (lambda: shutil.disk_usage(self.root).free)
        folder = self.root / "conversations"
        folder.mkdir(mode=0o700, exist_ok=True)
        safe_directory(folder)
        _private(folder, directory=True)
        self.path = folder / "messages.sqlite3"
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(descriptor)
        with self._database() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS settings (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), value TEXT NOT NULL)""")
            value = canonical({"version": 1, "human_id": human_id, "history_bytes": history_bytes,
                "physical_bytes": physical_bytes, "headroom_bytes": headroom_bytes,
                "control_bytes": control_bytes, "max_receipts": max_receipts})
            old = db.execute("SELECT value FROM settings WHERE singleton=1").fetchone()
            if old is not None and old[0] != value:
                raise ValueError("Conversation custody settings differ from their original store")
            db.execute("INSERT OR IGNORE INTO settings VALUES (1,?)", (value,))
            db.execute("""CREATE TABLE IF NOT EXISTS conversations (
                conversation_id TEXT PRIMARY KEY, human_id TEXT NOT NULL,
                member_id TEXT NOT NULL UNIQUE, created_ns INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS receipts (
                operation_id TEXT PRIMARY KEY, actor TEXT NOT NULL, kind TEXT NOT NULL,
                fingerprint TEXT NOT NULL, response TEXT NOT NULL, created_ns INTEGER NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS receipt_age ON receipts(kind,created_ns)")
            db.execute("""CREATE TABLE IF NOT EXISTS messages (
                sequence INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT NOT NULL UNIQUE,
                conversation_id TEXT NOT NULL, author_id TEXT NOT NULL, body TEXT NOT NULL,
                accepted_ns INTEGER NOT NULL, expires_ns INTEGER NOT NULL,
                charge INTEGER NOT NULL, operation_id TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS message_conversation ON messages(conversation_id, sequence)")
            db.execute("""CREATE TABLE IF NOT EXISTS retention (
                member_id TEXT NOT NULL, message_id TEXT NOT NULL, charge INTEGER NOT NULL,
                PRIMARY KEY(member_id,message_id))""")
            db.execute("CREATE INDEX IF NOT EXISTS retention_message ON retention(message_id)")
            db.execute("""CREATE TABLE IF NOT EXISTS wakes (
                message_id TEXT PRIMARY KEY, send_operation_id TEXT NOT NULL,
                target_id TEXT, operation_id TEXT,
                state TEXT NOT NULL, reason TEXT, updated_ns INTEGER NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS wake_operation ON wakes(operation_id)")

    @contextmanager
    def _database(self):
        current = getattr(self._local, "database", None)
        if current is not None:
            yield current
            return
        _private(self.path)
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = Path(str(self.path) + suffix)
            if sidecar.exists() or sidecar.is_symlink():
                _private(sidecar)
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA auto_vacuum=FULL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA synchronous=FULL")
            page = db.execute("PRAGMA page_size").fetchone()[0]
            db.execute("PRAGMA max_page_count=" + str(self.physical_bytes // page))
            db.execute("BEGIN IMMEDIATE")
            self._local.database = db
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            self._local.database = None
            db.close()

    @contextmanager
    def admission(self, actor):
        """Order a bounded source check with retention changes, never network I/O.

        Callers that also hold memory admission acquire memory first, then this
        lock. Nested reads on this store reuse the transaction. Admission is not
        a promise that a source remains readable after its wall-clock expiry.
        """
        if not self._actor(actor):
            raise PermissionError("Conversation source principal is unavailable")
        with self._database() as db:
            self._prune(db)
            yield

    def _actor(self, actor):
        _identifier(actor)
        return actor == self.human_id or self.member_available(actor)

    def _conversation(self, db, actor, conversation_id):
        _identifier(conversation_id)
        row = db.execute("SELECT * FROM conversations WHERE conversation_id=?", (conversation_id,)).fetchone()
        if row is None or actor not in (row["human_id"], row["member_id"]):
            return None
        return row

    @staticmethod
    def _view(row):
        return {"conversation_id": row["conversation_id"], "kind": "private",
                "human_id": row["human_id"], "member_id": row["member_id"],
                "created_ns": row["created_ns"]}

    def _original(self, db, actor, operation_id, fingerprint):
        row = db.execute("SELECT * FROM receipts WHERE operation_id=?", (operation_id,)).fetchone()
        if row is None:
            return None
        if row["actor"] != actor or row["fingerprint"] != fingerprint:
            return _reply("rejected", reason="operation_conflict")
        result = json.loads(row["response"])
        if isinstance(result.get("result"), dict):
            result["result"]["created"] = False
        return result

    @staticmethod
    def _wake(row):
        return {"state": row["state"], "reason": row["reason"],
                "operation_id": row["operation_id"], "member_id": row["target_id"]}

    def _refresh_receipt(self, db, message_id, wake):
        receipt = db.execute("""SELECT r.* FROM receipts r JOIN wakes w ON
            w.send_operation_id=r.operation_id WHERE w.message_id=?""", (message_id,)).fetchone()
        if receipt is not None:
            response = json.loads(receipt["response"])
            response["result"]["wake"] = wake
            db.execute("UPDATE receipts SET response=? WHERE operation_id=?",
                       (canonical(response), receipt["operation_id"]))

    def _prune(self, db):
        expired = db.execute("SELECT message_id FROM messages WHERE expires_ns<=?", (self.clock(),)).fetchall()
        for row in expired:
            db.execute("DELETE FROM retention WHERE message_id=?", (row[0],))
        db.execute("DELETE FROM messages WHERE NOT EXISTS (SELECT 1 FROM retention WHERE retention.message_id=messages.message_id)")
        # Keep bounded, body-free original identities after detailed terminal
        # receipts expire. Forgetting an ID would make an old send replayable.
        old = db.execute("""SELECT r.*,w.state,w.operation_id AS wake_id,w.target_id FROM receipts r
            JOIN wakes w ON w.send_operation_id=r.operation_id WHERE r.kind='send' AND r.created_ns<?""",
            (self.clock() - RECEIPT_NS,)).fetchall()
        for row in old:
            if row["state"] in _UNRESOLVED:
                continue
            original = json.loads(row["response"])["result"]
            minimal = {key: original[key] for key in ("operation_id", "conversation_id", "message_id", "author_id",
                       "accepted_ns", "expires_ns")}
            minimal.update({"expired": True, "created": False,
                "wake": {"state": row["state"], "operation_id": row["wake_id"],
                         "member_id": row["target_id"], "reason": "receipt_details_expired"}})
            db.execute("UPDATE receipts SET kind='send_tombstone',response=? WHERE operation_id=?",
                       (canonical(_reply("known", minimal)), row["operation_id"]))
            db.execute("UPDATE wakes SET reason='receipt_details_expired' WHERE message_id=?",
                       (original["message_id"],))

    @staticmethod
    def _reference(row):
        return {"source_id": "conversation:" + row["conversation_id"] + ":" + row["message_id"],
                "revision": "1", "content_sha256": hashlib.sha256(row["body"].encode("utf8")).hexdigest()}

    def _message(self, db, row):
        wake = db.execute("SELECT * FROM wakes WHERE message_id=?", (row["message_id"],)).fetchone()
        item = {key: row[key] for key in ("sequence", "message_id", "conversation_id",
                "author_id", "body", "accepted_ns", "expires_ns")}
        item["wake"] = self._wake(wake)
        item["source_ref"] = self._reference(row)
        return item

    def _physical_available(self, db, extra):
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        unused = db.execute("PRAGMA freelist_count").fetchone()[0]
        page = db.execute("PRAGMA page_size").fetchone()[0]
        occupied = (pages - unused) * page
        # Admission reserves rollback-journal growth as well as database growth.
        # PRAGMA max_page_count independently enforces the final file bound.
        return (occupied + extra <= self.physical_bytes - 65536
                and self.disk_free() >= self.headroom_bytes + pages * page + extra)

    @staticmethod
    def _used(db, actor):
        return db.execute("SELECT COALESCE(SUM(charge),0) FROM retention WHERE member_id=?", (actor,)).fetchone()[0]

    def _make_room(self, db, actor, charge):
        used = self._used(db, actor)
        if charge > self.history_bytes:
            return False
        if used + charge <= self.history_bytes:
            return True
        candidates = db.execute("""SELECT r.message_id,r.charge FROM retention r
            JOIN messages m ON m.message_id=r.message_id
            LEFT JOIN wakes w ON w.message_id=r.message_id
            WHERE r.member_id=? AND (w.state IS NULL OR w.state NOT IN ('pending','dispatching','unknown'))
            ORDER BY m.accepted_ns,m.sequence""", (actor,)).fetchall()
        if used + charge - sum(row[1] for row in candidates) > self.history_bytes:
            return False
        for row in candidates:
            db.execute("DELETE FROM retention WHERE member_id=? AND message_id=?", (actor, row[0]))
            used -= row[1]
            if used + charge <= self.history_bytes:
                return True
        return False

    def _control_available(self, db, extra=2048):
        count, used = db.execute("SELECT COUNT(*), COALESCE(SUM(length(response)+512),0) FROM receipts").fetchone()
        identities = db.execute("SELECT COUNT(*) FROM conversations").fetchone()[0] * 4096
        return count < self.max_receipts and used + identities + extra <= self.control_bytes

    def _record(self, db, actor, kind, operation_id, fingerprint, response):
        db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?)",
            (operation_id, actor, kind, fingerprint, canonical(response), self.clock()))

    def open_private(self, actor, member_id, operation_id):
        _identifier(member_id)
        _identifier(operation_id)
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        if actor != self.human_id:
            if member_id != self.human_id:
                return _reply("rejected", reason="conversation_access_unavailable")
            member_id = actor
        if member_id == self.human_id or not self.member_available(member_id):
            return _reply("rejected", reason="member_unavailable")
        fingerprint = digest(["open_private", actor, member_id])
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            if not self._control_available(db, 6144):
                return _reply("rejected", reason="conversation_control_capacity_unavailable")
            conversation = digest([self.human_id, member_id, "private"])[0:32]
            db.execute("INSERT OR IGNORE INTO conversations VALUES (?,?,?,?)",
                (conversation, self.human_id, member_id, self.clock()))
            row = self._conversation(db, actor, conversation)
            result = _reply("known", {**self._view(row), "operation_id": operation_id, "created": True})
            self._record(db, actor, "open", operation_id, fingerprint, result)
            return result

    def list(self, actor, *, cursor=""):
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        if type(cursor) is not str:
            raise ValueError("Invalid conversation cursor")
        if cursor:
            _identifier(cursor)
        with self._database() as db:
            rows = db.execute("""SELECT * FROM conversations WHERE
                (human_id=? OR member_id=?) AND conversation_id>? ORDER BY conversation_id LIMIT 33""",
                (actor, actor, cursor)).fetchall()
            visible = rows[:32]
            return _reply("known", {"conversations": [self._view(row) for row in visible],
                "next_cursor": visible[-1]["conversation_id"] if len(rows) > 32 else None})

    def send(self, actor, conversation_id, body, operation_id):
        _identifier(operation_id)
        if (type(body) is not str or not body.strip() or "\x00" in body
                or len(canonical(body).encode("ascii")) > MESSAGE_BYTES * 2):
            raise ValueError("A bounded nonempty message is required")
        try:
            if len(body.encode("utf8")) > MESSAGE_BYTES:
                raise ValueError("Message is too large")
        except UnicodeError as error:
            raise ValueError("Invalid message encoding") from error
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        fingerprint = digest(["send", actor, conversation_id, body])
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            conversation = self._conversation(db, actor, conversation_id)
            if conversation is None:
                return _reply("rejected", reason="conversation_access_unavailable")
            if not self._control_available(db, 4096):
                return _reply("unknown", reason="conversation_control_capacity_unavailable")
            self._prune(db)
            accepted_ns = self.clock()
            message_id = digest(["message", actor, operation_id])[:32]
            envelope = {"message_id": message_id, "conversation_id": conversation_id,
                "author_id": actor, "body": body, "accepted_ns": accepted_ns,
                "expires_ns": accepted_ns + HISTORY_NS}
            charge = len(canonical(envelope).encode("ascii")) + ATTRIBUTED_BYTES
            recipients = []
            db.execute("SAVEPOINT retention_admission")
            for member in (conversation["human_id"], conversation["member_id"]):
                if not self._actor(member):
                    accepted, reason = False, "member_unavailable"
                else:
                    accepted = self._make_room(db, member, charge)
                    reason = None if accepted else "history_capacity_unavailable"
                recipients.append({"member_id": member,
                    "retention": "accepted" if accepted else "rejected", "reason": reason})
            self._prune(db)
            if not self._physical_available(db, charge * 2 + 16384):
                db.execute("ROLLBACK TO retention_admission")
                recipients = [{"member_id": item["member_id"], "retention": "rejected",
                               "reason": "history_physical_capacity_unavailable"} for item in recipients]
            db.execute("RELEASE retention_admission")
            if any(item["retention"] == "accepted" for item in recipients):
                db.execute("INSERT INTO messages(message_id,conversation_id,author_id,body,accepted_ns,expires_ns,charge,operation_id) VALUES (?,?,?,?,?,?,?,?)",
                    (message_id, conversation_id, actor, body, accepted_ns, accepted_ns + HISTORY_NS,
                     charge, operation_id))
                for item in recipients:
                    if item["retention"] == "accepted":
                        db.execute("INSERT INTO retention VALUES (?,?,?)", (item["member_id"], message_id, charge))
            wake_id = digest(["wake", message_id])[:32] if actor == self.human_id else None
            target = conversation["member_id"] if actor == self.human_id else None
            target_retained = any(item["member_id"] == target and item["retention"] == "accepted" for item in recipients)
            state = ("pending" if target_retained else "refused") if wake_id else "not_requested"
            reason = "target_retention_unavailable" if wake_id and not target_retained else None
            db.execute("INSERT INTO wakes VALUES (?,?,?,?,?,?,?)",
                (message_id, operation_id, target, wake_id, state, reason, accepted_ns))
            wake = {"state": state, "reason": reason, "operation_id": wake_id, "member_id": target}
            result = _reply("known", {"operation_id": operation_id, "conversation_id": conversation_id,
                "message_id": message_id, "author_id": actor, "accepted_ns": accepted_ns,
                "expires_ns": accepted_ns + HISTORY_NS, "logical_bytes": charge,
                "recipients": recipients, "wake": wake, "created": True})
            self._record(db, actor, "send", operation_id, fingerprint, result)
            return result

    def lookup(self, actor, operation_id):
        _identifier(operation_id)
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        with self._database() as db:
            self._prune(db)
            row = db.execute("SELECT * FROM receipts WHERE operation_id=? AND actor=?", (operation_id, actor)).fetchone()
            if row is None:
                return _reply("unknown", reason="operation_not_found")
            result = json.loads(row["response"])
            result["result"]["created"] = False
            return result

    def history(self, actor, conversation_id, *, before=None, limit=32, max_bytes=24000):
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        if (type(limit) is not int or not 1 <= limit <= 64
                or before is not None and (type(before) is not int or before < 1)
                or type(max_bytes) is not int or not 20000 <= max_bytes <= 100000):
            raise ValueError("Invalid history page")
        with self._database() as db:
            if self._conversation(db, actor, conversation_id) is None:
                return _reply("rejected", reason="conversation_access_unavailable")
            self._prune(db)
            rows = db.execute("""SELECT m.* FROM messages m JOIN retention r ON r.message_id=m.message_id
                WHERE r.member_id=? AND m.conversation_id=? AND (? IS NULL OR m.sequence<?)
                ORDER BY m.sequence DESC LIMIT ?""", (actor, conversation_id, before, before, limit + 1)).fetchall()
            result = {"conversation_id": conversation_id, "messages": [], "next_before": None,
                      "observed_at_ns": self.clock()}
            for row in rows[:limit]:
                result["messages"].append(self._message(db, row))
                result["next_before"] = row["sequence"]
                if len(canonical(_reply("known", result)).encode("ascii")) > max_bytes:
                    result["messages"].pop()
                    break
            more = len(rows) > len(result["messages"])
            result["next_before"] = result["messages"][-1]["sequence"] if more and result["messages"] else None
            result["messages"].reverse()
            return _reply("known", result)

    def claim_wake(self, message_id):
        _identifier(message_id)
        with self._database() as db:
            self._prune(db)
            row = db.execute("SELECT * FROM wakes WHERE message_id=?", (message_id,)).fetchone()
            if row is None:
                return _reply("unknown", reason="message_not_found")
            claimed = row["state"] == "pending"
            if claimed:
                retained = db.execute("SELECT 1 FROM retention WHERE member_id=? AND message_id=?",
                                      (row["target_id"], message_id)).fetchone()
                state, reason = ("dispatching", None) if retained else ("refused", "message_expired")
                db.execute("UPDATE wakes SET state=?,reason=?,updated_ns=? WHERE message_id=?",
                           (state, reason, self.clock(), message_id))
                row = db.execute("SELECT * FROM wakes WHERE message_id=?", (message_id,)).fetchone()
                claimed = state == "dispatching"
                self._refresh_receipt(db, message_id, self._wake(row))
            return _reply("known", {"claimed": claimed, "wake": self._wake(row)})

    def mark_wake(self, message_id, state, *, reason=None, operation_id=None):
        _identifier(message_id)
        if (state not in {"admitted", "refused", "unknown", "running", "held", "ended"}
                or reason is not None and (type(reason) is not str or _REASON.fullmatch(reason) is None)):
            raise ValueError("Invalid wake observation")
        with self._database() as db:
            row = db.execute("SELECT * FROM wakes WHERE message_id=?", (message_id,)).fetchone()
            if row is None:
                return _reply("unknown", reason="message_not_found")
            if operation_id != row["operation_id"]:
                return _reply("rejected", reason="wake_operation_conflict")
            if row["state"] in {"refused", "ended", "not_requested"}:
                return _reply("known", {"wake": self._wake(row)})
            if state == "admitted" and row["state"] != "dispatching":
                return _reply("known", {"wake": self._wake(row)})
            if row["state"] == "pending" and state != "unknown":
                return _reply("rejected", reason="wake_not_claimed")
            db.execute("UPDATE wakes SET state=?,reason=?,updated_ns=? WHERE message_id=?",
                       (state, reason, self.clock(), message_id))
            row = db.execute("SELECT * FROM wakes WHERE message_id=?", (message_id,)).fetchone()
            wake = self._wake(row)
            self._refresh_receipt(db, message_id, wake)
            return _reply("known", {"wake": wake})

    def observe_activity(self, member_id, wake_operation_id, state, reason=None):
        """Observe the original activity; this cannot create a wake or dispatch."""
        _identifier(member_id)
        _identifier(wake_operation_id)
        mapped = {"completed": "ended", "failed": "ended", "cancelled": "ended",
                  "auth_required": "held", "waiting_permission": "held"}.get(state, state)
        if mapped not in {"ended", "held", "unknown"}:
            raise ValueError("Invalid original activity observation")
        with self._database() as db:
            row = db.execute("SELECT message_id FROM wakes WHERE target_id=? AND operation_id=?",
                             (member_id, wake_operation_id)).fetchone()
            if row is None:
                return _reply("known", {"observed": False})
            result = self.mark_wake(row[0], mapped, reason=reason, operation_id=wake_operation_id)
            if result.get("result") is not None:
                result["result"]["observed"] = True
            return result

    def recover_wakes(self):
        """Fence interrupted handoff without inferring execution or retrying it."""
        with self._database() as db:
            rows = db.execute("SELECT * FROM wakes WHERE state IN ('pending','dispatching')").fetchall()
            for row in rows:
                db.execute("UPDATE wakes SET state='unknown',reason='wake_handoff_interrupted',updated_ns=? WHERE message_id=?",
                           (self.clock(), row["message_id"]))
                current = db.execute("SELECT * FROM wakes WHERE message_id=?", (row["message_id"],)).fetchone()
                self._refresh_receipt(db, row["message_id"], self._wake(current))
            self._prune(db)
            return _reply("known", {"reconciled": len(rows)})

    def source(self, member_id, message_id):
        _identifier(message_id)
        if not self._actor(member_id):
            return _reply("rejected", reason="conversation_source_unavailable")
        with self._database() as db:
            self._prune(db)
            row = db.execute("""SELECT m.* FROM messages m JOIN retention r ON r.message_id=m.message_id
                WHERE r.member_id=? AND m.message_id=?""", (member_id, message_id)).fetchone()
            if row is None or self._conversation(db, member_id, row["conversation_id"]) is None:
                return _reply("rejected", reason="conversation_source_unavailable")
            result = {key: row[key] for key in ("message_id", "conversation_id", "author_id", "body",
                                              "accepted_ns", "expires_ns")}
            result.update(self._reference(row))
            result["source_ref"] = self._reference(row)
            return _reply("known", result)

    def context(self, member_id, wake_operation_id):
        """Resolve only the original human wake's currently readable conversation."""
        _identifier(wake_operation_id)
        if member_id == self.human_id or not self._actor(member_id):
            return _reply("rejected", reason="conversation_source_unavailable")
        with self._database() as db:
            self._prune(db)
            row = db.execute("""SELECT m.* FROM messages m
                JOIN wakes w ON w.message_id=m.message_id
                JOIN retention r ON r.message_id=m.message_id AND r.member_id=w.target_id
                WHERE w.operation_id=? AND w.target_id=?""", (wake_operation_id, member_id)).fetchone()
            if row is None:
                return _reply("rejected", reason="conversation_source_unavailable")
            conversation_id = row["conversation_id"]
            recent = db.execute("""SELECT m.* FROM messages m JOIN retention r ON r.message_id=m.message_id
                WHERE r.member_id=? AND m.conversation_id=? ORDER BY m.sequence DESC LIMIT 32""",
                (member_id, conversation_id)).fetchall()
            selected = {item["message_id"]: item for item in recent}
            selected[row["message_id"]] = row
            result = {"conversation_id": conversation_id,
                "messages": [self._message(db, item) for item in sorted(selected.values(), key=lambda item: item["sequence"])],
                "observed_at_ns": self.clock()}
            while (len(result["messages"]) > 32
                    or len(canonical(_reply("known", result)).encode("ascii")) > 24000):
                index = next(index for index, item in enumerate(result["messages"])
                             if item["message_id"] != row["message_id"])
                result["messages"].pop(index)
            return _reply("known", result)

    def wake_source_valid(self, member_id, operation_id):
        """Distinguish independent activity from an unavailable chat trigger.

        The minimal indexed wake identity remains after terminal receipt
        compaction, so an expired chat wake never becomes ordinary activity.
        """
        _identifier(member_id)
        _identifier(operation_id)
        with self._database() as db:
            self._prune(db)
            wake = db.execute("SELECT * FROM wakes WHERE operation_id=?", (operation_id,)).fetchone()
            if wake is None:
                return None
            if wake["target_id"] != member_id or not self._actor(member_id):
                return False
            row = db.execute("""SELECT m.conversation_id FROM messages m
                JOIN retention r ON r.message_id=m.message_id
                WHERE m.message_id=? AND r.member_id=? AND m.expires_ns>?""",
                (wake["message_id"], member_id, self.clock())).fetchone()
            return row is not None and self._conversation(db, member_id, row[0]) is not None

    def maintenance(self):
        """Reclaim expired bodies without creating activity or altering wake facts."""
        with self._database() as db:
            before = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            self._prune(db)
            after = db.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            return _reply("known", {"reclaimed_messages": before - after, "observed_at_ns": self.clock()})

    def snapshot_usage(self, actor):
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        with self._database() as db:
            self._prune(db)
            page = db.execute("PRAGMA page_size").fetchone()[0]
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            result = {"member_id": actor, "used_bytes": self._used(db, actor),
                "limit_bytes": self.history_bytes, "retention_seconds": HISTORY_NS // 1_000_000_000,
                "observed_at_ns": self.clock(), "charge_attribution_bytes": ATTRIBUTED_BYTES}
            if actor == self.human_id:
                result["physical"] = {"database_bytes": pages * page, "limit_bytes": self.physical_bytes,
                    "free_bytes": self.disk_free(), "headroom_bytes": self.headroom_bytes,
                    "control_limit_bytes": self.control_bytes, "max_receipts": self.max_receipts}
            return _reply("known", result)
