"""Finite ordinary-turn retention, with permanent effect-identity tombstones."""

from contextlib import contextmanager
import json
import math
import sqlite3

from reef._foundation import canonical, safe_directory
from reef.brains._impl import operation_receipts


MAX_AGE_SECONDS = 604800
HARNESS_BYTES = 256 * 1024 * 1024
HARNESS_RESERVE_BYTES = 16 * 1024 * 1024
MANAGER_BYTES = 16 * 1024 * 1024
MANAGER_RESERVE_BYTES = 4 * 1024 * 1024
MANAGER_TURN_BYTES = 2 * 1024 * 1024 + 65536
TERMINAL = {"completed", "failed", "cancelled"}


def private_uri(root, name):
    import os
    import stat

    def private(path, *, directory=False):
        observed = path.lstat()
        if (path.is_symlink() or (not directory and observed.st_nlink != 1)
                or not (stat.S_ISDIR(observed.st_mode) if directory else stat.S_ISREG(observed.st_mode))):
            raise PermissionError("Transcript storage is missing or redirected")
        if os.name == "posix" and (observed.st_uid != os.geteuid()
                or (stat.S_IMODE(observed.st_mode) & 0o077 if directory
                    else stat.S_IMODE(observed.st_mode) != 0o600)):
            raise PermissionError("Transcript storage must be owner-private")

    root = safe_directory(root)
    private(root, directory=True)
    path = root / name
    if path.parent != root or path.resolve() != path:
        raise ValueError("Transcript store is missing or redirected")
    private(path)
    for suffix in ("-journal", "-wal", "-shm"):
        sidecar = path.with_name(path.name + suffix)
        if sidecar.exists() or sidecar.is_symlink():
            private(sidecar)
    return path.as_uri() + "?mode=rw"


