"""Private and group messages, membership intervals and durable wake identities.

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
from . import collaboration, conversation_storage


HISTORY_BYTES = 1_073_741_824
HISTORY_NS = 168 * 3600 * 1_000_000_000
RECEIPT_NS = 30 * 86400 * 1_000_000_000
MESSAGE_BYTES = 8192
ATTRIBUTED_BYTES = 4096
GROUP_MEMBERS = 32
PENDING_INVITATIONS = 256
_BATCH = 16
_ID = re.compile(r"[0-9a-f]{32}\Z")
_REASON = re.compile(r"[a-z0-9_]{1,100}\Z")
_DETAIL = re.compile(r"[A-Za-z0-9 .,:'\"_()/-]{1,120}\Z")
_MALFORMED = (
    "database disk image is malformed",
    "file is not a database",
    "malformed database schema",
)
_RELEASE = frozenset({"leave", "remove", "close", "revoke", "demote"})
_GROUP_RECEIPTS = frozenset({"group_create", "group_manage", "invitation_respond"})


class ConversationStoreMalformed(sqlite3.DatabaseError):
    """The conversations image cannot be read. Its bytes stay in place."""

    reason = "conversations_database_malformed"
    store = "conversations/messages.sqlite3"

    def __init__(self, detail=None):
        self.detail = detail if type(detail) is str and _DETAIL.fullmatch(detail) else None
        super().__init__(self.reason)

    def report(self):
        value = {"preserved": True, "reason": self.reason, "status": "rejected", "store": self.store}
        if self.detail is not None:
            value["detail"] = self.detail
        return value


def _sqlite_text(value):
    return " ".join(str(value).split())


def _malformed_phrase(value):
    text = _sqlite_text(value)
    for phrase in _MALFORMED:
        if phrase in text:
            return phrase
    return None


def _readonly_quick_check(path):
    database = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        return database.execute("PRAGMA quick_check").fetchall()
    finally:
        database.close()


def _assert_conversations_readable(path):
    """Refuse a torn image before any read-write open can journal over it.

    An empty file has never held a page, and a journal or WAL sidecar is
    SQLite's own crash recovery. Those stay on the normal open path. A
    non-empty image with no sidecar that fails ``quick_check`` is left
    byte-for-byte where the operator can still copy it.
    """
    if path.stat().st_size == 0 or any(Path(str(path) + suffix).exists()
                                        for suffix in ("-journal", "-wal", "-shm")):
        return
    try:
        rows = _readonly_quick_check(path)
    except sqlite3.DatabaseError as error:
        phrase = _malformed_phrase(error)
        if phrase is None:
            raise
        raise ConversationStoreMalformed(phrase) from error
    if rows == [("ok",)]:
        return
    cell = rows[0][0] if rows and rows[0] else ""
    detail = _malformed_phrase(cell)
    if detail is None:
        text = _sqlite_text(cell)
        detail = text if _DETAIL.fullmatch(text) else None
    raise ConversationStoreMalformed(detail)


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
    for its retention row, metadata and indexes. Check the shared filesystem
    before admitting growth. No body is retained in the control records.
    """

    def __init__(self, root, *, human_id, member_available, clock=time.time_ns,
                 history_bytes=HISTORY_BYTES, disk_free=None, fresh_id=None, external_reserve=None):

        self.root = safe_directory(root)
        self.human_id = _identifier(human_id)
        if not callable(member_available) or not callable(clock):
            raise ValueError("Conversation authority and clock are required")
        if fresh_id is not None and not callable(fresh_id):
            raise ValueError("Invalid wake operation ID issuer")
        self._fresh_id = fresh_id
        if type(history_bytes) is not int or history_bytes < 1:
            raise ValueError("Invalid conversation capacity")
        self.member_available, self.clock = member_available, clock
        self._local = threading.local()
        self.history_bytes = history_bytes
        self._external_reserve = external_reserve

        folder = self.root / "conversations"
        folder.mkdir(mode=0o700, exist_ok=True)
        safe_directory(folder)
        _private(folder, directory=True)
        self.path = folder / "messages.sqlite3"
        self.disk_free = disk_free or (lambda: shutil.disk_usage(self.path.parent).free)
        try:
            descriptor = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            created = False
        else:
            os.close(descriptor)
            created = True
        if not created:
            _private(self.path)
            _assert_conversations_readable(self.path)
        with self._database() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS settings (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), value TEXT NOT NULL)""")
            conversation_storage.configure(db, human_id, history_bytes)

            db.execute("""CREATE TABLE IF NOT EXISTS conversations (
                conversation_id TEXT PRIMARY KEY, human_id TEXT NOT NULL,
                member_id TEXT NOT NULL UNIQUE, created_ns INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS peer_chats (
                conversation_id TEXT PRIMARY KEY, first_id TEXT NOT NULL, second_id TEXT NOT NULL,
                created_ns INTEGER NOT NULL, first_allows INTEGER NOT NULL DEFAULT 0,
                second_allows INTEGER NOT NULL DEFAULT 0, UNIQUE(first_id,second_id))""")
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
            db.execute("""CREATE TABLE IF NOT EXISTS groups (
                conversation_id TEXT PRIMARY KEY, title TEXT NOT NULL, owner_id TEXT NOT NULL,
                created_ns INTEGER NOT NULL, state TEXT NOT NULL, version INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS group_members (
                conversation_id TEXT NOT NULL, member_id TEXT NOT NULL, generation INTEGER NOT NULL,
                membership_id TEXT NOT NULL UNIQUE, role TEXT NOT NULL, joined_ns INTEGER NOT NULL,
                joined_sequence INTEGER NOT NULL, left_ns INTEGER,
                PRIMARY KEY(conversation_id,member_id,generation))""")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS current_group_member ON "
                       "group_members(conversation_id,member_id) WHERE left_ns IS NULL")
            db.execute("""CREATE TABLE IF NOT EXISTS group_invitations (
                invitation_id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL, inviter_id TEXT NOT NULL,
                recipient_id TEXT NOT NULL, created_ns INTEGER NOT NULL, expires_ns INTEGER NOT NULL,
                state TEXT NOT NULL, decision_ns INTEGER)""")
            db.execute("CREATE INDEX IF NOT EXISTS invite_recipient ON group_invitations(recipient_id,invitation_id)")
            collaboration.ensure(db)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(messages)")}
            if "mentions" not in columns:
                db.execute("ALTER TABLE messages ADD COLUMN mentions TEXT NOT NULL DEFAULT '[]'")
            primary = [row["name"] for row in db.execute("PRAGMA table_info(wakes)") if row["pk"]]
            if primary == ["message_id"]:
                db.execute("ALTER TABLE wakes RENAME TO private_wakes_v1")
                db.execute("""CREATE TABLE wakes (
                    message_id TEXT NOT NULL, send_operation_id TEXT NOT NULL, target_id TEXT,
                    operation_id TEXT, state TEXT NOT NULL, reason TEXT, updated_ns INTEGER NOT NULL,
                    PRIMARY KEY(message_id,target_id))""")
                db.execute("INSERT INTO wakes SELECT * FROM private_wakes_v1")
                db.execute("DROP TABLE private_wakes_v1")
                db.execute("CREATE INDEX wake_operation ON wakes(operation_id)")
            conversation_storage.install(db)

    @contextmanager
    def _database(self):
        current = getattr(self._local, "database", None)
        if current is not None:
            yield current
            return
        _private(self.path)
        for suffix in ("-journal", "-wal", "-shm"):
            sidecar = Path(str(self.path) + suffix)
            try:
                _private(sidecar)
            except FileNotFoundError:
                # Another SQLite connection may remove its journal on commit.
                pass
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA auto_vacuum=FULL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            self._local.database = db
            self._local.pruned = False
            self._local.growth = False
            yield db
            if self._local.growth:
                conversation_storage.recheck(db, self.path, self.disk_free, self._external_reserve)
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
        if row is not None and actor in (row["human_id"], row["member_id"]):
            return row
        peer = db.execute("SELECT * FROM peer_chats WHERE conversation_id=?", (conversation_id,)).fetchone()
        if peer is not None:
            return self._peer_view(peer, actor)
        group = db.execute("SELECT * FROM groups WHERE conversation_id=?", (conversation_id,)).fetchone()
        member = self._membership(db, conversation_id, actor)
        if group is None or member is None:
            return None
        return {**dict(group), "kind": "group", "role": member["role"],
                "membership_id": member["membership_id"], "membership_generation": member["generation"],
                "joined_sequence": member["joined_sequence"]}

    def _peer_view(self, row, actor):
        parties = [row["first_id"], row["second_id"]]
        visible = bool(row["first_allows"] and row["second_allows"])
        observer = actor not in parties
        if observer and (actor != self.human_id or not visible):
            return None
        result = {"conversation_id": row["conversation_id"], "kind": "private",
                  "participant_ids": parties, "created_ns": row["created_ns"],
                  "human_visible": visible, "read_only": observer}
        if not observer:
            result["your_consent"] = bool(row["first_allows"] if actor == parties[0] else row["second_allows"])
        return result

    @staticmethod
    def _view(row):
        if "participant_ids" in row.keys():
            return row
        if "kind" in row.keys() and row["kind"] == "group":
            return {key: row[key] for key in ("conversation_id", "kind", "title", "owner_id", "state",
                    "version", "created_ns", "role", "membership_id", "membership_generation")}
        return {"conversation_id": row["conversation_id"], "kind": "private",
                "human_id": row["human_id"], "member_id": row["member_id"],
                "created_ns": row["created_ns"]}

    def _original(self, db, actor, operation_id, fingerprint):
        self._prune(db)
        row = db.execute("SELECT * FROM receipts WHERE operation_id=?", (operation_id,)).fetchone()
        if row is None:
            return None
        if row["actor"] != actor or row["fingerprint"] != fingerprint:
            return _reply("rejected", reason="operation_conflict")
        result = self._receipt_response(db, row)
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
            result = response["result"]
            if result.get("kind") == "group":
                result["wakes"] = [self._wake(row) for row in db.execute(
                    "SELECT * FROM wakes WHERE message_id=? AND operation_id IS NOT NULL ORDER BY target_id", (message_id,))]
            else:
                result["wake"] = wake
            db.execute("UPDATE receipts SET response=? WHERE operation_id=?",
                       (canonical(response), receipt["operation_id"]))

    def _prune(self, db):
        # Nested source checks use this same writer. Bound work per transaction
        # even if multiple capabilities are checked together. Reads also enforce
        # the exact deadline independently of how far cleanup has progressed.
        if self._local.pruned:
            return 0, False
        self._local.pruned = True
        self._expire_invitations(db)
        now = self.clock()
        more_offers = collaboration.expire(db, now, _BATCH)
        expired = db.execute("SELECT message_id FROM messages WHERE expires_ns<=? ORDER BY expires_ns LIMIT ?",
                             (now, _BATCH)).fetchall()
        for row in expired:
            db.execute("DELETE FROM retention WHERE message_id=?", (row[0],))
            db.execute("DELETE FROM messages WHERE message_id=?", (row[0],))
        # Keep bounded, body-free original identities after detailed terminal
        # receipts expire. Forgetting an ID would make an old send replayable.
        old = db.execute(f"""SELECT * FROM receipts r WHERE kind='send' AND created_ns<=?
            AND EXISTS (SELECT 1 FROM wakes w WHERE w.send_operation_id=r.operation_id)
            AND NOT EXISTS (SELECT 1 FROM wakes w WHERE w.send_operation_id=r.operation_id
                            AND w.{conversation_storage.UNSETTLED})
            ORDER BY created_ns LIMIT ?""", (now - RECEIPT_NS, _BATCH)).fetchall()
        for row in old:
            observations = db.execute("SELECT * FROM wakes WHERE send_operation_id=? ORDER BY target_id", (row["operation_id"],)).fetchall()
            if not observations:
                continue
            original = json.loads(row["response"])["result"]
            minimal = {key: original[key] for key in ("operation_id", "conversation_id", "message_id", "author_id",
                       "accepted_ns", "expires_ns")}
            minimal.update(expired=True, created=False)
            wakes = [{**self._wake(wake), "reason": "receipt_details_expired"} for wake in observations]
            if original.get("kind") == "group":
                minimal.update(kind="group", wakes=[wake for wake in wakes if wake["operation_id"] is not None])
            else:
                minimal["wake"] = wakes[0]
            db.execute("UPDATE receipts SET kind='send_tombstone',response=? WHERE operation_id=?",
                       (canonical(_reply("known", minimal)), row["operation_id"]))
            db.execute("UPDATE wakes SET reason='receipt_details_expired' WHERE message_id=?",
                       (original["message_id"],))
        groups = db.execute("SELECT * FROM receipts WHERE kind IN ('group_create','group_manage','invitation_respond') "
                            "AND created_ns<=? LIMIT ?", (now - HISTORY_NS, _BATCH)).fetchall()
        for row in groups:
            response = self._receipt_response(db, row, now)
            db.execute("UPDATE receipts SET kind='group_tombstone',response=? WHERE operation_id=?",
                       (canonical(response), row["operation_id"]))
        return len(expired), more_offers or any(len(rows) == _BATCH for rows in (expired, old, groups))

    def _receipt_response(self, db, row, now=None):
        response = json.loads(row["response"])
        now = self.clock() if now is None else now
        if (row["kind"] not in _GROUP_RECEIPTS or row["created_ns"] + HISTORY_NS > now
                or not isinstance(response.get("result"), dict)):
            return response
        original = response["result"]
        result = {key: original[key] for key in (
            "operation_id", "actor_id", "conversation_id", "kind", "version", "invitation_id",
            "state", "recipient_id", "membership_id", "membership_generation") if key in original}
        result.update(expired=True, created=False)
        if "invitation_id" in original:
            invitation = db.execute("SELECT state FROM group_invitations WHERE invitation_id=?",
                                    (original["invitation_id"],)).fetchone()
            if invitation is not None:
                result["state"] = invitation["state"]
        return {**response, "result": result}


    @staticmethod
    def _reference(row):
        return {"source_id": "conversation:" + row["conversation_id"] + ":" + row["message_id"],
                "revision": "1", "content_sha256": hashlib.sha256(row["body"].encode("utf8")).hexdigest()}

    def _message(self, db, row, actor=None):
        wakes = db.execute("SELECT * FROM wakes WHERE message_id=? ORDER BY target_id", (row["message_id"],)).fetchall()
        item = {key: row[key] for key in ("sequence", "message_id", "conversation_id",
                "author_id", "body", "accepted_ns", "expires_ns")}
        group = db.execute("SELECT 1 FROM groups WHERE conversation_id=?", (row["conversation_id"],)).fetchone()
        if group:
            item["mentions"] = json.loads(row["mentions"])
            item["wakes"] = [{key: self._wake(wake)[key] for key in ("member_id", "state", "reason")}
                for wake in wakes if wake["operation_id"] is not None and (actor == self.human_id or wake["target_id"] == actor)]
        else:
            item["wake"] = self._wake(wakes[0])
        item["source_ref"] = self._reference(row)
        return item

    def _storage_block(self, db, extra, changes=1):
        reason = conversation_storage.capacity(db, self.disk_free, self._external_reserve, extra, changes)["reason"]
        if not reason:
            self._local.growth = True
        return reason

    def _used(self, db, actor):
        return db.execute("SELECT coalesce(sum(r.charge),0) FROM retention r JOIN messages m "
                          "ON r.message_id=m.message_id WHERE r.member_id=? AND m.expires_ns>?",
                          (actor, self.clock())).fetchone()[0]

    def _make_room(self, db, actor, charge):
        used = self._used(db, actor)
        if charge > self.history_bytes:
            return False
        if used + charge <= self.history_bytes:
            return True
        candidates = db.execute("""SELECT r.message_id,r.charge FROM retention r
            JOIN messages m ON m.message_id=r.message_id
            WHERE r.member_id=? AND m.expires_ns>? AND NOT EXISTS (SELECT 1 FROM wakes w WHERE w.message_id=r.message_id
                AND w.state IN ('pending','dispatching','unknown'))
            ORDER BY m.accepted_ns,m.sequence LIMIT ?""",
            (actor, self.clock(), 1 + charge // ATTRIBUTED_BYTES)).fetchall()
        if used + charge - sum(row[1] for row in candidates) > self.history_bytes:
            return False
        for row in candidates:
            db.execute("DELETE FROM retention WHERE member_id=? AND message_id=?", (actor, row[0]))
            used -= row[1]
            if used + charge <= self.history_bytes:
                return True
        return False

    def _record(self, db, actor, kind, operation_id, fingerprint, response):
        db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?)",
            (operation_id, actor, kind, fingerprint, canonical(response), self.clock()))

    @staticmethod
    def _membership(db, conversation_id, actor):
        return db.execute("SELECT * FROM group_members WHERE conversation_id=? AND member_id=? "
                          "AND left_ns IS NULL", (conversation_id, actor)).fetchone()

    @staticmethod
    def _title(title):
        if type(title) is not str or not title.strip() or "\x00" in title:
            raise ValueError("A bounded group title is required")
        try:
            if len(title.encode("utf8")) > 128:
                raise ValueError("Group title is too large")
        except UnicodeError as error:
            raise ValueError("Invalid group title encoding") from error
        return title

    def _join(self, db, conversation_id, member_id, role, origin):
        generation = db.execute("SELECT COALESCE(MAX(generation),0)+1 FROM group_members "
                                "WHERE conversation_id=? AND member_id=?", (conversation_id, member_id)).fetchone()[0]
        sequence = db.execute("SELECT seq FROM sqlite_sequence WHERE name='messages'").fetchone()
        membership_id = digest(["membership", conversation_id, member_id, generation, origin])[:32]
        db.execute("INSERT INTO group_members VALUES (?,?,?,?,?,?,?,NULL)",
                   (conversation_id, member_id, generation, membership_id, role, self.clock(), sequence[0] if sequence else 0))
        return self._membership(db, conversation_id, member_id)

    def _expire_invitations(self, db):
        db.execute("UPDATE group_invitations SET state='expired',decision_ns=? "
                   "WHERE state='pending' AND expires_ns<=?", (self.clock(), self.clock()))

    @staticmethod
    def _invitation(row):
        return {**{key: row[key] for key in ("invitation_id", "conversation_id", "inviter_id",
                "recipient_id", "created_ns", "expires_ns", "state")},
                "payload_retention_seconds": HISTORY_NS // 1_000_000_000,
                "receipt_minimum_seconds": RECEIPT_NS // 1_000_000_000}

    @staticmethod
    def _actions(row):
        if row["state"] == "closed":
            return ["leave"]
        if row["role"] == "owner":
            return ["invite", "revoke", "remove", "promote", "demote", "transfer", "rename", "close"]
        return ["invite", "revoke", "remove", "leave"] if row["role"] == "admin" else ["leave"]

    def _group_view(self, db, actor, row):
        result = self._view(row)
        result["members"] = [{"member_id": member["member_id"], "role": member["role"],
            "membership_id": member["membership_id"], "membership_generation": member["generation"],
            "joined_ns": member["joined_ns"]} for member in db.execute(
                "SELECT * FROM group_members WHERE conversation_id=? AND left_ns IS NULL ORDER BY member_id",
                (row["conversation_id"],))]
        result["permitted_actions"] = self._actions(row)
        result["invitations"] = [self._invitation(invitation) for invitation in db.execute(
            "SELECT * FROM group_invitations WHERE conversation_id=? AND state='pending' "
            "AND (?='owner' OR inviter_id=?) ORDER BY invitation_id LIMIT 32",
            (row["conversation_id"], row["role"], actor))] if row["role"] in {"owner", "admin"} else []
        return result

    @conversation_storage.admitted
    def create_group(self, actor, title, operation_id):
        _identifier(operation_id)
        self._title(title)
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        fingerprint = digest(["create_group", actor, title])
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            if reason := self._storage_block(db, 32768, 3):
                return _reply("rejected", reason=reason)
            conversation_id = digest(["group", actor, operation_id])[:32]
            db.execute("INSERT INTO groups VALUES (?,?,?,?,?,1)",
                       (conversation_id, title, actor, self.clock(), "open"))
            self._join(db, conversation_id, actor, "owner", operation_id)
            result = self._group_view(db, actor, self._conversation(db, actor, conversation_id))
            result.update(operation_id=operation_id, actor_id=actor, created=True)
            response = _reply("known", result)
            self._record(db, actor, "group_create", operation_id, fingerprint, response)
            return response

    def group(self, actor, conversation_id):
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        with self._database() as db:
            self._expire_invitations(db)
            row = self._conversation(db, actor, conversation_id)
            if row is None or self._view(row)["kind"] != "group":
                return _reply("rejected", reason="conversation_access_unavailable")
            return _reply("known", self._group_view(db, actor, row))

    def invitations(self, actor, *, cursor=""):
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        if cursor:
            _identifier(cursor)
        elif type(cursor) is not str:
            raise ValueError("Invalid invitation cursor")
        with self._database() as db:
            self._expire_invitations(db)
            rows = db.execute("SELECT i.*,g.title FROM group_invitations i JOIN groups g "
                "ON g.conversation_id=i.conversation_id WHERE i.recipient_id=? AND i.state='pending' "
                "AND i.invitation_id>? ORDER BY i.invitation_id LIMIT 33", (actor, cursor)).fetchall()
            return _reply("known", {"invitations": [{**self._invitation(row), "title": row["title"]}
                for row in rows[:32]], "next_cursor": rows[31]["invitation_id"] if len(rows) > 32 else None})

    def _depart(self, db, conversation_id, member_id):
        db.execute("UPDATE group_members SET left_ns=? WHERE conversation_id=? AND member_id=? AND left_ns IS NULL",
                   (self.clock(), conversation_id, member_id))
        # Revocation changes access, not the custody of previously accepted
        # history or selected personal memory. Existing charged copies age out.
        db.execute("UPDATE group_invitations SET state='revoked',decision_ns=? WHERE conversation_id=? "
                   "AND inviter_id=? AND state='pending'", (self.clock(), conversation_id, member_id))
        self._refuse_group_wakes(db, conversation_id, member_id=member_id)

    def invitation_valid(self, actor, invitation_id, expires_ns):
        """Bound already observed invitation payload to its original lifetime.

        Accepting or declining does not extend that lifetime or prevent the
        member from finishing the decision. This observation exposes no payload
        and grants no new history, invitation action or selected-memory source.
        """
        _identifier(invitation_id)
        if not self._actor(actor) or type(expires_ns) is not int or expires_ns <= self.clock():
            return False
        with self._database() as db:
            row = db.execute("SELECT expires_ns FROM group_invitations WHERE invitation_id=? AND recipient_id=?",
                             (invitation_id, actor)).fetchone()
            if row is None:
                row = db.execute("SELECT evidence_until_ns AS expires_ns FROM offers WHERE invitation_id=? "
                                 "AND (recipient_id=? OR inviter_id=?) AND terms IS NOT NULL",
                                 (invitation_id, actor, actor)).fetchone()
            return row is not None and row["expires_ns"] == expires_ns and self.clock() < expires_ns

    def _refuse_group_wakes(self, db, conversation_id, *, member_id=None):
        rows = db.execute("SELECT w.rowid,w.* FROM wakes w JOIN messages m ON m.message_id=w.message_id "
            "WHERE m.conversation_id=? AND w.state='pending' AND (? IS NULL OR w.target_id=?)",
            (conversation_id, member_id, member_id)).fetchall()
        for row in rows:
            db.execute("UPDATE wakes SET state='refused',reason='group_access_changed',updated_ns=? WHERE rowid=?",
                       (self.clock(), row["rowid"]))
            wake = self._wake_row(db, row["message_id"], row["operation_id"])
            self._refresh_receipt(db, row["message_id"], self._wake(wake))

    @conversation_storage.admitted
    def manage_group(self, actor, conversation_id, action, operation_id, *, member_id=None,
                     title=None, invitation_id=None, expected_version=None):
        _identifier(conversation_id)
        _identifier(operation_id)
        required = {"invite": "member", "remove": "member", "promote": "member", "demote": "member",
                    "transfer": "member", "revoke": "invitation", "rename": "title", "leave": None, "close": None}
        if action not in required:
            raise ValueError("Invalid group action")
        for key, value in (("member", member_id), ("invitation", invitation_id), ("title", title)):
            if (value is not None) != (required[action] == key):
                raise ValueError("Invalid group action arguments")
        if member_id is not None:
            _identifier(member_id)
        if invitation_id is not None:
            _identifier(invitation_id)
        if title is not None:
            self._title(title)
        if expected_version is not None and (type(expected_version) is not int or expected_version < 1):
            raise ValueError("Invalid expected group version")
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        fingerprint = digest(["group_manage", actor, conversation_id, action, member_id, title,
                              invitation_id, expected_version])
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            if action not in _RELEASE:
                if blocked := self._storage_block(db, 16384, 3):
                    return _reply("rejected", reason=blocked)
            self._expire_invitations(db)
            row = self._conversation(db, actor, conversation_id)
            reason, result = None, {"conversation_id": conversation_id, "kind": "group",
                                   "operation_id": operation_id, "actor_id": actor, "created": True}
            if row is None or self._view(row)["kind"] != "group":
                reason = "conversation_access_unavailable"
            elif expected_version is not None and expected_version != row["version"]:
                reason = "group_version_conflict"
            elif action not in self._actions(row):
                reason = "group_closed" if row["state"] == "closed" else "group_action_not_permitted"
            else:
                target = self._membership(db, conversation_id, member_id) if member_id else None
                if action == "invite":
                    if not self._actor(member_id) or collaboration.closed(db, actor, member_id):
                        reason = "member_unavailable"
                    elif target is not None:
                        reason = "already_group_member"
                    elif db.execute("SELECT COUNT(*) FROM group_members WHERE conversation_id=? AND left_ns IS NULL",
                                    (conversation_id,)).fetchone()[0] >= GROUP_MEMBERS:
                        reason = "group_member_capacity_unavailable"
                    else:
                        existing = db.execute("SELECT * FROM group_invitations WHERE conversation_id=? "
                            "AND recipient_id=? AND state='pending'", (conversation_id, member_id)).fetchone()
                        pending_group = db.execute("SELECT COUNT(*) FROM group_invitations WHERE conversation_id=? "
                            "AND state='pending'", (conversation_id,)).fetchone()[0]
                        if existing is None and (pending_group >= GROUP_MEMBERS or db.execute(
                                "SELECT COUNT(*) FROM group_invitations WHERE state='pending'").fetchone()[0] >= PENDING_INVITATIONS):
                            reason = "invitation_capacity_unavailable"
                        else:
                            invitation_id = existing["invitation_id"] if existing else digest(["invitation", actor, operation_id])[:32]
                            if existing is None:
                                db.execute("INSERT INTO group_invitations(rowid,invitation_id,conversation_id,inviter_id,"
                                           "recipient_id,created_ns,expires_ns,state) VALUES (?,?,?,?,?,?,?,?)",
                                    (collaboration.next_sequence(db), invitation_id, conversation_id, actor, member_id,
                                     self.clock(), self.clock() + HISTORY_NS, "pending"))
                            result.update(self._invitation(db.execute("SELECT * FROM group_invitations WHERE invitation_id=?",
                                                                     (invitation_id,)).fetchone()))
                elif action == "revoke":
                    invitation = db.execute("SELECT * FROM group_invitations WHERE invitation_id=? AND conversation_id=?",
                                             (invitation_id, conversation_id)).fetchone()
                    if invitation is None or row["role"] != "owner" and invitation["inviter_id"] != actor:
                        reason = "invitation_unavailable"
                    elif invitation["state"] != "pending":
                        reason = "invitation_not_pending"
                    else:
                        db.execute("UPDATE group_invitations SET state='revoked',decision_ns=? WHERE invitation_id=?",
                                   (self.clock(), invitation_id))
                        result.update(invitation_id=invitation_id, state="revoked", recipient_id=invitation["recipient_id"])
                elif action in {"remove", "promote", "demote", "transfer"}:
                    if target is None:
                        reason = "group_member_unavailable"
                    elif member_id == actor or target["role"] == "owner":
                        reason = "group_action_not_permitted"
                    elif action == "demote" and target["role"] != "admin":
                        reason = "group_action_not_permitted"
                    elif action == "remove":
                        if row["role"] != "owner" and target["role"] != "member":
                            reason = "group_action_not_permitted"
                        else:
                            self._depart(db, conversation_id, member_id)
                    elif action in {"promote", "demote"}:
                        db.execute("UPDATE group_members SET role=? WHERE membership_id=?",
                                   ("admin" if action == "promote" else "member", target["membership_id"]))
                        if action == "demote":
                            db.execute("UPDATE group_invitations SET state='revoked',decision_ns=? WHERE conversation_id=? "
                                "AND inviter_id=? AND state='pending'", (self.clock(), conversation_id, member_id))
                    else:
                        db.execute("UPDATE group_members SET role='member' WHERE conversation_id=? AND member_id=? AND left_ns IS NULL",
                                   (conversation_id, actor))
                        db.execute("UPDATE group_members SET role='owner' WHERE membership_id=?", (target["membership_id"],))
                        db.execute("UPDATE groups SET owner_id=? WHERE conversation_id=?", (member_id, conversation_id))
                        db.execute("UPDATE group_invitations SET state='revoked',decision_ns=? WHERE conversation_id=? "
                            "AND inviter_id=? AND state='pending'", (self.clock(), conversation_id, actor))
                elif action == "leave":
                    self._depart(db, conversation_id, actor)
                elif action == "rename":
                    db.execute("UPDATE groups SET title=? WHERE conversation_id=?", (title, conversation_id))
                elif action == "close":
                    db.execute("UPDATE groups SET state='closed' WHERE conversation_id=?", (conversation_id,))
                    db.execute("UPDATE group_invitations SET state='revoked',decision_ns=? WHERE conversation_id=? AND state='pending'",
                               (self.clock(), conversation_id))
                    self._refuse_group_wakes(db, conversation_id)
                if reason is None:
                    db.execute("UPDATE groups SET version=version+1 WHERE conversation_id=?", (conversation_id,))
                    result["version"] = row["version"] + 1
                    current = self._membership(db, conversation_id, actor)
                    result.update(membership_id=current["membership_id"] if current else None,
                                  membership_generation=current["generation"] if current else None)
            response = _reply("rejected", reason=reason) if reason else _reply("known", result)
            if reason and action in _RELEASE:
                if blocked := self._storage_block(db, 16384):
                    return _reply("rejected", reason=blocked)
            self._record(db, actor, "group_manage", operation_id, fingerprint, response)
            return response

    @conversation_storage.admitted
    def respond_invitation(self, actor, invitation_id, decision, operation_id):
        _identifier(invitation_id)
        _identifier(operation_id)
        if decision not in {"accept", "decline"}:
            raise ValueError("Invalid invitation decision")
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        fingerprint = digest(["invitation_respond", actor, invitation_id, decision])
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            if decision == "accept" and (blocked := self._storage_block(db, 16384, 3)):
                return _reply("rejected", reason=blocked)
            self._expire_invitations(db)
            invitation = db.execute("SELECT i.*,g.state AS group_state,g.version FROM group_invitations i "
                "JOIN groups g ON g.conversation_id=i.conversation_id WHERE i.invitation_id=? AND i.recipient_id=?",
                (invitation_id, actor)).fetchone()
            reason, result = None, None
            if invitation is None:
                reason = "invitation_unavailable"
            elif invitation["state"] != "pending":
                reason = "invitation_" + invitation["state"]
            elif invitation["group_state"] != "open":
                reason = "group_closed"
            else:
                conversation_id = invitation["conversation_id"]
                inviter = self._membership(db, conversation_id, invitation["inviter_id"])
                if inviter is None or inviter["role"] not in {"owner", "admin"}:
                    reason = "invitation_authority_unavailable"
                elif self._membership(db, conversation_id, actor) is not None:
                    reason = "already_group_member"
                elif decision == "accept" and db.execute("SELECT COUNT(*) FROM group_members WHERE conversation_id=? "
                    "AND left_ns IS NULL", (conversation_id,)).fetchone()[0] >= GROUP_MEMBERS:
                    reason = "group_member_capacity_unavailable"
                else:
                    state = "accepted" if decision == "accept" else "declined"
                    db.execute("UPDATE group_invitations SET state=?,decision_ns=? WHERE invitation_id=?",
                               (state, self.clock(), invitation_id))
                    member = self._join(db, conversation_id, actor, "member", invitation_id) if decision == "accept" else None
                    db.execute("UPDATE groups SET version=version+1 WHERE conversation_id=?", (conversation_id,))
                    result = {"operation_id": operation_id, "actor_id": actor, "created": True,
                        "conversation_id": conversation_id, "kind": "group", "invitation_id": invitation_id,
                        "state": state, "version": invitation["version"] + 1,
                        "membership_id": member["membership_id"] if member else None,
                        "membership_generation": member["generation"] if member else None}
            response = _reply("rejected", reason=reason) if reason else _reply("known", result)
            if reason and decision == "decline" and (blocked := self._storage_block(db, 16384)):
                return _reply("rejected", reason=blocked)
            self._record(db, actor, "invitation_respond", operation_id, fingerprint, response)
            return response

    @conversation_storage.admitted
    def open_private(self, actor, member_id, operation_id):
        _identifier(member_id)
        _identifier(operation_id)
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        if actor == member_id:
            return _reply("rejected", reason="member_unavailable")
        if member_id == self.human_id:
            member_id = actor
        if member_id == self.human_id or not self.member_available(member_id):
            return _reply("rejected", reason="member_unavailable")
        fingerprint = digest(["open_private", actor, member_id])
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            if reason := self._storage_block(db, 8192, 2):
                return _reply("rejected", reason=reason)
            if actor != self.human_id and actor != member_id:
                if collaboration.closed(db, actor, member_id):
                    return _reply("rejected", reason="contact_unavailable")
                first, second = sorted((actor, member_id))
                conversation = digest(["peer_private", first, second])[:32]
                db.execute("INSERT OR IGNORE INTO peer_chats(conversation_id,first_id,second_id,created_ns) "
                           "VALUES (?,?,?,?)", (conversation, first, second, self.clock()))
            else:
                conversation = digest([self.human_id, member_id, "private"])[0:32]
                db.execute("INSERT OR IGNORE INTO conversations VALUES (?,?,?,?)",
                    (conversation, self.human_id, member_id, self.clock()))
            row = self._conversation(db, actor, conversation)
            result = _reply("known", {**self._view(row), "operation_id": operation_id,
                                      "actor_id": actor, "created": True})
            self._record(db, actor, "open", operation_id, fingerprint, result)
            return result

    @conversation_storage.admitted
    def human_visibility(self, actor, conversation_id, decision, operation_id):
        _identifier(conversation_id)
        _identifier(operation_id)
        if not self._actor(actor) or decision not in ("allow", "withdraw"):
            return _reply("rejected", reason="conversation_access_unavailable")
        fingerprint = digest(["human_visibility", actor, conversation_id, decision])
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            row = db.execute("SELECT * FROM peer_chats WHERE conversation_id=?", (conversation_id,)).fetchone()
            if row is None or actor not in (row["first_id"], row["second_id"]):
                return _reply("rejected", reason="conversation_access_unavailable")
            if decision == "allow":
                field = "first_allows" if actor == row["first_id"] else "second_allows"
                if row[field]:
                    return _reply("rejected", reason="visibility_unchanged")
                if reason := self._storage_block(db, 8192, 2):
                    return _reply("rejected", reason=reason)
                db.execute("UPDATE peer_chats SET " + field + "=1 WHERE conversation_id=?", (conversation_id,))
            else:
                if not row["first_allows"] and not row["second_allows"]:
                    return _reply("rejected", reason="visibility_unchanged")
                db.execute("UPDATE peer_chats SET first_allows=0,second_allows=0 WHERE conversation_id=?",
                           (conversation_id,))
                db.execute("DELETE FROM retention WHERE member_id=? AND message_id IN "
                           "(SELECT message_id FROM messages WHERE conversation_id=?)", (self.human_id, conversation_id))
            response = _reply("known", {**self._conversation(db, actor, conversation_id),
                              "actor_id": actor, "operation_id": operation_id})
            self._record(db, actor, "human_visibility", operation_id, fingerprint, response)
            return response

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
            groups = db.execute("""SELECT g.conversation_id FROM groups g JOIN group_members m
                ON m.conversation_id=g.conversation_id WHERE m.member_id=? AND m.left_ns IS NULL
                AND g.conversation_id>? ORDER BY g.conversation_id LIMIT 33""", (actor, cursor)).fetchall()
            views = [self._view(row) for row in rows]
            peers = db.execute("""SELECT * FROM peer_chats WHERE conversation_id>? AND
                (first_id=? OR second_id=? OR (? AND first_allows AND second_allows))
                ORDER BY conversation_id LIMIT 33""", (cursor, actor, actor, actor == self.human_id))
            views.extend(self._peer_view(row, actor) for row in peers)
            views += [self._view(self._conversation(db, actor, row[0])) for row in groups]
            views.sort(key=lambda row: row["conversation_id"])
            visible = views[:32]
            return _reply("known", {"conversations": visible,
                "next_cursor": visible[-1]["conversation_id"] if len(views) > 32 else None})

    @conversation_storage.admitted
    def send(self, actor, conversation_id, body, operation_id, *, mentions=(), membership_id=None):
        _identifier(operation_id)
        _identifier(conversation_id)
        if type(mentions) not in (list, tuple) or len(mentions) > GROUP_MEMBERS:
            raise ValueError("A bounded structured mention list is required")
        mentions = sorted({_identifier(member) for member in mentions})
        if membership_id is not None:
            _identifier(membership_id)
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
        identity = ["send", actor, conversation_id, body]
        if mentions or membership_id is not None:
            identity += [mentions, membership_id]
        fingerprint = digest(identity)
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            conversation = self._conversation(db, actor, conversation_id)
            if conversation is None:
                return _reply("rejected", reason="conversation_access_unavailable")
            is_group = self._view(conversation)["kind"] == "group"
            if is_group:
                if conversation["state"] != "open":
                    return _reply("rejected", reason="group_closed")
                if membership_id != conversation["membership_id"]:
                    return _reply("rejected", reason="membership_conflict")
                participants = [row[0] for row in db.execute("SELECT member_id FROM group_members "
                    "WHERE conversation_id=? AND left_ns IS NULL ORDER BY member_id", (conversation_id,))]
                targets = [member for member in mentions if member not in (actor, self.human_id)]
            else:
                if mentions or membership_id is not None:
                    return _reply("rejected", reason="private_mentions_not_supported")
                if "participant_ids" in conversation.keys():
                    if conversation["read_only"]:
                        return _reply("rejected", reason="conversation_read_only")
                    participants = list(conversation["participant_ids"])
                    if conversation["human_visible"]:
                        participants.append(self.human_id)
                else:
                    participants = [conversation["human_id"], conversation["member_id"]]
                targets = [participant for participant in participants if participant not in (actor, self.human_id)]
                if any(collaboration.closed(db, actor, peer) for peer in participants if peer != actor
                       and not ("participant_ids" in conversation.keys() and peer == self.human_id)):
                    return _reply("rejected", reason="contact_unavailable")
            accepted_ns = self.clock()
            message_id = digest(["message", actor, operation_id])[:32]
            envelope = {"message_id": message_id, "conversation_id": conversation_id,
                "author_id": actor, "body": body, "accepted_ns": accepted_ns,
                "expires_ns": accepted_ns + HISTORY_NS}
            if is_group:
                envelope["mentions"] = mentions
                worst_message = {**envelope, "source_ref": self._reference(envelope), "sequence": 2**63 - 1,
                    "wakes": [{"member_id": target, "state": "not_requested", "reason": "x" * 100} for target in targets]}
                worst_page = _reply("known", {**self._view(conversation), "messages": [worst_message],
                    "next_before": 2**63 - 1, "observed_at_ns": accepted_ns})
                if len(canonical(worst_page).encode("ascii")) > 22500:
                    return _reply("rejected", reason="message_frame_too_large")
            charge = len(canonical(envelope).encode("ascii")) + ATTRIBUTED_BYTES
            # Check before evicting a copy or claiming any wake identity.
            changes = len(participants) + max(1, len(targets))
            if blocked := self._storage_block(db, charge + 16384 + changes * 1024, changes + 2):
                return _reply("rejected", reason=blocked)
            recipients = []
            for member in participants:
                if not self._actor(member):
                    accepted, reason = False, "member_unavailable"
                else:
                    accepted = self._make_room(db, member, charge)
                    reason = None if accepted else "history_capacity_unavailable"
                recipients.append({"member_id": member,
                    "retention": "accepted" if accepted else "rejected", "reason": reason})
            if any(item["retention"] == "accepted" for item in recipients):
                db.execute("INSERT INTO messages(message_id,conversation_id,author_id,body,accepted_ns,expires_ns,charge,operation_id,mentions) VALUES (?,?,?,?,?,?,?,?,?)",
                    (message_id, conversation_id, actor, body, accepted_ns, accepted_ns + HISTORY_NS,
                     charge, operation_id, canonical(mentions)))
                for item in recipients:
                    if item["retention"] == "accepted":
                        db.execute("INSERT INTO retention VALUES (?,?,?)", (item["member_id"], message_id, charge))
            wakes = []
            for target in targets or [None]:
                wake_id = None
                if target is not None:
                    wake_id = digest(["wake", message_id, target] if is_group else ["wake", message_id])[:32]
                    if self._fresh_id is not None:
                        wake_id = _identifier(self._fresh_id(wake_id))
                target_retained = any(item["member_id"] == target and item["retention"] == "accepted" for item in recipients)
                state = ("pending" if target_retained else "refused") if wake_id else "not_requested"
                reason = ("mention_not_member" if target not in participants else "target_retention_unavailable") if wake_id and not target_retained else None
                if target_retained and collaboration.closed(db, actor, target):
                    state, reason = "refused", "contact_unavailable"
                db.execute("INSERT INTO wakes VALUES (?,?,?,?,?,?,?)",
                    (message_id, operation_id, target, wake_id, state, reason, accepted_ns))
                wakes.append({"state": state, "reason": reason, "operation_id": wake_id, "member_id": target})
            payload = {"operation_id": operation_id, "conversation_id": conversation_id,
                "message_id": message_id, "author_id": actor, "accepted_ns": accepted_ns,
                "expires_ns": accepted_ns + HISTORY_NS, "logical_bytes": charge,
                "recipients": recipients, "created": True}
            if is_group:
                payload.update(kind="group", mentions=mentions, membership_id=membership_id,
                    membership_generation=conversation["membership_generation"], version=conversation["version"],
                    wakes=[wake for wake in wakes if wake["operation_id"] is not None])
            else:
                payload["wake"] = wakes[0]
            result = _reply("known", payload)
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
            result = self._receipt_response(db, row)
            if result["status"] == "rejected" and row["kind"] in _GROUP_RECEIPTS | {"group_tombstone"}:
                return _reply("known", {"operation_id": operation_id, "actor_id": actor,
                    "state": "refused", "reason": result["reason"], "created": False})
            if isinstance(result.get("result"), dict):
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
            conversation = self._conversation(db, actor, conversation_id)
            if conversation is None:
                return _reply("rejected", reason="conversation_access_unavailable")
            is_group = self._view(conversation)["kind"] == "group"
            joined = conversation["joined_sequence"] if is_group else 0
            self._prune(db)
            rows = db.execute("""SELECT m.* FROM messages m JOIN retention r ON r.message_id=m.message_id
                WHERE r.member_id=? AND m.conversation_id=? AND m.sequence>? AND m.expires_ns>?
                AND (? IS NULL OR m.sequence<?) ORDER BY m.sequence DESC LIMIT ?""",
                (actor, conversation_id, joined, self.clock(), before, before, limit + 1)).fetchall()
            result = {"conversation_id": conversation_id, "messages": [], "next_before": None,
                      "observed_at_ns": self.clock()}
            if is_group or "participant_ids" in conversation.keys():
                result.update(self._view(conversation))
            for row in rows[:limit]:
                result["messages"].append(self._message(db, row, actor))
                if result.get("read_only"):
                    result["messages"][-1].pop("wake", None)
                result["next_before"] = row["sequence"]
                if len(canonical(_reply("known", result)).encode("ascii")) > max_bytes:
                    result["messages"].pop()
                    break
            more = len(rows) > len(result["messages"])
            result["next_before"] = result["messages"][-1]["sequence"] if more and result["messages"] else None
            result["messages"].reverse()
            return _reply("known", result)

    @staticmethod
    def _wake_row(db, message_id, operation_id=None):
        if operation_id is not None:
            return db.execute("SELECT rowid,* FROM wakes WHERE message_id=? AND operation_id=?",
                              (message_id, operation_id)).fetchone()
        rows = db.execute("SELECT rowid,* FROM wakes WHERE message_id=?", (message_id,)).fetchall()
        return rows[0] if len(rows) == 1 else None

    def claim_wake(self, message_id, operation_id=None):
        _identifier(message_id)
        if operation_id is not None:
            _identifier(operation_id)
        with self._database() as db:
            self._prune(db)
            row = self._wake_row(db, message_id, operation_id)
            if row is None:
                return _reply("unknown", reason="message_not_found")
            claimed = row["state"] == "pending"
            if claimed:
                valid = self.wake_source_valid(row["target_id"], row["operation_id"])
                state, reason = ("dispatching", None) if valid else ("refused", "message_source_unavailable")
                db.execute("UPDATE wakes SET state=?,reason=?,updated_ns=? WHERE rowid=?",
                           (state, reason, self.clock(), row["rowid"]))
                row = self._wake_row(db, message_id, row["operation_id"])
                claimed = state == "dispatching"
                self._refresh_receipt(db, message_id, self._wake(row))
            return _reply("known", {"claimed": claimed, "wake": self._wake(row)})

    def mark_wake(self, message_id, state, *, reason=None, operation_id=None):
        _identifier(message_id)
        if (state not in {"admitted", "refused", "unknown", "running", "held", "ended"}
                or reason is not None and (type(reason) is not str or _REASON.fullmatch(reason) is None)):
            raise ValueError("Invalid wake observation")
        with self._database() as db:
            row = self._wake_row(db, message_id, operation_id)
            if row is None:
                if db.execute("SELECT 1 FROM wakes WHERE message_id=?", (message_id,)).fetchone():
                    return _reply("rejected", reason="wake_operation_conflict")
                return _reply("unknown", reason="message_not_found")
            if operation_id != row["operation_id"]:
                return _reply("rejected", reason="wake_operation_conflict")
            if row["state"] in {"refused", "ended", "not_requested"}:
                return _reply("known", {"wake": self._wake(row)})
            if state == "admitted" and row["state"] != "dispatching":
                return _reply("known", {"wake": self._wake(row)})
            if row["state"] == "pending" and state != "unknown":
                return _reply("rejected", reason="wake_not_claimed")
            db.execute("UPDATE wakes SET state=?,reason=?,updated_ns=? WHERE rowid=?",
                       (state, reason, self.clock(), row["rowid"]))
            row = self._wake_row(db, message_id, operation_id)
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
            rows = db.execute("SELECT rowid,* FROM wakes WHERE state IN ('pending','dispatching')").fetchall()
            for row in rows:
                db.execute("UPDATE wakes SET state='unknown',reason='wake_handoff_interrupted',updated_ns=? WHERE rowid=?",
                           (self.clock(), row["rowid"]))
                current = self._wake_row(db, row["message_id"], row["operation_id"])
                self._refresh_receipt(db, row["message_id"], self._wake(current))
            self._prune(db)
            return _reply("known", {"reconciled": len(rows)})

    def _message_visible(self, db, member_id, row, *, activity=False):
        conversation = self._conversation(db, member_id, row["conversation_id"])
        if conversation is None:
            return None
        if self._view(conversation)["kind"] == "group":
            if row["sequence"] <= conversation["joined_sequence"] or activity and conversation["state"] != "open":
                return None
        return conversation

    def source(self, member_id, message_id):
        _identifier(message_id)
        if not self._actor(member_id):
            return _reply("rejected", reason="conversation_source_unavailable")
        with self._database() as db:
            self._prune(db)
            row = db.execute("""SELECT m.* FROM messages m JOIN retention r ON r.message_id=m.message_id
                WHERE r.member_id=? AND m.message_id=? AND m.expires_ns>?""",
                (member_id, message_id, self.clock())).fetchone()
            if row is None or self._message_visible(db, member_id, row) is None:
                return _reply("rejected", reason="conversation_source_unavailable")
            result = {key: row[key] for key in ("message_id", "conversation_id", "author_id", "body",
                                              "accepted_ns", "expires_ns")}
            result.update(self._reference(row))
            result["source_ref"] = self._reference(row)
            return _reply("known", result)

    def context(self, member_id, wake_operation_id):
        """Resolve only the original directed wake's currently readable conversation."""
        _identifier(wake_operation_id)
        if member_id == self.human_id or not self._actor(member_id):
            return _reply("rejected", reason="conversation_source_unavailable")
        with self._database() as db:
            self._prune(db)
            row = db.execute("""SELECT m.* FROM messages m
                JOIN wakes w ON w.message_id=m.message_id
                JOIN retention r ON r.message_id=m.message_id AND r.member_id=w.target_id
                WHERE w.operation_id=? AND w.target_id=? AND m.expires_ns>?""",
                (wake_operation_id, member_id, self.clock())).fetchone()
            if row is None:
                return _reply("rejected", reason="conversation_source_unavailable")
            conversation = self._message_visible(db, member_id, row, activity=True)
            if conversation is None:
                return _reply("rejected", reason="conversation_source_unavailable")
            conversation_id = row["conversation_id"]
            is_group = self._view(conversation)["kind"] == "group"
            joined = conversation["joined_sequence"] if is_group else 0
            recent = db.execute("""SELECT m.* FROM messages m JOIN retention r ON r.message_id=m.message_id
                WHERE r.member_id=? AND m.conversation_id=? AND m.sequence>? AND m.expires_ns>?
                ORDER BY m.sequence DESC LIMIT 32""", (member_id, conversation_id, joined, self.clock())).fetchall()
            selected = {item["message_id"]: item for item in recent}
            selected[row["message_id"]] = row
            result = {"conversation_id": conversation_id,
                "messages": [self._message(db, item, member_id) for item in sorted(selected.values(), key=lambda item: item["sequence"])],
                "observed_at_ns": self.clock()}
            if is_group:
                result.update(self._view(conversation))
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
            row = db.execute("""SELECT m.* FROM messages m
                JOIN retention r ON r.message_id=m.message_id
                WHERE m.message_id=? AND r.member_id=? AND m.expires_ns>?""",
                (wake["message_id"], member_id, self.clock())).fetchone()
            return (row is not None and not collaboration.closed(db, row["author_id"], member_id)
                    and self._message_visible(db, member_id, row, activity=True) is not None)

    @staticmethod
    def _autonomous_message(row):
        return {"kind": "message", "source_id": row["message_id"],
            "version": row["membership_id"], "sequence": row["sequence"],
            "expires_ns": row["expires_ns"], "conversation_id": row["conversation_id"],
            "membership_id": row["membership_id"]}

    @staticmethod
    def _autonomous_invitation(row):
        event = {"kind": "invitation", "source_id": row["invitation_id"],
            "version": str(row["created_ns"]), "sequence": row["source_sequence"],
            "expires_ns": row["expires_ns"]}
        if "conversation_id" in row.keys():
            event["conversation_id"] = row["conversation_id"]
        return event

    def autonomous_sources(self, member_id):
        """Read bounded current source identities, never message or invite text.

        A directed wake, including a refused wake, cannot become autonomous
        work for the same recipient. Unmentioned members can independently
        consider an ordinary group message under their adopted wake rules.
        """
        if member_id == self.human_id or not self._actor(member_id):
            return {"messages": [], "invitations": []}
        with self._database() as db:
            self._prune(db)
            messages = db.execute("""SELECT m.message_id,m.conversation_id,m.sequence,m.expires_ns,
                gm.membership_id FROM messages m JOIN retention r ON r.message_id=m.message_id
                JOIN groups g ON g.conversation_id=m.conversation_id
                JOIN group_members gm ON gm.conversation_id=g.conversation_id AND gm.member_id=r.member_id
                WHERE r.member_id=? AND m.author_id!=? AND gm.left_ns IS NULL AND g.state='open'
                AND m.sequence>gm.joined_sequence AND m.expires_ns>?
                AND NOT EXISTS (SELECT 1 FROM wakes w WHERE w.message_id=m.message_id AND w.target_id=?)
                ORDER BY m.sequence DESC LIMIT 1""", (member_id, member_id, self.clock(), member_id)).fetchall()
            invitations = db.execute("""SELECT i.rowid AS source_sequence,i.invitation_id,
                i.conversation_id,i.created_ns,i.expires_ns FROM group_invitations i
                JOIN groups g ON g.conversation_id=i.conversation_id
                JOIN group_members gm ON gm.conversation_id=i.conversation_id AND gm.member_id=i.inviter_id
                WHERE i.recipient_id=? AND i.state='pending' AND i.expires_ns>? AND g.state='open'
                AND gm.left_ns IS NULL AND gm.role IN ('owner','admin')
                ORDER BY i.rowid DESC LIMIT 1""", (member_id, self.clock())).fetchall()
            offers = db.execute("""SELECT sequence AS source_sequence,invitation_id,created_ns,expires_ns
                FROM offers WHERE recipient_id=? AND state='pending' AND expires_ns>?
                ORDER BY sequence DESC LIMIT 1""", (member_id, self.clock())).fetchall()
            invitations.extend(offers)
            return {"messages": [self._autonomous_message(row) for row in messages],
                    "invitations": [self._autonomous_invitation(row) for row in invitations]}

    def autonomous_source_valid(self, member_id, source, *, admitted=False):
        """Recheck the exact source interval at each activity dispatch boundary."""
        if (member_id == self.human_id or not self._actor(member_id) or type(source) is not dict
                or source.get("kind") not in {"message", "invitation"}):
            return False
        with self._database() as db:
            self._prune(db)
            if source["kind"] == "message":
                row = db.execute("""SELECT m.message_id,m.conversation_id,m.sequence,m.expires_ns,
                    gm.membership_id FROM messages m JOIN retention r ON r.message_id=m.message_id
                    JOIN groups g ON g.conversation_id=m.conversation_id
                    JOIN group_members gm ON gm.conversation_id=g.conversation_id AND gm.member_id=r.member_id
                    WHERE r.member_id=? AND m.message_id=? AND m.author_id!=? AND gm.left_ns IS NULL
                    AND g.state='open' AND m.sequence>gm.joined_sequence AND m.expires_ns>?
                    AND NOT EXISTS (SELECT 1 FROM wakes w WHERE w.message_id=m.message_id AND w.target_id=?)""",
                    (member_id, source.get("source_id"), member_id, self.clock(), member_id)).fetchone()
                return row is not None and self._autonomous_message(row) == source
            if "conversation_id" not in source:
                row = db.execute("""SELECT sequence AS source_sequence,invitation_id,created_ns,expires_ns
                    FROM offers WHERE recipient_id=? AND invitation_id=? AND expires_ns>?
                    AND (state='pending' OR (? AND state IN ('accepted','declined')))""",
                    (member_id, source.get("source_id"), self.clock(), admitted)).fetchone()
                return row is not None and self._autonomous_invitation(row) == source
            row = db.execute("""SELECT i.rowid AS source_sequence,i.invitation_id,
                i.conversation_id,i.created_ns,i.expires_ns FROM group_invitations i
                JOIN groups g ON g.conversation_id=i.conversation_id
                WHERE i.recipient_id=? AND i.invitation_id=? AND i.expires_ns>? AND g.state='open'
                AND (i.state='pending' OR (? AND i.state IN ('accepted','declined')))""",
                (member_id, source.get("source_id"), self.clock(), admitted)).fetchone()
            return row is not None and self._autonomous_invitation(row) == source

    def published_contacts(self, members):
        with self._database() as db:
            return {member for member in members if db.execute(
                "SELECT 1 FROM published_contacts WHERE member_id=?", (member,)).fetchone()}

    def maintenance(self):
        """Reclaim expired bodies without creating activity or altering wake facts."""
        with self._database() as db:
            count, more = self._prune(db)
            return _reply("known", {"reclaimed_messages": count, "more": more, "observed_at_ns": self.clock()})

    def snapshot_usage(self, actor):
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        with self._database() as db:
            self._prune(db)
            result = {"member_id": actor, "used_bytes": self._used(db, actor),
                "limit_bytes": self.history_bytes, "retention_seconds": HISTORY_NS // 1_000_000_000,
                "observed_at_ns": self.clock(), "charge_attribution_bytes": ATTRIBUTED_BYTES}
            if actor == self.human_id:
                result["physical"] = conversation_storage.snapshot(db, self.disk_free, self._external_reserve)

            return _reply("known", result)
