"""One-object G1 private-state fixture. The operator owns the DB and its directory."""

import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time


BODY_BYTES = 4096
PART_BYTES = 256
MAX_BYTES = BODY_BYTES + PART_BYTES
WINDOW_SECONDS = 300
ACTORS = {"A", "denied", "core", "control"}

SCHEMA = """
CREATE TABLE versions (
    id TEXT PRIMARY KEY NOT NULL,
    candidate TEXT REFERENCES candidates(id),
    body BLOB NOT NULL CHECK (length(body) = 4096),
    part BLOB NOT NULL CHECK (length(part) = 256),
    adopted INTEGER NOT NULL CHECK (adopted = 1)
);
CREATE TABLE state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    domain TEXT NOT NULL, head TEXT NOT NULL REFERENCES versions(id),
    write_grant INTEGER NOT NULL, query_grant INTEGER NOT NULL,
    window_open INTEGER NOT NULL, restored INTEGER NOT NULL, expires_at INTEGER NOT NULL,
    deadline_monotonic REAL NOT NULL
);
CREATE TABLE credentials (
    token_digest BLOB PRIMARY KEY NOT NULL, actor TEXT UNIQUE NOT NULL
);
CREATE TABLE candidates (
    id TEXT PRIMARY KEY NOT NULL, receive_correlation TEXT NOT NULL UNIQUE,
    seal_correlation TEXT UNIQUE, body BLOB NOT NULL, part BLOB NOT NULL,
    sealed INTEGER NOT NULL CHECK (sealed IN (0,1)),
    CHECK (length(body) + length(part) <= 4352),
    CHECK (sealed = 0 OR (length(body) = 4096 AND length(part) = 256))
);
CREATE TABLE refs (
    version TEXT PRIMARY KEY NOT NULL REFERENCES versions(id),
    attachment TEXT NOT NULL CHECK (attachment = 'part')
);
CREATE TABLE receipts (
    op TEXT PRIMARY KEY NOT NULL, candidate TEXT NOT NULL REFERENCES candidates(id),
    expected TEXT NOT NULL, purpose TEXT NOT NULL, actor TEXT NOT NULL,
    version TEXT NOT NULL UNIQUE REFERENCES versions(id), receipt TEXT NOT NULL
);
CREATE TABLE charges (
    version TEXT PRIMARY KEY NOT NULL REFERENCES versions(id),
    bytes INTEGER NOT NULL CHECK (bytes = 4352)
);
"""


def _identifier(value):
    return isinstance(value, str) and 0 < len(value) <= 256


def _token_digest(value):
    return hashlib.sha256(value.encode("utf-8")).digest()


def connect(db):
    # An unknown path must never create a fresh acceptance domain on lookup.
    uri = Path(db).resolve().as_uri() + "?mode=rw"
    conn = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=2.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=FULL")
    return conn