@contextmanager
def database(root, name):
    db = sqlite3.connect(private_uri(root, name), uri=True, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA secure_delete=ON")
        yield db
    finally:
        db.close()


def deadline(value, created):
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return 0
    return min(value, created + MAX_AGE_SECONDS)


def charge(document):
    size = len(canonical(document).encode("ascii"))
    if ("transcript_expires" in document and not document.get("transcript_expired")
            and document["state"] not in TERMINAL):
        return max(size, document["settings"]["max_journal_bytes"])
    return size


def scrub(document, *, terminal=None, reason="transcript_expired"):
    """Retain only identities, observations and accounting; never a resumable body."""
    if document.get("transcript_expired"):
        terminal = document.get("transcript_terminal_state")
        reason = "transcript_storage_unavailable" if document.get("reason") == "transcript_storage_unavailable" else "transcript_expired"
    values = {key: document[key] for key in (
        "prompt_hash", "connection_hash", "model_steps", "tool_calls", "usage", "created", "settings",
        "transcript_expires", "transcript_sources") if key in document}
    values.update(state=terminal if terminal in TERMINAL else "held", phase="transcript_expired",
                  original_phase=document.get("original_phase", document.get("phase")),
                  final="", context=[], reason=reason, transcript_expired=True,
                  transcript_terminal_state=terminal if terminal in TERMINAL else None)
    values["steps"] = [{key: item[key] for key in (
        "index", "kind", "phase", "dispatch_id", "dispatch_state", "dispatch_reported",
        "dispatch_admitted", "payload_hash", "response_id") if key in item} for item in document.get("steps", [])]
    values["calls"] = []
    for item in document.get("calls", []):
        retained = {key: item[key] for key in ("call_id", "name", "binding", "operation_id", "reference",
            "phase", "dispatch_state", "dispatch_reported", "dispatch_admitted", "invalidated") if key in item}
        retained["arguments"] = "{}"
        outcome = item.get("result")
        retained["result"] = {"status": outcome.get("status")} if isinstance(outcome, dict) else None
        values["calls"].append(retained)
    document.clear()
    document.update(values)


def settled(document):
    """Evidence sufficient for an explicit stop, never a replay permission."""
    for collection, complete in ((document.get("steps", []), {"completed", "not_sent"}),
                                 (document.get("calls", []), {"complete", "queued"})):
        for item in collection:
            if (item.get("phase") not in complete or item.get("dispatch_state") == "unknown"
                    or item.get("dispatch_admitted") and item.get("dispatch_state") != "settled"):
                return False
    return True


def manager_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS transcript_retention (
        operation_key TEXT PRIMARY KEY, expires REAL NOT NULL, expired INTEGER NOT NULL DEFAULT 0)""")


def manager_expired(db, key):
    return db.execute("SELECT 1 FROM transcript_retention WHERE operation_key=? AND expired=1", (key,)).fetchone() is not None


def manager_charge(db):
    total = 0
    by_operation = {}
    for table in ("operations", "events", "permissions", "bindings", "transcript_retention", "receipt_profiles"):
        for row in db.execute("SELECT * FROM " + table):
            size = len(canonical(dict(row)).encode("ascii"))
            total += size
            key = row["operation_key"] if "operation_key" in row.keys() else None
            if key is not None:
                by_operation[key] = by_operation.get(key, 0) + size
    for row in db.execute("SELECT o.operation_key,o.state FROM operations o JOIN transcript_retention t "
                          "ON o.operation_key=t.operation_key WHERE t.expired=0"):
        if row["state"] not in TERMINAL:
            total += max(0, MANAGER_TURN_BYTES - by_operation.get(row["operation_key"], 0))
    return total


def expire_manager(db, operations, now):
    requested = {(item["member_id"], item["operation_id"]) for item in operations}
    for member, operation in requested:
        row = db.execute("SELECT operation_key FROM operations WHERE member_id=? AND operation_id=? "
                         "AND action='submit'", (member, operation)).fetchone()
        if row:
            db.execute("INSERT OR IGNORE INTO transcript_retention(operation_key,expires) VALUES (?,?)", (row[0], now))
    rows = db.execute("SELECT o.*,t.expires,t.expired FROM operations o JOIN transcript_retention t "
                      "ON o.operation_key=t.operation_key").fetchall()
    result = []
    for row in rows:
        if not row["expired"] and row["expires"] > now and (row["member_id"], row["operation_id"]) not in requested:
            continue
        result.append({"member_id": row["member_id"], "operation_id": row["operation_id"]})
        if row["expired"]:
            continue
        key = row["operation_key"]
        db.execute("UPDATE transcript_retention SET expired=1 WHERE operation_key=?", (key,))
        db.execute("UPDATE operations SET prompt=NULL,answer=NULL WHERE operation_key=? OR target_key=?", (key, key))
        for event in db.execute("SELECT sequence,payload FROM events WHERE operation_key=?", (key,)).fetchall():
            payload = json.loads(event["payload"])
            safe = {name: payload[name] for name in ("kind", "item_id", "request_id") if name in payload}
            safe["transcript_expired"] = True
            db.execute("UPDATE events SET payload=? WHERE sequence=?", (canonical(safe), event["sequence"]))
        db.execute("UPDATE permissions SET options='[]',resolved=1 WHERE operation_key=?", (key,))
        if row["state"] not in TERMINAL:
            db.execute("UPDATE operations SET state='held' WHERE operation_key=?", (key,))
            db.execute("UPDATE bindings SET state='held',reason='transcript_expired' WHERE active_key=?", (key,))
        # Existing result snapshots contain no body, but their state must not
        # advertise a resumable running turn after its transcript is removed.
        if row["result"] and row["state"] not in TERMINAL:
            saved = operation_receipts.decode(db, row)
            saved["operation_state"] = "held"
            if isinstance(saved.get("brain"), dict):
                saved["brain"].update(state="held", reason="transcript_expired")
            db.execute("UPDATE operations SET result=? WHERE operation_key=?", (canonical(saved), key))
    return result
