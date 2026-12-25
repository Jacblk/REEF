"""Indexed recovery history, kept apart from the bundles it describes.

A first writer imports legacy receipts in bounded transactions in a private
scratch directory. Only a complete index is installed. Old files stay intact.
Readers never create a store and never infer success from a bundle on disk.
"""

from contextlib import closing, contextmanager
import hashlib
import re
import sqlite3
import tempfile
from pathlib import Path

from reef._foundation import allocated_storage, canonical, check_sqlite_sidecars, digest, safe_directory, sqlite_busy_timeout
from .accounts import identifier
from .control_storage import headroom
from .recovery_io import _json, _private, _read, _sync, _write


ARCHIVE_BATCH = 128

_SCHEMA = """
CREATE TABLE requests(
    operation_id TEXT PRIMARY KEY,
    request_hash TEXT NOT NULL,
    attempted_at_ns INTEGER
);
CREATE TABLE archive(
    operation_id TEXT PRIMARY KEY REFERENCES requests(operation_id),
    captured_at_ns INTEGER NOT NULL,
    bundle_digest TEXT NOT NULL
) WITHOUT ROWID;
CREATE INDEX archived_time ON archive(captured_at_ns);
CREATE TABLE exports(
    operation_id TEXT PRIMARY KEY REFERENCES requests(operation_id),
    state TEXT NOT NULL CHECK (state IN ('unknown','complete')),
    captured_at_ns INTEGER,
    bundle_digest TEXT,
    reason TEXT
);
CREATE INDEX complete ON exports(captured_at_ns) WHERE state='complete';
CREATE INDEX pending ON exports(operation_id) WHERE state='unknown';
CREATE TABLE revisions(
    token TEXT NOT NULL,
    operation_id TEXT NOT NULL REFERENCES requests(operation_id),
    PRIMARY KEY(token, operation_id)
) WITHOUT ROWID;
"""
_LEGACY_BYTES = 512 * 1024
_INSTALLED = b"reef-export-history-v1\n"
_FIELDS = {"operation_id", "request_hash", "state", "captured_at_ns", "bundle_digest", "reason"}


def _hash(value):
    return type(value) is str and re.fullmatch("[0-9a-f]{64}", value) is not None


def _legacy(path):
    row = _json(_read(path, _LEGACY_BYTES))
    if (type(row) is not dict or set(row) - {"memory_references"} != _FIELDS
            or identifier(row["operation_id"]) != path.stem or not _hash(row["request_hash"])
            or type(row.get("memory_references", [])) is not list
            or not all(_hash(t) for t in row.get("memory_references", ()))):
        raise ValueError("Invalid recovery receipt")
    if row["state"] == "complete":
        if (type(row["captured_at_ns"]) is not int or row["captured_at_ns"] <= 0
                or not _hash(row["bundle_digest"]) or row["reason"] is not None):
            raise ValueError("Invalid completed recovery receipt")
    elif (row["state"] != "unknown" or row["reason"] != "capture_unconfirmed"
          or row["captured_at_ns"] is not None or row["bundle_digest"] is not None):
        raise ValueError("Invalid pending recovery receipt")
    return row


def _rows(folder):
    for path in sorted(folder.glob("*.json")):
        if re.fullmatch(r"[0-9a-f]{32}\.json", path.name):
            yield _legacy(path)


@contextmanager
def _connect(folder, *, write=False):
    if folder is None:
        raise ValueError("Missing recovery history")
    _private(safe_directory(folder), directory=True)
    path = folder / "exports.sqlite3"
    _private(path)
    check_sqlite_sidecars(path)
    mode = "rw" if write else "ro"
    with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True, timeout=sqlite_busy_timeout(1))) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        if write:
            db.execute("PRAGMA synchronous=FULL")
        with db:
            yield db


def _references(db, operation, tokens):
    db.executemany("INSERT OR IGNORE INTO revisions VALUES (?,?)", ((t, operation) for t in tokens))


def _prepare(folder):
    folder.mkdir(mode=0o700, exist_ok=True)
    _private(safe_directory(folder), directory=True)
    history = _history(folder)
    if history is not None:
        return history
    history = folder / "history"
    with tempfile.TemporaryDirectory(dir=folder, prefix=".import-") as temporary:
        candidate = Path(temporary) / "history"
        candidate.mkdir(mode=0o700)
        _write(candidate / "exports.sqlite3", b"")
        with _connect(candidate, write=True) as db:
            db.executescript(_SCHEMA)
            for n, row in enumerate(_rows(folder), 1):
                db.execute("INSERT INTO requests VALUES (:operation_id,:request_hash,NULL)", row)
                if row["state"] == "complete":
                    db.execute("INSERT INTO archive VALUES (:operation_id,:captured_at_ns,:bundle_digest)", row)
                else:
                    db.execute("INSERT INTO exports VALUES (:operation_id,:state,NULL,NULL,:reason)", row)
                _references(db, row["operation_id"], row.get("memory_references", ()))
                if n % ARCHIVE_BATCH == 0:
                    db.commit()
        _sync(candidate)
        candidate.rename(history)
        _sync(folder)
        _write(folder.parent / "recovery-history.installed", _INSTALLED)
        _sync(folder.parent)
    return history


def _history(folder):
    installed = folder.parent / "recovery-history.installed"
    if not folder.exists() and not folder.is_symlink():
        if installed.exists() or installed.is_symlink():
            raise ValueError("Lost recovery history")
        return None
    _private(safe_directory(folder), directory=True)
    history = folder / "history"
    present = history.exists() or history.is_symlink()
    if not present and not installed.exists() and not installed.is_symlink():
        return None
    if not present or _read(installed, 64) != _INSTALLED:
        raise ValueError("Incomplete recovery history")
    return history


