"""Unpublished chat parts and paged group receipts in the conversation writer."""

import hashlib
import json

from reef._foundation import canonical, digest
from .page_cursor import parse_cursor


PART_CHARS = 1200


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS message_parts (
        operation_id TEXT PRIMARY KEY, actor TEXT NOT NULL, upload_id TEXT NOT NULL,
        position INTEGER NOT NULL, conversation_id TEXT NOT NULL, membership_id TEXT,
        body TEXT NOT NULL, mentions TEXT NOT NULL, charge INTEGER NOT NULL, expires_ns INTEGER NOT NULL,
        UNIQUE(upload_id,position))""")
    db.execute("CREATE INDEX IF NOT EXISTS draft_owner ON message_parts(actor,expires_ns,charge)")
    db.execute("CREATE INDEX IF NOT EXISTS draft_expiry ON message_parts(expires_ns)")
    db.execute("""CREATE TABLE IF NOT EXISTS group_delivery (
        send_operation_id TEXT NOT NULL, member_id TEXT NOT NULL, retention TEXT,
        reason TEXT, mentioned INTEGER NOT NULL, PRIMARY KEY(send_operation_id,member_id)) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS directed_recipients ON group_delivery(send_operation_id,member_id) "
               "WHERE mentioned=1")
    db.execute("""CREATE TABLE IF NOT EXISTS message_text (
        message_id TEXT NOT NULL, part INTEGER NOT NULL, body TEXT NOT NULL,
        PRIMARY KEY(message_id,part)) WITHOUT ROWID""")
    db.execute("""CREATE TRIGGER IF NOT EXISTS remove_message_text AFTER DELETE ON messages
        BEGIN DELETE FROM message_text WHERE message_id=old.message_id; END""")
    columns = {row["name"] for row in db.execute("PRAGMA table_info(messages)")}
    if "text_parts" not in columns:
        db.execute("ALTER TABLE messages ADD COLUMN text_parts INTEGER NOT NULL DEFAULT 1")
    if "content_hash" not in columns:
        db.execute("ALTER TABLE messages ADD COLUMN content_hash TEXT")


def expire(db, now, batch):
    return db.execute("DELETE FROM message_parts WHERE rowid IN (SELECT rowid FROM message_parts "
                      "WHERE expires_ns<=? ORDER BY expires_ns LIMIT ?)", (now, batch)).rowcount


def tail(db, actor, operation, now):
    # Consumption, expiry, another author or an incomplete prefix are indistinguishable.
    return db.execute("""SELECT p.* FROM message_parts p WHERE p.actor=? AND p.operation_id=?
        AND p.expires_ns>? AND NOT EXISTS (SELECT 1 FROM message_parts newer
        WHERE newer.upload_id=p.upload_id AND newer.position>p.position)""", (actor, operation, now)).fetchone()


def append(db, actor, conversation, membership, operation, body, mentions, previous, now, lifetime, capacity):
    upload, position, expiry = operation, 0, now + lifetime
    if previous:
        prior = tail(db, actor, previous, now)
        if prior is None or prior["conversation_id"] != conversation or prior["membership_id"] != membership:
            return "message_part_unavailable"
        upload, position, expiry = prior["upload_id"], prior["position"] + 1, prior["expires_ns"]
    # Incomplete text cannot evict anyone's delivered copy. Share one staging
    # allowance per author across all conversations and enforce physical admission too.
    charge = len(canonical(body)) - 2 + 35 * len(mentions)
    used = db.execute("SELECT coalesce(sum(charge),0) FROM message_parts WHERE actor=? AND expires_ns>?",
                      (actor, now)).fetchone()[0]
    if charge + used > capacity:
        return "history_capacity_unavailable"
    db.execute("INSERT INTO message_parts VALUES (?,?,?,?,?,?,?,?,?,?)",
               (operation, actor, upload, position, conversation, membership, body, canonical(mentions), charge, expiry))
    return None


def _draft(db, last):
    count = 0
    for row in db.execute("SELECT * FROM message_parts WHERE upload_id=? ORDER BY position", (last["upload_id"],)):
        if (row["position"] != count or row["actor"] != last["actor"]
                or row["conversation_id"] != last["conversation_id"] or row["membership_id"] != last["membership_id"]
                or row["expires_ns"] != last["expires_ns"]):
            raise ValueError("Inconsistent message parts")
        yield row
        count += 1
    if count != last["position"] + 1:
        raise ValueError("Incomplete message parts")