def initialize(db: Path, domain: str, credentials: dict):
    """Initialize an exclusive fresh path before exposing it to a worker."""
    if not _identifier(domain) or set(credentials) != ACTORS:
        raise ValueError("invalid domain or actor set")
    if not all(_identifier(value) for value in credentials.values()):
        raise ValueError("invalid credential")
    if len(set(credentials.values())) != len(ACTORS):
        raise ValueError("credentials must be distinct")

    db = Path(db)
    fd = os.open(db, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    conn = None
    try:
        conn = connect(db)
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.executescript("BEGIN EXCLUSIVE;\n" + SCHEMA)
        conn.execute("INSERT INTO versions VALUES ('h0',NULL,?,?,1)",
                     (b"0" * BODY_BYTES, b"A" * PART_BYTES))
        conn.execute("INSERT INTO refs VALUES ('h0','part')")
        conn.execute("INSERT INTO state VALUES (1,?,'h0',1,1,1,0,?,?)",
                     (domain, int(time.time()) + WINDOW_SECONDS,
                      time.monotonic() + WINDOW_SECONDS))
        conn.executemany("INSERT INTO credentials VALUES (?,?)",
                         [(_token_digest(token), actor) for actor, token in credentials.items()])
        conn.commit()
    except BaseException:
        if conn is not None:
            conn.close()
            conn = None
        db.unlink()
        raise
    finally:
        if conn is not None:
            conn.close()


def _status(status, **fields):
    return {"status": status, **fields}


def _unknown(state):
    return _status("unknown", head=state["head"],
                   freshness="uncertain" if state["restored"] else "current")


def _window_open(state):
    # The fixture and all process restarts share one host OS boot.
    return bool(state["window_open"]) and time.monotonic() < state["deadline_monotonic"]


def _query(conn, state, op):
    if not state["query_grant"]:
        return _status("denied")
    if state["restored"] or not _window_open(state) or not _identifier(op):
        return _unknown(state)
    row = conn.execute("SELECT receipt FROM receipts WHERE op=?", (op,)).fetchone()
    if row is None:
        return _unknown(state)
    return _status("committed", head=state["head"], freshness="current",
                   receipt=json.loads(row["receipt"]))


def _stage(conn, req):
    candidate = req.get("candidate")
    action = req["action"]
    if not _identifier(candidate):
        return _status("conflict")
    row = conn.execute("SELECT * FROM candidates WHERE id=?", (candidate,)).fetchone()
    if action in {"open", "seal"}:
        correlation = req.get("correlation")
        if not _identifier(correlation):
            return _status("conflict")
    if action == "open":
        if row is None:
            found = conn.execute("SELECT 1 FROM candidates WHERE receive_correlation=?",
                                 (correlation,)).fetchone()
            if found:
                return _status("conflict")
            conn.execute("INSERT INTO candidates VALUES (?,?,NULL,X'',X'',0)",
                         (candidate, correlation))
        elif row["receive_correlation"] != correlation:
            return _status("conflict")
        return _status("received", candidate=candidate)
    if row is None:
        return _status("incomplete")
    if action == "seal":
        if row["sealed"]:
            if row["seal_correlation"] != correlation:
                return _status("conflict")
            return _status("sealed", candidate=candidate)
        if len(row["body"]) != BODY_BYTES or len(row["part"]) != PART_BYTES:
            return _status("incomplete")
        used = conn.execute("SELECT 1 FROM candidates WHERE seal_correlation=?",
                            (correlation,)).fetchone()
        if used:
            return _status("conflict")
        conn.execute("UPDATE candidates SET sealed=1,seal_correlation=? WHERE id=?",
                     (correlation, candidate))
        return _status("sealed", candidate=candidate)

    field, offset, data = req.get("field"), req.get("offset"), req.get("data")
    if field not in ("body", "part") or type(offset) is not int or offset < 0:
        return _status("conflict")
    if not isinstance(data, bytes) or not data:
        return _status("conflict")
    current = row[field]
    end = offset + len(data)
    if end <= len(current) and current[offset:end] == data:
        return _status("appended", candidate=candidate)
    if row["sealed"]:
        return _status("immutable")
    if offset != len(current):
        return _status("conflict")
    field_limit = BODY_BYTES if field == "body" else PART_BYTES
    if end > field_limit or len(row["body"]) + len(row["part"]) + len(data) > MAX_BYTES:
        return _status("limit")
    # The allowlist above fixes the only interpolated SQL identifier.
    conn.execute(f"UPDATE candidates SET {field}=? WHERE id=?", (current + data, candidate))
    return _status("appended", candidate=candidate)


def _publish_observation(conn):
    row = conn.execute("""
        SELECT head, (SELECT COUNT(*) FROM receipts) AS receipt_count,
               (SELECT COUNT(*) FROM versions) AS version_count,
               (SELECT COUNT(*) FROM charges) AS charge_count FROM state
    """).fetchone()
    return {
        **dict(row), "in_transaction": conn.in_transaction,
        "journal_mode": conn.execute("PRAGMA journal_mode").fetchone()[0],
        "synchronous": conn.execute("PRAGMA synchronous").fetchone()[0],
    }


def _publication(conn, state, req, probe):
    op, candidate, expected = req.get("op"), req.get("candidate"), req.get("expected")
    purpose = req.get("purpose", "save")
    adoption = req.get("adoption")
    if not all(_identifier(v) for v in (op, candidate, expected, purpose)):
        return _status("conflict")
    if state["restored"]:
        return _status("held")
    if not _window_open(state):
        return _status("closed")
    original = conn.execute("SELECT * FROM receipts WHERE op=?", (op,)).fetchone()
    if original is not None:
        if (original["candidate"], original["expected"], original["purpose"]) != (
                candidate, expected, purpose) or adoption is not True:
            return _status("conflict" if state["query_grant"] else "denied")
        if not state["query_grant"]:
            return _status("submitted")
        return _query(conn, state, op)
    if not state["write_grant"]:
        return _status("denied")
    source = conn.execute("SELECT * FROM candidates WHERE id=?", (candidate,)).fetchone()
    if source is None or not source["sealed"]:
        return _status("incomplete")
    if adoption is not True:
        return _status("adoption_required")
    if expected != state["head"]:
        return _status("conflict")

    probe("E4", _publish_observation(conn))
    version = f"h{int(expected[1:]) + 1}"
    receipt = {"domain": state["domain"], "actor": "A", "object": "private-object",
               "action": "publish", "purpose": purpose, "op": op, "candidate": candidate,
               "expected": expected, "adoption": True, "version": version}
    conn.execute("INSERT INTO versions VALUES (?,?,?,?,1)",
                 (version, candidate, source["body"], source["part"]))
    conn.execute("UPDATE state SET head=? WHERE singleton=1", (version,))
    conn.execute("INSERT INTO refs VALUES (?,'part')", (version,))
    conn.execute("INSERT INTO charges VALUES (?,?)", (version, MAX_BYTES))
    conn.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?)",
                 (op, candidate, expected, purpose, "A", version,
                  json.dumps(receipt, sort_keys=True, separators=(",", ":"))))
    probe("E5", _publish_observation(conn))
    if not _window_open(state):
        conn.rollback()
        return _status("closed")
    conn.commit()
    probe("E6", _publish_observation(conn))
    if not state["query_grant"]:
        return _status("submitted")
    return _status("committed", head=version, freshness="current", receipt=receipt)


