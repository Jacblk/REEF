"""Finite ordinary-turn retention, with permanent effect-identity tombstones."""

from contextlib import contextmanager
import json
import math
import sqlite3

from reef._foundation import canonical, check_sqlite_sidecars, digest, safe_directory, sqlite_busy_timeout
from reef.brains.contracts import INCOMPLETE_STOP_REASONS, provider_diagnostic, stream_diagnostic
from reef.brains._impl import operation_receipts


MAX_AGE_SECONDS = 604800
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
    check_sqlite_sidecars(path, exact_mode=0o600)
    return path.as_uri() + "?mode=rw"


@contextmanager
def database(root, name, *, timeout=5):
    db = sqlite3.connect(private_uri(root, name), uri=True, timeout=sqlite_busy_timeout(timeout), isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA synchronous=FULL")
        db.execute("PRAGMA secure_delete=ON")
        yield db
    finally:
        db.close()


def turns(db):
    """Walk a finite snapshot of row IDs without pinning a read across callbacks."""
    last = db.execute("SELECT max(rowid) FROM turns").fetchone()[0]
    cursor = 0
    while last is not None and cursor < last:
        batch = db.execute("SELECT rowid,turn_key,identity,document FROM turns "
                           "WHERE rowid>? AND rowid<=? ORDER BY rowid LIMIT 4", (cursor, last)).fetchall()
        if not batch:
            break
        yield from batch
        cursor = batch[-1]["rowid"]


def deadline(value, created):
    if value is None:
        return None
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return 0
    return min(value, created + MAX_AGE_SECONDS)


def _keep_uses(document, target):
    """Review can count prior uses without retaining a summary or its text."""
    used = set(document.get("memory_uses", ()))
    for segment in document.get("context_segments", []):
        for token in segment.get("dependencies", []):
            if token.startswith(("record:", "current:")):
                used.add(digest(token.partition(":")[2]))
    if used:
        target["memory_uses"] = sorted(used)


def _step_receipt(step, fields):
    """Keep exact numeric counters by dispatch without retaining adapter payloads."""
    kept = {key: step[key] for key in fields if key in step}
    stop = step.get("stop_reason")
    if step.get("status") == "incomplete" and type(stop) is str and stop in INCOMPLETE_STOP_REASONS:
        kept.update(status="incomplete", stop_reason=stop)
    usage = step.get("usage")
    if type(usage) is dict:
        kept["usage"] = {key: value for key in ("input_tokens", "output_tokens")
                         if type(value := usage.get(key)) is int and value >= 0}
    return kept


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
    values["steps"] = [_step_receipt(item, (
        "index", "kind", "phase", "dispatch_id", "dispatch_state", "dispatch_reported",
        "dispatch_admitted", "payload_hash", "client_group", "resume_id", "retries", "retry_reason",
        "possible_duplicate_charge")) for item in document.get("steps", [])]
    values["calls"] = []
    for item in document.get("calls", []):
        retained = {key: item[key] for key in ("binding", "operation_id", "reference",
            "phase", "dispatch_state", "dispatch_reported", "dispatch_admitted", "invalidated") if key in item}
        retained["arguments"] = "{}"
        outcome = item.get("result")
        retained["result"] = {"status": outcome.get("status")} if isinstance(outcome, dict) else None
        values["calls"].append(retained)
    _keep_uses(document, values)
    document.clear()
    document.update(values)


def terminal_receipt(document):
    """Rebuild the original effect record from allowed fields only.

    In particular no provider message, response ID, model-generated call ID,
    free-form tool name, request text, summary or adapter payload survives.
    """
    result = {name: document[name] for name in (
        "state", "phase", "reason", "prompt_hash", "connection_hash", "usage", "created", "model_steps",
        "tool_calls", "transcript_expired", "transcript_terminal_state") if name in document}
    result.update(content_cleared=True, context=[], final="", steps=[], calls=[])
    dispatch = ("phase", "dispatch_state", "dispatch_reported", "dispatch_admitted")
    for step in document["steps"]:
        kept = _step_receipt(step, (*dispatch, "index", "kind", "dispatch_id", "resume_id",
                                    "client_group", "delivery", "possible_duplicate_charge", "rejection_reason"))
        if diagnostic := provider_diagnostic(step.get("provider_observation")):
            kept["provider_observation"] = diagnostic
        if observation := stream_diagnostic(step.get("stream_observation")):
            kept["stream_observation"] = observation
        result["steps"].append(kept)
    for item in document["calls"]:
        kept = {key: item[key] for key in (*dispatch, "operation_id", "reference", "invalidated") if key in item}
        outcome = item.get("result")
        kept["result"] = {"status": outcome.get("status")} if isinstance(outcome, dict) else None
        result["calls"].append(kept)
    _keep_uses(document, result)
    return result


def report_after_clear(previous, current):
    """The only writes still permitted are receipts for the original dispatches."""
    if current.get("state") != previous["state"] or current.get("phase") != previous["phase"]:
        return previous
    for collection, identity in (("steps", "dispatch_id"), ("calls", "operation_id")):
        reports = {entry[identity]: entry for entry in current.get(collection, []) if identity in entry}
        for item in previous[collection]:
            report = reports.get(item.get(identity))
            if not report or item["phase"] != report.get("phase"):
                continue
            state = report.get("dispatch_state")
            if state in {"unknown", "settled"} and item.get("dispatch_state") in {state, None}:
                item["dispatch_state"] = state
                if report.get("dispatch_reported") == state:
                    item["dispatch_reported"] = state
    return previous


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
    db.execute("CREATE INDEX IF NOT EXISTS control_history ON operations(target_key) WHERE target_key IS NOT NULL")
    db.execute("CREATE INDEX IF NOT EXISTS pending_permissions ON permissions(operation_key) WHERE resolved=0")
    db.execute("CREATE INDEX IF NOT EXISTS active_deadlines ON transcript_retention(expires) WHERE expired=0")


def manager_expired(db, key):
    return db.execute("SELECT 1 FROM transcript_retention WHERE operation_key=? AND expired=1", (key,)).fetchone() is not None


def close_manager(db, key):
    """Finish any pre-upgrade pause under the same writer as settlement."""
    db.execute("UPDATE operations SET prompt=NULL,answer=NULL WHERE (operation_key=? OR target_key=?) "
               "AND (prompt IS NOT NULL OR answer IS NOT NULL)", (key, key))
    for event in db.execute("SELECT sequence,payload FROM events WHERE operation_key=?", (key,)).fetchall():
        payload = json.loads(event["payload"])
        kept = {name: payload[name] for name in ("kind", "item_id", "request_id") if name in payload}
        kept["content_cleared"] = True
        if kept != payload:
            db.execute("UPDATE events SET payload=? WHERE sequence=?", (canonical(kept), event["sequence"]))
    db.execute("UPDATE permissions SET options='[]',resolved=1 WHERE operation_key=?", (key,))
    db.execute("DELETE FROM transcript_retention WHERE operation_key=?", (key,))


def expire_manager(db, operations, now):
    # Ordinary reads need only newly due entries. Explicit maintenance also
    # reports old expiries for reconciliation with the other store.
    requested = {(item["member_id"], item["operation_id"]) for item in (operations or ())}
    for member, operation in requested:
        row = db.execute("SELECT operation_key FROM operations WHERE member_id=? AND operation_id=? "
                         "AND action='submit'", (member, operation)).fetchone()
        if row:
            db.execute("INSERT OR IGNORE INTO transcript_retention(operation_key,expires) VALUES (?,?)", (row[0], now))
    query = ("SELECT o.operation_key,o.member_id,o.generation,o.operation_id,o.state,o.result,t.expires,t.expired "
             "FROM transcript_retention t JOIN operations o ON o.operation_key=t.operation_key")
    if operations is None:
        rows = db.execute(query + " WHERE t.expired=0 AND t.expires<=?", (now,)).fetchall()
    else:
        rows = db.execute(query).fetchall()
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