def lookup(folder, operation):
    identifier(operation)
    history = _history(folder)
    if history is None:
        path = folder / (operation + ".json")
        return _legacy(path) if path.exists() or path.is_symlink() else None
    with _connect(history) as db:
        row = db.execute("""
            SELECT operation_id, request_hash, attempted_at_ns,
                   CASE WHEN a.operation_id IS NOT NULL THEN 'complete' ELSE e.state END AS state,
                   COALESCE(e.captured_at_ns, a.captured_at_ns) AS captured_at_ns,
                   COALESCE(e.bundle_digest, a.bundle_digest) AS bundle_digest, e.reason
            FROM requests LEFT JOIN exports e USING(operation_id) LEFT JOIN archive a USING(operation_id)
            WHERE operation_id=?""", (operation,)).fetchone()
        if row is None:
            return None
        if row["state"] is None:
            raise ValueError("Missing original outcome")
        return dict(row)


def start(folder, operation, request_hash, attempted_at):
    with _connect(_prepare(folder), write=True) as db:
        db.execute("INSERT INTO requests VALUES (?,?,?)", (operation, request_hash, attempted_at))
        db.execute("INSERT INTO exports VALUES (?,'unknown',NULL,NULL,'capture_unconfirmed')", (operation,))


@contextmanager
def trace(folder, operation):
    """Commit the revision index while the selected memory barrier is held."""
    with _connect(_history(folder), write=True) as db:
        yield lambda token: _references(db, operation, (token,))


def interrupted(folder, operation, reason):
    with _connect(_history(folder), write=True) as db:
        db.execute("UPDATE exports SET reason=? WHERE operation_id=? AND state='unknown'", (reason, operation))


def complete(folder, operation, captured_at, bundle_digest):
    with _connect(_history(folder), write=True) as db:
        changed = db.execute("UPDATE exports SET state='complete',captured_at_ns=?,bundle_digest=?,reason=NULL "
                             "WHERE operation_id=? AND state='unknown'", (captured_at, bundle_digest, operation))
        if changed.rowcount != 1:
            raise ValueError("Missing pending recovery receipt")
        # Move only the complete batch, atomically with its last completion.
        # Requests and revision keys never change location or identity.
        if db.execute("SELECT COUNT(*) FROM exports WHERE state='complete'").fetchone()[0] >= ARCHIVE_BATCH:
            db.execute("INSERT INTO archive SELECT operation_id,captured_at_ns,bundle_digest "
                       "FROM exports WHERE state='complete'")
            db.execute("DELETE FROM exports WHERE state='complete'")


def _copies(folder, token):
    history = _history(folder)
    if history is None:
        for row in _rows(folder):
            if token in row.get("memory_references", ()):
                yield row["operation_id"], row["state"], row["bundle_digest"]
        return
    with _connect(history) as db:
        for row in db.execute("""
            SELECT operation_id, CASE WHEN a.operation_id IS NOT NULL THEN 'complete' ELSE e.state END,
                   COALESCE(e.bundle_digest, a.bundle_digest)
            FROM revisions LEFT JOIN exports e USING(operation_id) LEFT JOIN archive a USING(operation_id)
            WHERE token=? ORDER BY revisions.operation_id""", (token,)):
            if row[1] is None:
                raise ValueError("Missing export revision evidence")
            yield tuple(row)


def memory_exports(core, member, reference):
    """Preserve the original ordered review digest without gathering all copies."""
    hashed = hashlib.sha256(b"[")
    count = pending = 0
    for entry in _copies(core.root / "recovery", digest([member, reference])):
        if count:
            hashed.update(b",")
        hashed.update(canonical(entry).encode("ascii"))
        count += 1
        pending += entry[1] != "complete"
    hashed.update(b"]")
    return {"local_exports": count, "exports_pending": pending, "export_revision": hashed.hexdigest()}


def status(folder):
    history = _history(folder)
    latest = attempt = reason = None
    pending = archived = 0
    if history is None:
        for row in _rows(folder):
            if row["state"] == "complete":
                latest = max(latest or 0, row["captured_at_ns"])
            else:
                pending += 1
    else:
        with _connect(history) as db:
            db.execute("BEGIN")
            latest = db.execute("""
                SELECT MAX(stamp) FROM (
                    SELECT MAX(captured_at_ns) AS stamp FROM exports WHERE state='complete'
                    UNION ALL SELECT MAX(captured_at_ns) FROM archive)""").fetchone()[0]
            archived = db.execute("SELECT COUNT(*) FROM archive").fetchone()[0]
            pending = db.execute("SELECT COUNT(*) FROM exports WHERE state='unknown'").fetchone()[0]
            row = db.execute("SELECT attempted_at_ns,reason FROM requests LEFT JOIN exports USING(operation_id) "
                             "ORDER BY requests.rowid DESC LIMIT 1").fetchone()
            if row:
                attempt, reason = row
    used = allocated_storage(folder) if folder.exists() else 0
    space = headroom(folder.parent)
    return {"last_local_capture_ns": latest, "unconfirmed_exports": pending, "archived_exports": archived,
            "last_attempt_ns": attempt, "last_attempt_reason": reason,
            "receipt_storage_bytes": used, "receipt_storage_alert": used is None or space["alert"]}