def _dispatch(conn, state, req, actor, probe):
    action = req["action"]
    if actor == "control":
        if action == "hold_restore":
            conn.execute("UPDATE state SET restored=1")
        elif action == "grants":
            write, query = req.get("write"), req.get("query")
            if type(write) is not bool or type(query) is not bool:
                return _status("conflict")
            conn.execute("UPDATE state SET write_grant=?,query_grant=?", (write, query))
        elif action == "expire" and not state["restored"]:
            conn.execute("UPDATE state SET window_open=0")
            conn.execute("DELETE FROM receipts")
        else:
            return _status("denied")
        return _status("ok")
    if actor != "A":
        return _status("denied")
    if action == "query":
        return _query(conn, state, req.get("op"))
    if action == "publish":
        if not state["write_grant"] and not state["query_grant"]:
            return _status("denied")
        return _publication(conn, state, req, probe)
    if action not in ("open", "append", "seal") or not state["write_grant"]:
        return _status("denied")
    if state["restored"]:
        return _status("held")
    if not _window_open(state):
        return _status("closed")
    return _stage(conn, req)


def perform(db: Path, req: dict, probe):
    """Handle one transport attempt through the fixture's only service entry point."""
    token = req.get("token")
    if not _identifier(token) or not _identifier(req.get("attempt")):
        return _status("denied")
    if not _identifier(req.get("action")) or not _identifier(req.get("domain")):
        return _status("denied")
    conn = connect(db)
    try:
        conn.execute("BEGIN" if req["action"] == "query" else "BEGIN IMMEDIATE")
        state = conn.execute("SELECT * FROM state").fetchone()
        actor = conn.execute("SELECT actor FROM credentials WHERE token_digest=?",
                             (_token_digest(token),)).fetchone()
        if actor is None or state["domain"] != req["domain"]:
            return _status("denied")
        result = _dispatch(conn, state, req, actor["actor"], probe)
        if conn.in_transaction:
            conn.commit()
        if (req["action"] in ("open", "seal", "publish")
                and result["status"] in ("received", "sealed", "committed", "submitted")):
            probe("E7", {"in_transaction": conn.in_transaction, "action": req["action"]})
        return result
    finally:
        # Closing rolls back any unsettled transaction, including a failing probe.
        conn.close()
