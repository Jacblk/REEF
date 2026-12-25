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
import tempfile
import threading
import time

from reef._foundation import canonical, check_sqlite_sidecars, digest, safe_directory, sqlite_busy_timeout
from reef.brains import unparsed_tool_syntax
from . import collaboration, conversation_storage, conversation_transfer
from .page_cursor import parse_cursor


HISTORY_BYTES = 1_073_741_824
HISTORY_NS = 168 * 3600 * 1_000_000_000
RECEIPT_NS = 30 * 86400 * 1_000_000_000
ATTRIBUTED_BYTES = 4096
_BATCH = 16
# A full small message or a prefix of a long one. Older stores only have small bodies.
_MESSAGE_HEAD = ("m.sequence,m.message_id,m.conversation_id,m.author_id,m.accepted_ns,m.expires_ns,"
                 "m.operation_id,m.content_hash,m.text_parts,m.body,"
                 "CASE WHEN m.content_hash IS NULL THEN m.mentions END AS legacy_mentions")
_PART_CHARS, _DETAIL_ROWS = conversation_transfer.PART_CHARS, 12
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


@contextmanager
def _classify_corruption():
    """Only translate damage confirmed by SQLite on the chat database."""
    try:
        yield
    except ConversationStoreMalformed:
        raise
    except sqlite3.DatabaseError as error:
        code = getattr(error, "sqlite_errorcode", None)
        text = str(error)
        phrase = next((part for part in _MALFORMED if text.startswith(part)), None)
        if code is not None:
            if code & 0xff not in (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB):
                raise
        elif phrase is None:
            raise
        raise ConversationStoreMalformed(phrase) from error


def _quick_check(path, mode):
    database = sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=sqlite_busy_timeout(5))
    try:
        database.execute("PRAGMA trusted_schema=OFF")
        rows = database.execute("PRAGMA quick_check").fetchall()
    finally:
        database.close()
    if rows != [("ok",)]:
        # Diagnostics can contain schema names and values. Never publish them.
        raise ConversationStoreMalformed("database disk image is malformed")


def _assert_conversations_readable(path):
    """Let SQLite recover before checking, without consuming evidence on failure."""
    _private(path)
    check_sqlite_sidecars(path)
    journal, wal, shm = (path.with_name(path.name + suffix) for suffix in ("-journal", "-wal", "-shm"))
    if not wal.exists() and not shm.exists():
        if not path.stat().st_size:
            return
        try:
            with _classify_corruption():
                _quick_check(path, "ro")
            return
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", None) != sqlite3.SQLITE_READONLY_ROLLBACK:
                raise

    # A read-only connection cannot roll back a hot journal. Even a read
    # can rewrite a WAL index. Let SQLite rebuild the index and recover a
    # private copy first. Only a clean result permits the normal live open.
    def versions():
        files = {}
        for source in (path, journal, wal, shm):
            try:
                info = _private(source)
            except FileNotFoundError:
                if source == path:
                    raise
            else:
                files[source] = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        return files

    before = versions()
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".check-") as directory:
        for source in before:
            if source == shm:
                continue  # The shared memory index is transient and must be rebuilt.
            target = Path(directory) / source.name
            with source.open("rb") as original, open(target, "xb", opener=_private_create) as copy:
                shutil.copyfileobj(original, copy)
        if versions() != before:
            raise sqlite3.OperationalError("Conversation store changed during recovery check")
        with _classify_corruption():
            _quick_check(Path(directory) / path.name, "rw")


def _private_create(path, flags):
    return os.open(path, flags, 0o600)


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
    return observed