def assemble(db, last):
    """Two passes over one writer snapshot. A draft never needs a combined string."""
    mentions = set()

    def pieces():
        for row in _draft(db, last):
            mentions.update(json.loads(row["mentions"]))
            yield row["body"]

    return MessageText(pieces), sorted(mentions)


class MessageText:
    """Charge the exact canonical text and keep small messages in their original form."""

    def __init__(self, pieces):
        self.pieces = pieces
        self.size, self.head, self.blank = 0, "", True
        checksum = hashlib.sha256()
        length = 0
        for piece in pieces():
            length += len(piece)
            self.size += len(canonical(piece)) - 2
            checksum.update(piece.encode("utf8"))
            if self.blank and piece.strip():
                self.blank = False
            if len(self.head) < 16382:
                self.head += piece[:16382 - len(self.head)]
        self.content_hash = checksum.hexdigest()
        self.count = 1
        if self.size > 16382:
            self.count = (length + PART_CHARS - 1) // PART_CHARS
            self.head = self.head[:PART_CHARS]

    def write_tail(self, db, message_id):
        if self.count == 1:
            return

        def remaining():
            carry, part = "", 0
            for piece in self.pieces():
                text = carry + piece
                end = len(text) - len(text) % PART_CHARS
                for start in range(0, end, PART_CHARS):
                    if part:
                        yield message_id, part, text[start:start + PART_CHARS]
                    part += 1
                carry = text[end:]
            if carry:
                yield message_id, part, carry
                part += 1
            if part != self.count:
                raise ValueError("Incomplete message body")

        db.executemany("INSERT INTO message_text VALUES (?,?,?)", remaining())


def read_source(db, row, *, include_body):
    """Verify even an unrequested body before admitting its exact source reference."""
    checksum = hashlib.sha256(row["body"].encode("utf8"))
    pieces = [row["body"]] if include_body else None
    count = 1
    if row["text_parts"] > 1:
        for part, body in db.execute("SELECT part,body FROM message_text WHERE message_id=? ORDER BY part",
                                     (row["message_id"],)):
            if part != count:
                return None
            count += 1
            checksum.update(body.encode("utf8"))
            if include_body:
                pieces.append(body)
    actual = checksum.hexdigest()
    if count != row["text_parts"] or row["content_hash"] is not None and row["content_hash"] != actual:
        return None
    result = {"content_hash": actual}
    if include_body:
        result["body"] = "".join(pieces)
    return result


def store_delivery(db, operation, recipients, mentions):
    """Membership at acceptance cannot be reconstructed from a later roster."""
    retained = {item["member_id"]: item for item in recipients}
    named = set(mentions)
    db.executemany("INSERT INTO group_delivery VALUES (?,?,?,?,?)", (
        (operation, member, retained.get(member, {}).get("retention"), retained.get(member, {}).get("reason"),
         int(member in named)) for member in retained.keys() | named))


def delivery(db, result, cursor=""):
    """Read a bounded receipt page. Wake state always comes from the authoritative row."""
    operation = result["operation_id"]
    version = digest([result["author_id"], operation, result["message_id"], result.get("expired", False)])
    prior, start = parse_cursor(cursor)
    size = max(result.get(key, 0) for key in ("recipient_count", "mention_count", "wake_count"))
    if prior and (version != prior or start >= size):
        return False
    if not result.get("expired"):
        result["recipients"] = [dict(row) for row in db.execute(
            "SELECT member_id,retention,reason FROM group_delivery WHERE send_operation_id=? "
            "AND retention IS NOT NULL ORDER BY member_id LIMIT 32 OFFSET ?", (operation, start))]
        result["mentions"] = [row[0] for row in db.execute(
            "SELECT member_id FROM group_delivery WHERE send_operation_id=? "
            "AND mentioned=1 ORDER BY member_id LIMIT 32 OFFSET ?", (operation, start))]
    result["wakes"] = [dict(row) for row in db.execute(
        "SELECT target_id AS member_id,operation_id,state,reason FROM wakes WHERE send_operation_id=? "
        "AND operation_id IS NOT NULL ORDER BY target_id LIMIT 32 OFFSET ?", (operation, start))]
    result["next_cursor"] = f"{version}:{start + 32}" if start + 32 < size else ""
    return True