class ConversationStore:
    """One transaction orders retention, physical admission and original receipts.

    ``history_bytes`` bounds each member's logical history. Every association is
    charged the complete serialized message envelope plus 4096 attributed bytes
    for its retention row, metadata and indexes. Check the shared filesystem
    before admitting growth. No body is retained in the control records.
    """

    def __init__(self, root, *, human_id, member_available, clock=time.time_ns,
                 history_bytes=HISTORY_BYTES, disk_free=None, fresh_id=None, external_reserve=None,
                 human_available=None, invitation_floor=0):

        self.root = safe_directory(root)
        self.human_id = _identifier(human_id)
        if not callable(member_available) or not callable(clock):
            raise ValueError("Conversation authority and clock are required")
        if human_available is not None and not callable(human_available):
            raise ValueError("Invalid human availability predicate")
        if fresh_id is not None and not callable(fresh_id):
            raise ValueError("Invalid wake operation ID issuer")
        self._fresh_id = fresh_id
        if type(history_bytes) is not int or history_bytes < 1:
            raise ValueError("Invalid conversation capacity")
        self.member_available, self.clock = member_available, clock
        self._human_available = human_available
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
            self.check_readable()
        with _classify_corruption(), self._database() as db:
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
            db.execute("""CREATE TABLE IF NOT EXISTS peer_chat_human_visibility (
                conversation_id TEXT NOT NULL, target_human_id TEXT NOT NULL,
                first_allows INTEGER NOT NULL DEFAULT 0, second_allows INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(conversation_id, target_human_id))""")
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
            db.execute("CREATE INDEX IF NOT EXISTS pending_group_invites ON "
                       "group_invitations(conversation_id,invitation_id) WHERE state='pending'")
            db.execute("CREATE INDEX IF NOT EXISTS pending_recipient ON "
                       "group_invitations(conversation_id,recipient_id) WHERE state='pending'")
            collaboration.ensure(db, invitation_floor=invitation_floor)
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
            conversation_transfer.install(db)
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='purged_wakes'").fetchone():
                db.execute("CREATE TABLE purged_wakes (identity TEXT PRIMARY KEY) WITHOUT ROWID")
                # Earlier purges lost the group receipt when the body had
                # already expired. Reclaim orphaned deliveries on upgrade.
                db.execute("""DELETE FROM group_delivery WHERE NOT EXISTS
                    (SELECT 1 FROM receipts WHERE operation_id=group_delivery.send_operation_id)""")
                for orphan in db.execute("""SELECT DISTINCT send_operation_id FROM wakes WHERE NOT EXISTS
                        (SELECT 1 FROM receipts WHERE operation_id=wakes.send_operation_id)
                        AND NOT EXISTS (SELECT 1 FROM messages WHERE message_id=wakes.message_id)""").fetchall():
                    self._purge_wakes(db, orphan[0])

    def check_readable(self):
        _assert_conversations_readable(self.path)

    @contextmanager
    def _database(self, *, timeout=10, snapshot=False):
        current = getattr(self._local, "database", None)
        if current is not None:
            yield current
            return
        _private(self.path)
        check_sqlite_sidecars(self.path)
        db = sqlite3.connect(self.path, timeout=sqlite_busy_timeout(timeout), isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            if not snapshot:
                db.execute("PRAGMA auto_vacuum=FULL")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN" if snapshot else "BEGIN IMMEDIATE")
            self._local.database = db
            self._local.verified_sources = {}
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
            self._local.verified_sources = None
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

    def is_human(self, actor):
        return actor == self.human_id or (
            self._human_available is not None and bool(self._human_available(actor))
        )

    def _is_human(self, actor):
        return self.is_human(actor)

    def _unparsed_member_text(self, actor, text):
        if not self._is_human(actor) and unparsed_tool_syntax(text):
            return _reply("rejected", reason="unparsed_tool_syntax")
        return None

    def _actor(self, actor):
        _identifier(actor)
        return self._is_human(actor) or self.member_available(actor)

    def _conversation(self, db, actor, conversation_id):
        _identifier(conversation_id)
        row = db.execute("SELECT * FROM conversations WHERE conversation_id=?", (conversation_id,)).fetchone()
        if row is not None and actor in (row["human_id"], row["member_id"]):
            return row
        peer = db.execute("SELECT * FROM peer_chats WHERE conversation_id=?", (conversation_id,)).fetchone()
        if peer is not None:
            return self._peer_view(db, peer, actor)
        group = db.execute("SELECT * FROM groups WHERE conversation_id=?", (conversation_id,)).fetchone()
        member = self._membership(db, conversation_id, actor)
        if group is None or member is None:
            return None
        return {**dict(group), "kind": "group", "role": member["role"],
                "membership_id": member["membership_id"], "membership_generation": member["generation"],
                "joined_sequence": member["joined_sequence"]}

    def _peer_view(self, db, row, actor):
        parties = [row["first_id"], row["second_id"]]
        observer = actor not in parties
        if observer:
            if not self._is_human(actor):
                return None
            if actor == self.human_id:
                visible = bool(row["first_allows"] and row["second_allows"])
            else:
                vis = db.execute(
                    "SELECT first_allows, second_allows FROM peer_chat_human_visibility "
                    "WHERE conversation_id=? AND target_human_id=?",
                    (row["conversation_id"], actor),
                ).fetchone()
                visible = bool(vis is not None and vis["first_allows"] and vis["second_allows"])
            if not visible:
                return None
            return {"conversation_id": row["conversation_id"], "kind": "private",
                    "participant_ids": parties, "created_ns": row["created_ns"],
                    "human_visible": True, "read_only": True}
        visible = bool(row["first_allows"] and row["second_allows"])
        result = {"conversation_id": row["conversation_id"], "kind": "private",
                  "participant_ids": parties, "created_ns": row["created_ns"],
                  "human_visible": visible, "read_only": False,
                  "your_consent": bool(row["first_allows"] if actor == parties[0] else row["second_allows"])}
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
        if receipt is None or (receipt["kind"] == "send_tombstone" and json.loads(receipt["response"])["result"].get("purged")):
            if wake["state"] in {"ended", "refused"}:
                send = db.execute("SELECT send_operation_id FROM wakes WHERE message_id=?", (message_id,)).fetchone()
                if send:
                    self._purge_wakes(db, send[0])
            return
        response = json.loads(receipt["response"])
        result = response["result"]
        if "wake_count" in result:
            return  # Normalized receipts read the wake rows directly.
        if result.get("kind") == "group":
            result["wakes"] = [self._wake(row) for row in db.execute(
                "SELECT * FROM wakes WHERE message_id=? AND operation_id IS NOT NULL ORDER BY target_id", (message_id,))]
        else:
            result["wake"] = wake
        db.execute("UPDATE receipts SET response=? WHERE operation_id=?",
                   (canonical(response), receipt["operation_id"]))

    def _prune(self, db):
        # Writers and explicit maintenance perform bounded reclamation.
        # Readers project the same deadlines without needing a writer.
        if self._local.pruned:
            return 0, False
        self._local.pruned = True
        self._expire_invitations(db)
        now = self.clock()
        more_offers = collaboration.expire(db, now, _BATCH)
        more_parts = conversation_transfer.expire(db, now, _BATCH) == _BATCH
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
            original = json.loads(row["response"])["result"]
            minimal = self._expired_send(db, original)
            if original.get("kind") == "group":
                db.execute("DELETE FROM group_delivery WHERE send_operation_id=?", (row["operation_id"],))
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
        return len(expired), more_offers or more_parts or any(len(rows) == _BATCH for rows in (expired, old, groups))

    def _expired_send(self, db, original):
        minimal = {key: original[key] for key in ("operation_id", "conversation_id", "message_id", "author_id",
                   "accepted_ns", "expires_ns")}
        minimal.update(expired=True, created=False)
        if original.get("kind") == "group":
            minimal.update(kind="group", wake_count=original.get("wake_count", len(original.get("wakes", []))))
        else:
            wake = db.execute("SELECT * FROM wakes WHERE send_operation_id=?", (original["operation_id"],)).fetchone()
            minimal["wake"] = {**self._wake(wake), "reason": "receipt_details_expired"}
        return minimal

    def _receipt_response(self, db, row, now=None, *, cursor=""):
        response = json.loads(row["response"])
        result = response.get("result") or {}
        now = self.clock() if now is None else now
        if row["kind"] == "send" and row["created_ns"] + RECEIPT_NS <= now:
            due = db.execute(f"""SELECT 1 FROM wakes WHERE send_operation_id=? AND NOT EXISTS
                (SELECT 1 FROM wakes WHERE send_operation_id=? AND {conversation_storage.UNSETTLED})
                LIMIT 1""", (row["operation_id"], row["operation_id"])).fetchone()
            if due:
                result = self._expired_send(db, result)
                response = _reply("known", result)
        if "wake_count" in result:
            if not conversation_transfer.delivery(db, result, cursor):
                return _reply("unknown", reason="receipt_changed")
            if result.get("expired"):
                for wake in result["wakes"]:
                    wake["reason"] = "receipt_details_expired"
        elif cursor:
            return _reply("unknown", reason="receipt_changed")
        if (row["kind"] not in _GROUP_RECEIPTS or row["created_ns"] + HISTORY_NS > now
                or not isinstance(response.get("result"), dict)):
            return response
        original = response["result"]
        result = {key: original[key] for key in (
            "operation_id", "actor_id", "conversation_id", "kind", "version", "invitation_id",
            "state", "recipient_id", "membership_id", "membership_generation") if key in original}
        result.update(expired=True, created=False)
        if "invitation_id" in original:
            invitation = db.execute("SELECT CASE WHEN state='pending' AND expires_ns<=? THEN 'expired' ELSE state END AS state "
                                    "FROM group_invitations WHERE invitation_id=?",
                                    (now, original["invitation_id"])).fetchone()
            if invitation is not None:
                result["state"] = invitation["state"]
        return {**response, "result": result}


    @staticmethod
    def _reference(row):
        content = row["content_hash"] if "content_hash" in row.keys() else None
        return {"source_id": "conversation:" + row["conversation_id"] + ":" + row["message_id"],
                "revision": "1", "content_sha256": content or hashlib.sha256(row["body"].encode("utf8")).hexdigest()}

    def _message(self, db, row, actor, part=0):
        """A chunk is only a view. Its dependency always identifies the entire original."""
        item = {key: row[key] for key in ("sequence", "message_id", "conversation_id",
                "author_id", "body", "accepted_ns", "expires_ns")}
        item["source_ref"] = self._reference(row)
        group = db.execute("SELECT 1 FROM groups WHERE conversation_id=?", (row["conversation_id"],)).fetchone()
        more_details = False
        if group:
            start = part * _DETAIL_ROWS
            if row["legacy_mentions"] is None:
                named = [r[0] for r in db.execute("SELECT member_id FROM group_delivery WHERE send_operation_id=? "
                    "AND mentioned=1 ORDER BY member_id LIMIT ? OFFSET ?",
                    (row["operation_id"], _DETAIL_ROWS + 1, start))]
            else:
                named = json.loads(row["legacy_mentions"])[start:start + _DETAIL_ROWS + 1]
            item["mentions"] = named[:_DETAIL_ROWS]
            # Only a human sender may correlate a mention with its service receipt.
            is_human = self._is_human(actor)
            identity = ",operation_id" if is_human and actor == row["author_id"] else ""
            wakes = db.execute(f"SELECT target_id AS member_id,state,reason{identity} FROM wakes "
                "WHERE message_id=? AND operation_id IS NOT NULL AND (? OR target_id=?) "
                "ORDER BY target_id LIMIT ? OFFSET ?",
                (row["message_id"], is_human, actor, _DETAIL_ROWS + 1, start)).fetchall()
            item["wakes"] = [dict(wake) for wake in wakes[:_DETAIL_ROWS]]
            more_details = max(len(named), len(wakes)) > _DETAIL_ROWS
        else:
            item["wake"] = self._wake(db.execute("SELECT * FROM wakes WHERE message_id=?",
                                                  (row["message_id"],)).fetchone())
        if row["text_parts"] > 1:
            if part:
                text = db.execute("SELECT body FROM message_text WHERE message_id=? AND part=?",
                                  (item["message_id"], part)).fetchone()
                if text is None and part < row["text_parts"]:
                    return None
                item["body"] = text[0] if text else ""
            more = more_details or part + 1 < row["text_parts"]
            item.update(part=part, next_part=part + 1 if more else None)
        elif part or more_details or len(canonical(item["body"])) > 16384:
            body = item["body"][part * _PART_CHARS:]
            more = more_details or len(body) > _PART_CHARS
            item.update(body=body[:_PART_CHARS], part=part, next_part=part + 1 if more else None)
        return item

    def read_part(self, actor, message_id, part=0):
        _identifier(message_id)
        if type(part) is not int or not 0 <= part < 2**63 // _PART_CHARS:
            raise ValueError("Invalid message part")
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_source_unavailable")
        with self._database(snapshot=True) as db:
            row = db.execute(f"""SELECT {_MESSAGE_HEAD} FROM messages m JOIN retention r ON r.message_id=m.message_id
                WHERE r.member_id=? AND m.message_id=? AND m.expires_ns>?""",
                (actor, message_id, self.clock())).fetchone()
            visible = self._message_visible(db, actor, row) if row else None
            if visible is None:
                return _reply("rejected", reason="conversation_source_unavailable")
            result = self._message(db, row, actor, part)
            if result is None:
                return _reply("rejected", reason="message_part_unavailable")
            if self._view(visible).get("read_only"):
                result.pop("wake", None)
            if part and not (result["body"] or result.get("mentions") or result.get("wakes")):
                return _reply("rejected", reason="message_part_unavailable")
            result.update(result["source_ref"])
            return _reply("known", result)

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
        db.execute("UPDATE group_invitations SET state='expired',decision_ns=expires_ns "
                   "WHERE state='pending' AND expires_ns<=?", (self.clock(),))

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

    def _group_view(self, db, actor, row, cursor=""):
        result = self._view(row)
        group = row["conversation_id"]
        pending = (" FROM group_invitations WHERE conversation_id=? AND state='pending' AND expires_ns>? "
                   "AND (?='owner' OR (?='admin' AND inviter_id=?))")
        args = (group, self.clock(), row["role"], row["role"], actor)
        count = db.execute("SELECT count(*)" + pending, args).fetchone()[0]
        members = " FROM group_members WHERE conversation_id=? AND left_ns IS NULL"
        size = db.execute("SELECT count(*)" + members, (group,)).fetchone()[0]
        version = digest([actor, group, row["membership_id"], row["version"], count, size])
        previous, offset = parse_cursor(cursor)
        if previous and (previous != version or offset >= max(count, size)):
            return None
        result.update(member_count=size, invitation_count=count, permitted_actions=self._actions(row),
                      next_cursor=f"{version}:{offset + 32}" if offset + 32 < max(count, size) else "")
        result["members"] = [{"member_id": member["member_id"], "role": member["role"],
            "membership_id": member["membership_id"], "membership_generation": member["generation"],
            "joined_ns": member["joined_ns"]} for member in db.execute(
                "SELECT *" + members + " ORDER BY member_id LIMIT 32 OFFSET ?", (group, offset))]
        result["invitations"] = [self._invitation(invitation) for invitation in db.execute(
            "SELECT *" + pending + " ORDER BY invitation_id LIMIT 32 OFFSET ?", (*args, offset))]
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

    def group(self, actor, conversation_id, *, cursor=""):
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        with self._database(snapshot=True) as db:
            row = self._conversation(db, actor, conversation_id)
            if row is None or self._view(row)["kind"] != "group":
                return _reply("rejected", reason="conversation_access_unavailable")
            view = self._group_view(db, actor, row, cursor)
            return _reply("known", view) if view is not None else _reply("unknown", reason="group_changed")

    def invitations(self, actor, *, cursor=""):
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        if cursor:
            _identifier(cursor)
        elif type(cursor) is not str:
            raise ValueError("Invalid invitation cursor")
        with self._database(snapshot=True) as db:
            rows = db.execute("SELECT i.*,g.title FROM group_invitations i JOIN groups g "
                "ON g.conversation_id=i.conversation_id WHERE i.recipient_id=? AND i.state='pending' "
                "AND i.expires_ns>? AND i.invitation_id>? ORDER BY i.invitation_id LIMIT 33",
                (actor, self.clock(), cursor)).fetchall()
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
        with self._database(snapshot=True) as db:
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
                    else:
                        existing = db.execute("SELECT * FROM group_invitations WHERE conversation_id=? "
                            "AND recipient_id=? AND state='pending'", (conversation_id, member_id)).fetchone()
                        invitation_id = existing["invitation_id"] if existing else digest(["invitation", actor, operation_id])[:32]
                        if existing is None:
                            db.execute("INSERT INTO group_invitations(source_sequence,invitation_id,conversation_id,inviter_id,"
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
        if actor == member_id or not self._actor(member_id):
            return _reply("rejected", reason="member_unavailable")
        legacy_admin_agent = (
            (actor == self.human_id and not self._is_human(member_id))
            or (member_id == self.human_id and not self._is_human(actor))
        )
        fp_target = actor if (legacy_admin_agent and member_id == self.human_id) else member_id
        fingerprint = digest(["open_private", actor, fp_target])
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            if reason := self._storage_block(db, 8192, 2):
                return _reply("rejected", reason=reason)
            if legacy_admin_agent:
                agent_id = member_id if actor == self.human_id else actor
                conversation = digest([self.human_id, agent_id, "private"])[0:32]
                db.execute("INSERT OR IGNORE INTO conversations VALUES (?,?,?,?)",
                    (conversation, self.human_id, agent_id, self.clock()))
            else:
                if collaboration.closed(db, actor, member_id):
                    return _reply("rejected", reason="contact_unavailable")
                first, second = sorted((actor, member_id))
                conversation = digest(["peer_private", first, second])[:32]
                db.execute("INSERT OR IGNORE INTO peer_chats(conversation_id,first_id,second_id,created_ns) "
                           "VALUES (?,?,?,?)", (conversation, first, second, self.clock()))
            row = self._conversation(db, actor, conversation)
            result = _reply("known", {**self._view(row), "operation_id": operation_id,
                                      "actor_id": actor, "created": True})
            self._record(db, actor, "open", operation_id, fingerprint, result)
            return result

    @conversation_storage.admitted
    def human_visibility(self, actor, conversation_id, decision, operation_id, *, target_human_id=None):
        _identifier(conversation_id)
        _identifier(operation_id)
        if target_human_id is not None:
            _identifier(target_human_id)
        resolved_target = self.human_id if target_human_id is None else target_human_id
        if not self._actor(actor) or decision not in ("allow", "withdraw") or not self._is_human(resolved_target):
            return _reply("rejected", reason="conversation_access_unavailable")
        fingerprint = (digest(["human_visibility", actor, conversation_id, decision])
                       if target_human_id is None
                       else digest(["human_visibility", actor, conversation_id, decision, target_human_id]))
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            row = db.execute("SELECT * FROM peer_chats WHERE conversation_id=?", (conversation_id,)).fetchone()
            if (row is None or actor not in (row["first_id"], row["second_id"])
                    or self._is_human(row["first_id"]) or self._is_human(row["second_id"])):
                return _reply("rejected", reason="conversation_access_unavailable")
            field = "first_allows" if actor == row["first_id"] else "second_allows"
            if resolved_target == self.human_id:
                if decision == "allow":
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
                               "(SELECT message_id FROM messages WHERE conversation_id=?)",
                               (self.human_id, conversation_id))
                view = dict(self._conversation(db, actor, conversation_id))
            else:
                vis = db.execute(
                    "SELECT first_allows, second_allows FROM peer_chat_human_visibility "
                    "WHERE conversation_id=? AND target_human_id=?",
                    (conversation_id, resolved_target),
                ).fetchone()
                cur_first = int(vis["first_allows"]) if vis is not None else 0
                cur_second = int(vis["second_allows"]) if vis is not None else 0
                if decision == "allow":
                    if (cur_first if field == "first_allows" else cur_second):
                        return _reply("rejected", reason="visibility_unchanged")
                    if reason := self._storage_block(db, 8192, 2):
                        return _reply("rejected", reason=reason)
                    new_first = 1 if field == "first_allows" else cur_first
                    new_second = 1 if field == "second_allows" else cur_second
                    db.execute(
                        "INSERT INTO peer_chat_human_visibility(conversation_id,target_human_id,first_allows,second_allows) "
                        "VALUES (?,?,?,?) ON CONFLICT(conversation_id,target_human_id) DO UPDATE SET "
                        "first_allows=excluded.first_allows, second_allows=excluded.second_allows",
                        (conversation_id, resolved_target, new_first, new_second),
                    )
                else:
                    if not cur_first and not cur_second:
                        return _reply("rejected", reason="visibility_unchanged")
                    db.execute(
                        "DELETE FROM peer_chat_human_visibility WHERE conversation_id=? AND target_human_id=?",
                        (conversation_id, resolved_target),
                    )
                    db.execute("DELETE FROM retention WHERE member_id=? AND message_id IN "
                               "(SELECT message_id FROM messages WHERE conversation_id=?)",
                               (resolved_target, conversation_id))
                    new_first, new_second = 0, 0
                view = dict(self._conversation(db, actor, conversation_id))
                view["target_human_id"] = resolved_target
                view["human_visible"] = bool(new_first and new_second)
                view["your_consent"] = bool(new_first if field == "first_allows" else new_second)
            response = _reply("known", {**view, "actor_id": actor, "operation_id": operation_id})
            self._record(db, actor, "human_visibility", operation_id, fingerprint, response)
            return response

    def list(self, actor, *, cursor=""):
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        if type(cursor) is not str:
            raise ValueError("Invalid conversation cursor")
        if cursor:
            _identifier(cursor)
        with self._database(snapshot=True) as db:
            rows = db.execute("""SELECT * FROM conversations WHERE
                (human_id=? OR member_id=?) AND conversation_id>? ORDER BY conversation_id LIMIT 33""",
                (actor, actor, cursor)).fetchall()
            groups = db.execute("""SELECT g.conversation_id FROM groups g JOIN group_members m
                ON m.conversation_id=g.conversation_id WHERE m.member_id=? AND m.left_ns IS NULL
                AND g.conversation_id>? ORDER BY g.conversation_id LIMIT 33""", (actor, cursor)).fetchall()
            views = [self._view(row) for row in rows]
            if actor == self.human_id:
                peers = db.execute("""SELECT * FROM peer_chats WHERE conversation_id>? AND
                    (first_id=? OR second_id=? OR (first_allows AND second_allows))
                    ORDER BY conversation_id LIMIT 33""", (cursor, actor, actor))
            elif self._is_human(actor):
                peers = db.execute("""SELECT * FROM peer_chats WHERE conversation_id>? AND
                    (first_id=? OR second_id=? OR EXISTS (
                        SELECT 1 FROM peer_chat_human_visibility v
                        WHERE v.conversation_id=peer_chats.conversation_id
                          AND v.target_human_id=? AND v.first_allows=1 AND v.second_allows=1
                    )) ORDER BY conversation_id LIMIT 33""", (cursor, actor, actor, actor))
            else:
                peers = db.execute("""SELECT * FROM peer_chats WHERE conversation_id>? AND
                    (first_id=? OR second_id=?) ORDER BY conversation_id LIMIT 33""", (cursor, actor, actor))
            views.extend(self._peer_view(db, row, actor) for row in peers)
            views += [self._view(self._conversation(db, actor, row[0])) for row in groups]
            views.sort(key=lambda row: row["conversation_id"])
            visible = views[:32]
            return _reply("known", {"conversations": visible,
                "next_cursor": visible[-1]["conversation_id"] if len(views) > 32 else None})

    @conversation_storage.admitted
    def stage(self, actor, conversation_id, body, operation_id, *, previous_id=None, mentions=(), membership_id=None):
        """Extend a private draft without recording any message or directed wake."""
        _identifier(operation_id)
        _identifier(conversation_id)
        for optional in (previous_id, membership_id):
            if optional is not None:
                _identifier(optional)
        if type(mentions) not in (tuple, list) or type(body) is not str or "\x00" in body or not (body or mentions):
            raise ValueError("Invalid message part")
        body.encode("utf8")
        if refused := self._unparsed_member_text(actor, body):
            return refused
        mentions = sorted({_identifier(member) for member in mentions})
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        fingerprint = digest(["part", actor, conversation_id, membership_id, previous_id, body, mentions])
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            conversation = self._conversation(db, actor, conversation_id)
            if conversation is None:
                return _reply("rejected", reason="conversation_access_unavailable")
            view = self._view(conversation)
            if view.get("read_only") or view.get("state") == "closed":
                return _reply("rejected", reason="conversation_read_only")
            if view.get("membership_id") != membership_id or view["kind"] == "private" and mentions:
                return _reply("rejected", reason="membership_conflict")
            if blocked := self._storage_block(db, len(canonical([body, mentions])) + 4096, 2):
                return _reply("rejected", reason=blocked)
            reason = conversation_transfer.append(db, actor, conversation_id, membership_id, operation_id,
                body, mentions, previous_id, self.clock(), HISTORY_NS, self.history_bytes)
            if reason:
                return _reply("rejected", reason=reason)
            result = _reply("known", {"operation_id": operation_id, "actor_id": actor,
                                      "conversation_id": conversation_id, "state": "staged", "created": True})
            self._record(db, actor, "stage", operation_id, fingerprint, result)
            return result

    @conversation_storage.admitted
    def publish(self, actor, last_part_id, operation_id):
        """Commit exactly the current draft tail under fresh authority and disk checks."""
        _identifier(operation_id)
        _identifier(last_part_id)
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        fingerprint = digest(["publish", actor, last_part_id])
        with self._database() as db:
            original = self._original(db, actor, operation_id, fingerprint)
            if original is not None:
                return original
            last = conversation_transfer.tail(db, actor, last_part_id, self.clock())
            if last is None:
                return _reply("rejected", reason="message_part_unavailable")
            body, mentions = conversation_transfer.assemble(db, last)
            if body.blank:
                return _reply("rejected", reason="empty_message")
            if refused := self._unparsed_member_text(actor, "".join(body.pieces())):
                return refused
            result = self._send(actor, last["conversation_id"], body, operation_id,
                                mentions, last["membership_id"], fingerprint)
            if result["status"] == "known":
                db.execute("DELETE FROM message_parts WHERE upload_id=?", (last["upload_id"],))
            return result

    @conversation_storage.admitted
    def send(self, actor, conversation_id, body, operation_id, *, mentions=(), membership_id=None):
        _identifier(operation_id)
        _identifier(conversation_id)
        if type(mentions) not in (list, tuple):
            raise ValueError("A structured mention list is required")
        mentions = sorted({_identifier(member) for member in mentions})
        if membership_id is not None:
            _identifier(membership_id)
        if type(body) is not str or not body.strip() or "\x00" in body:
            raise ValueError("A nonempty text message is required")
        body.encode("utf8")
        if refused := self._unparsed_member_text(actor, body):
            return refused
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        identity = ["send", actor, conversation_id, body]
        if mentions or membership_id is not None:
            identity += [mentions, membership_id]
        text = conversation_transfer.MessageText(lambda: (body,))
        return self._send(actor, conversation_id, text, operation_id, mentions, membership_id, digest(identity))

    def _send(self, actor, conversation_id, body, operation_id, mentions, membership_id, fingerprint):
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
                targets = [member for member in mentions if member != actor and not self._is_human(member)]
            else:
                if mentions or membership_id is not None:
                    return _reply("rejected", reason="private_mentions_not_supported")
                if "participant_ids" in conversation.keys():
                    if conversation["read_only"]:
                        return _reply("rejected", reason="conversation_read_only")
                    participants = list(conversation["participant_ids"])
                    observers = []
                    if conversation["human_visible"]:
                        observers.append(self.human_id)
                    for obs_row in db.execute(
                        "SELECT target_human_id FROM peer_chat_human_visibility "
                        "WHERE conversation_id=? AND first_allows=1 AND second_allows=1 ORDER BY target_human_id",
                        (conversation_id,),
                    ):
                        obs_id = obs_row[0]
                        if self._is_human(obs_id) and obs_id not in participants and obs_id not in observers:
                            observers.append(obs_id)
                    observer_set = set(observers)
                    participants.extend(observers)
                else:
                    observer_set = set()
                    participants = [conversation["human_id"], conversation["member_id"]]
                targets = [participant for participant in participants
                           if participant != actor and not self._is_human(participant)]
                if any(collaboration.closed(db, actor, peer) for peer in participants
                       if peer != actor and peer not in observer_set):
                    return _reply("rejected", reason="contact_unavailable")
            accepted_ns = self.clock()
            message_id = digest(["message", actor, operation_id])[:32]
            envelope = {"message_id": message_id, "conversation_id": conversation_id,
                "author_id": actor, "body": "", "accepted_ns": accepted_ns,
                "expires_ns": accepted_ns + HISTORY_NS}
            if is_group:
                envelope["mentions"] = mentions
            charge = len(canonical(envelope)) + body.size + ATTRIBUTED_BYTES
            # Include delivery rows and packed text in the peak before evicting a copy.
            changes = len(participants) + max(1, len(targets))
            if is_group:
                changes += len(set(participants).union(mentions))
            if blocked := self._storage_block(db, charge + 16384 + changes * 1024 + (body.count - 1) * 512,
                                              changes + 2):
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
                db.execute("INSERT INTO messages(message_id,conversation_id,author_id,body,accepted_ns,expires_ns,"
                    "charge,operation_id,mentions,content_hash,text_parts) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (message_id, conversation_id, actor, body.head, accepted_ns, accepted_ns + HISTORY_NS,
                     charge, operation_id, "[]", body.content_hash, body.count))
                body.write_tail(db, message_id)
                for item in recipients:
                    if item["retention"] == "accepted":
                        db.execute("INSERT INTO retention VALUES (?,?,?)", (item["member_id"], message_id, charge))
            retained = {item["member_id"] for item in recipients if item["retention"] == "accepted"}
            participants = set(participants)
            wakes = []
            for target in targets or [None]:
                wake_id = None
                if target is not None:
                    wake_id = digest(["wake", message_id, target] if is_group else ["wake", message_id])[:32]
                    if self._fresh_id is not None:
                        wake_id = _identifier(self._fresh_id(wake_id))
                target_retained = target in retained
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
                conversation_transfer.store_delivery(db, operation_id, payload.pop("recipients"), mentions)
                payload.update(kind="group", membership_id=membership_id, author_retained=actor in retained,
                    membership_generation=conversation["membership_generation"], version=conversation["version"],
                    recipient_count=len(recipients), mention_count=len(mentions), wake_count=len(targets))
            else:
                payload["wake"] = wakes[0]
            result = _reply("known", payload)
            self._record(db, actor, "send", operation_id, fingerprint, result)
            if is_group:
                conversation_transfer.delivery(db, payload)
            return result

    def pending_wakes(self, message_id):
        """Leave the writer before dispatch. Claim checks repeat the state test for every target."""
        cursor = ""
        while True:
            with self._database(snapshot=True) as db:
                rows = db.execute("SELECT * FROM wakes WHERE message_id=? AND state='pending' "
                                  "AND target_id>? ORDER BY target_id LIMIT 32", (message_id, cursor)).fetchall()
            for row in rows:
                yield self._wake(row)
            if len(rows) < 32:
                return
            cursor = rows[-1]["target_id"]

    def lookup(self, actor, operation_id, *, cursor=""):
        _identifier(operation_id)
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        with self._database(snapshot=True) as db:
            row = db.execute("SELECT * FROM receipts WHERE operation_id=? AND actor=?", (operation_id, actor)).fetchone()
            if row is None:
                return _reply("unknown", reason="operation_not_found")
            result = self._receipt_response(db, row, cursor=cursor)
            if result["status"] == "rejected" and row["kind"] in _GROUP_RECEIPTS | {"group_tombstone"}:
                action = {"action": row["kind"]} if row["kind"] in _GROUP_RECEIPTS else {}
                return _reply("known", {"operation_id": operation_id, "actor_id": actor,
                    "state": "refused", "reason": result["reason"], "created": False, **action})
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
        with self._database(snapshot=True) as db:
            conversation = self._conversation(db, actor, conversation_id)
            if conversation is None:
                return _reply("rejected", reason="conversation_access_unavailable")
            is_group = self._view(conversation)["kind"] == "group"
            joined = conversation["joined_sequence"] if is_group else 0
            rows = db.execute(f"""SELECT {_MESSAGE_HEAD} FROM messages m JOIN retention r ON r.message_id=m.message_id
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
            if row["state"] in {"refused", "ended", "not_requested"} or (
                    row["state"] == state and row["reason"] == reason):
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
        mapped = {"not_started": "refused", "completed": "ended", "failed": "ended", "cancelled": "ended",
                  "auth_required": "held", "waiting_permission": "held"}.get(state, state)
        if mapped not in {"ended", "held", "unknown", "refused"}:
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

    def unresolved_wakes(self):
        """Only original recipient identities, without any message content."""
        with self._database(snapshot=True) as db:
            return [self._wake(row) for row in db.execute(
                "SELECT * FROM wakes WHERE state IN ('admitted','running','held','unknown')")]

    def recover_wakes(self):
        """Fence interrupted handoff without inferring execution or retrying it."""
        with _classify_corruption(), self._database() as db:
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

    def source(self, member_id, message_id, *, include_body=True):
        _identifier(message_id)
        if not self._actor(member_id):
            return _reply("rejected", reason="conversation_source_unavailable")
        with self._database(snapshot=True) as db:
            row = db.execute("""SELECT m.* FROM messages m JOIN retention r ON r.message_id=m.message_id
                WHERE r.member_id=? AND m.message_id=? AND m.expires_ns>?""",
                (member_id, message_id, self.clock())).fetchone()
            if row is None or self._message_visible(db, member_id, row) is None:
                return _reply("rejected", reason="conversation_source_unavailable")
            # Share only a verified digest within this exact SQLite transaction.
            # Never reuse a grant, body, or verification across a write or reopen.
            cache = self._local.verified_sources
            key = (message_id, db.total_changes)
            verified = None if include_body else cache.get(key)
            if verified is None:
                verified = conversation_transfer.read_source(db, row, include_body=include_body)
                if verified is None:
                    return _reply("rejected", reason="conversation_source_unavailable")
                cache[key] = {"content_hash": verified["content_hash"]}
            result = {key: row[key] for key in ("message_id", "conversation_id", "author_id",
                                               "accepted_ns", "expires_ns")}
            if include_body:
                result["body"] = verified["body"]
            reference = self._reference({**result, "content_hash": verified["content_hash"]})
            result.update(reference)
            result["source_ref"] = reference
            return _reply("known", result)

    def context(self, member_id, wake_operation_id):
        """Resolve only the original directed wake's currently readable conversation."""
        _identifier(wake_operation_id)
        if self._is_human(member_id) or not self._actor(member_id):
            return _reply("rejected", reason="conversation_source_unavailable")
        with self._database(snapshot=True) as db:
            row = db.execute(f"""SELECT {_MESSAGE_HEAD} FROM messages m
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
            recent = db.execute(f"""SELECT {_MESSAGE_HEAD} FROM messages m JOIN retention r ON r.message_id=m.message_id
                WHERE r.member_id=? AND m.conversation_id=? AND m.sequence>? AND m.expires_ns>?
                ORDER BY m.sequence DESC LIMIT 32""", (member_id, conversation_id, joined, self.clock())).fetchall()
            selected = {item["message_id"]: item for item in recent}
            selected[row["message_id"]] = row
            result = {"conversation_id": conversation_id,
                "trigger_message_id": row["message_id"],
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
        with self._database(snapshot=True) as db:
            wake = db.execute("SELECT * FROM wakes WHERE operation_id=?", (operation_id,)).fetchone()
            if wake is None:
                if db.execute("SELECT 1 FROM purged_wakes WHERE identity=?", (digest([operation_id]),)).fetchone():
                    return False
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
        if self._is_human(member_id) or not self._actor(member_id):
            return {"messages": [], "invitations": []}
        with self._database(snapshot=True) as db:
            messages = db.execute("""SELECT m.message_id,m.conversation_id,m.sequence,m.expires_ns,
                gm.membership_id FROM messages m JOIN retention r ON r.message_id=m.message_id
                JOIN groups g ON g.conversation_id=m.conversation_id
                JOIN group_members gm ON gm.conversation_id=g.conversation_id AND gm.member_id=r.member_id
                WHERE r.member_id=? AND m.author_id!=? AND gm.left_ns IS NULL AND g.state='open'
                AND m.sequence>gm.joined_sequence AND m.expires_ns>?
                AND NOT EXISTS (SELECT 1 FROM wakes w WHERE w.message_id=m.message_id AND w.target_id=?)
                ORDER BY m.sequence DESC LIMIT 1""", (member_id, member_id, self.clock(), member_id)).fetchall()
            invitations = db.execute("""SELECT i.source_sequence,i.invitation_id,
                i.conversation_id,i.created_ns,i.expires_ns FROM group_invitations i
                JOIN groups g ON g.conversation_id=i.conversation_id
                JOIN group_members gm ON gm.conversation_id=i.conversation_id AND gm.member_id=i.inviter_id
                WHERE i.recipient_id=? AND i.state='pending' AND i.expires_ns>? AND g.state='open'
                AND gm.left_ns IS NULL AND gm.role IN ('owner','admin')
                ORDER BY i.source_sequence DESC LIMIT 1""", (member_id, self.clock())).fetchall()
            offers = db.execute("""SELECT sequence AS source_sequence,invitation_id,created_ns,expires_ns
                FROM offers WHERE recipient_id=? AND state IN ('pending','proposed') AND expires_ns>?
                ORDER BY sequence DESC LIMIT 1""", (member_id, self.clock())).fetchall()
            invitations.extend(offers)
            return {"messages": [self._autonomous_message(row) for row in messages],
                    "invitations": [self._autonomous_invitation(row) for row in invitations]}

    def autonomous_source_valid(self, member_id, source, *, admitted=False):
        """Recheck the exact source interval at each activity dispatch boundary."""
        if (self._is_human(member_id) or not self._actor(member_id) or type(source) is not dict
                or source.get("kind") not in {"message", "invitation"}):
            return False
        with self._database(snapshot=True) as db:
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
                    AND (state IN ('pending','proposed') OR (? AND state IN ('accepted','declined','forwarded')))""",
                    (member_id, source.get("source_id"), self.clock(), admitted)).fetchone()
                return row is not None and self._autonomous_invitation(row) == source
            row = db.execute("""SELECT i.source_sequence,i.invitation_id,
                i.conversation_id,i.created_ns,i.expires_ns FROM group_invitations i
                JOIN groups g ON g.conversation_id=i.conversation_id
                WHERE i.recipient_id=? AND i.invitation_id=? AND i.expires_ns>? AND g.state='open'
                AND (i.state='pending' OR (? AND i.state IN ('accepted','declined')))""",
                (member_id, source.get("source_id"), self.clock(), admitted)).fetchone()
            return row is not None and self._autonomous_invitation(row) == source

    def published_contacts(self, members):
        with self._database(snapshot=True) as db:
            return {member for member in members if db.execute(
                "SELECT 1 FROM published_contacts WHERE member_id=?", (member,)).fetchone()}

    def maintenance(self, *, background=False):
        """Background sweeps yield to writers. Explicit cleanup keeps its usual ordering."""
        transaction = self._database(timeout=0) if background else self._database()
        with transaction as db:
            count, more = self._prune(db)
            return _reply("known", {"reclaimed_messages": count, "more": more, "observed_at_ns": self.clock()})

    def snapshot_usage(self, actor):
        if not self._actor(actor):
            return _reply("rejected", reason="conversation_access_unavailable")
        # _used enforces the exact expiry independently of bounded reclamation.
        with self._database(snapshot=True) as db:
            result = {"member_id": actor, "used_bytes": self._used(db, actor),
                "limit_bytes": self.history_bytes, "retention_seconds": HISTORY_NS // 1_000_000_000,
                "observed_at_ns": self.clock(), "charge_attribution_bytes": ATTRIBUTED_BYTES}
            if actor == self.human_id:
                result["physical"] = conversation_storage.snapshot(db, self.disk_free, self._external_reserve)

            return _reply("known", result)

    def groups_owned_by(self, owners):
        """List the groups that the departure would purge, including closed groups."""
        with self._database(snapshot=True) as db:
            return [row[0] for row in db.execute(
                "SELECT conversation_id FROM groups WHERE owner_id IN (SELECT value FROM json_each(?)) "
                "ORDER BY conversation_id", (json.dumps(owners),))]

    @staticmethod
    def _purge_wakes(db, send_id):
        # Pending handoffs have no external effects. A claimed handoff keeps
        # its exact target and operation until an original observation settles it.
        # A terminal digest prevents a later retry treating it as an ordinary turn.
        removable = f"(state='pending' OR NOT ({conversation_storage.UNSETTLED}))"
        rows = db.execute(f"SELECT operation_id FROM wakes WHERE send_operation_id=? AND {removable}", (send_id,))
        db.executemany("INSERT OR IGNORE INTO purged_wakes VALUES (?)",
                       ((digest([row[0]]),) for row in rows if row[0]))
        db.execute(f"DELETE FROM wakes WHERE send_operation_id=? AND {removable}", (send_id,))

    @staticmethod
    def _purge_group_receipts(db, owner_id):
        # Original operations are actor-bound. Keep just enough to identify a
        # duplicate and its outcome, including sends whose bodies already aged out.
        after = ""
        while True:
            rows = db.execute("""SELECT operation_id,kind,response FROM receipts
                WHERE operation_id>? AND json_extract(CAST(response AS TEXT),'$.result.conversation_id')
                    IN (SELECT conversation_id FROM groups WHERE owner_id=?)
                ORDER BY operation_id LIMIT ?""", (after, owner_id, _BATCH)).fetchall()
            if not rows:
                return
            after = rows[-1]["operation_id"]
            for row in rows:
                original = json.loads(row["response"])["result"]
                minimal = {key: original[key] for key in ("operation_id", "actor_id", "conversation_id",
                           "message_id", "author_id", "kind", "version", "invitation_id", "state") if key in original}
                minimal.update(purged=True, expired=True, created=False)
                kind = "group_tombstone"
                if row["kind"] in {"send", "send_tombstone"}:
                    kind = "send_tombstone"
                    if "author_retained" in original:
                        minimal["saved"] = original["author_retained"]
                    elif "saved" in original:
                        minimal["saved"] = original["saved"]
                    db.execute("DELETE FROM group_delivery WHERE send_operation_id=?", (row["operation_id"],))
                    ConversationStore._purge_wakes(db, row["operation_id"])
                db.execute("UPDATE receipts SET kind=?,response=? WHERE operation_id=?",
                           (kind, canonical(_reply("known", minimal)), row["operation_id"]))

    def purge_groups_owned_by(self, owner_id):
        """Close and thoroughly purge all data of every group owned by a departing actor."""
        _identifier(owner_id)
        with self._database() as db:
            groups = [row[0] for row in db.execute(
                "SELECT conversation_id FROM groups WHERE owner_id=? ORDER BY conversation_id",
                (owner_id,),
            )]
            if groups:
                self._purge_group_receipts(db, owner_id)
            purged_messages = 0
            for gid in groups:
                purged_messages += db.execute(
                    "SELECT count(*) FROM messages WHERE conversation_id=?", (gid,)
                ).fetchone()[0]
                db.execute("DELETE FROM message_parts WHERE conversation_id=?", (gid,))
                db.execute(
                    "DELETE FROM retention WHERE message_id IN "
                    "(SELECT message_id FROM messages WHERE conversation_id=?)",
                    (gid,),
                )
                db.execute("DELETE FROM messages WHERE conversation_id=?", (gid,))
                db.execute("DELETE FROM group_invitations WHERE conversation_id=?", (gid,))
                db.execute("DELETE FROM group_members WHERE conversation_id=?", (gid,))
                db.execute("DELETE FROM groups WHERE conversation_id=?", (gid,))
            return _reply("known", {
                "owner_id": owner_id,
                "purged_groups": groups,
                "purged_messages": purged_messages,
            })

    def purge_actor_data(self, actor_id):
        """Remove a departing actor's memberships, retained copies, drafts, and pending offers."""
        _identifier(actor_id)
        with self._database() as db:
            now = self.clock()
            self._expire_invitations(db)
            db.execute("UPDATE offers SET state='expired',decision_ns=expires_ns "
                       "WHERE (inviter_id=? OR recipient_id=?) AND state IN ('pending','proposed') AND expires_ns<=?",
                       (actor_id, actor_id, now))
            joined = [row[0] for row in db.execute(
                "SELECT conversation_id FROM group_members WHERE member_id=? AND left_ns IS NULL",
                (actor_id,),
            )]
            for gid in joined:
                self._depart(db, gid, actor_id)
                db.execute("UPDATE groups SET version=version+1 WHERE conversation_id=?", (gid,))
            db.execute("UPDATE group_invitations SET state='revoked',decision_ns=? "
                       "WHERE (inviter_id=? OR recipient_id=?) AND state='pending'",
                       (now, actor_id, actor_id))
            db.execute("UPDATE wakes SET state='refused',reason='member_unavailable',updated_ns=? "
                       "WHERE target_id=? AND state='pending'", (now, actor_id))
            db.execute("DELETE FROM peer_chat_human_visibility WHERE target_human_id=?", (actor_id,))
            db.execute("DELETE FROM message_parts WHERE actor=?", (actor_id,))
            db.execute("DELETE FROM retention WHERE member_id=?", (actor_id,))
            db.execute("DELETE FROM messages WHERE NOT EXISTS "
                       "(SELECT 1 FROM retention r WHERE r.message_id=messages.message_id)")
            db.execute("DELETE FROM published_contacts WHERE member_id=?", (actor_id,))
            db.execute("DELETE FROM closed_contacts WHERE actor_id=? OR peer_id=?", (actor_id, actor_id))
            db.execute("UPDATE offers SET state='revoked',decision_ns=?,terms=NULL "
                       "WHERE (inviter_id=? OR recipient_id=?) AND state IN ('pending','proposed')",
                       (now, actor_id, actor_id))
            return _reply("known", {"actor_id": actor_id, "departed_groups": joined})
