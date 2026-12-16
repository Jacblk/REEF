"""Verified terminal receipts in the same FULL-synchronous transaction as their source."""

import sqlite3

from reef._foundation import digest


ACTIVE_LIMIT = 16 * 1024**2
ADMISSION_BYTES = 12 * 1024**2
_EMPTY = digest(["reef-receipts", 1])


class ArchiveError(sqlite3.DatabaseError):
    """The store cannot prove the history against which it admits new IDs."""


def install(db, *, service=False):
    """Install once. Never recreate a missing archive over an existing manifest."""
    if db.execute("PRAGMA user_version").fetchone()[0] == 0:
        if service:
            # Profiles predating human logins may be upgraded offline first.
            db.execute("""CREATE TABLE IF NOT EXISTS receipt_owners (
                operation_id TEXT PRIMARY KEY, owner_human_id TEXT NOT NULL)""")
        owner = ",NULL AS owner_human_id,rowid AS receipt_order" if service else ""
        db.execute(f"CREATE TABLE receipt_archive AS SELECT *{owner} FROM receipts WHERE 0")
        db.execute("CREATE UNIQUE INDEX archive_ids ON receipt_archive(operation_id)")
        if not service:
            db.execute("CREATE INDEX archive_activities ON receipt_archive(activity_id) WHERE activity_id IS NOT NULL")
        db.execute("""CREATE TABLE archive_manifest (
            id INTEGER PRIMARY KEY CHECK(id=1), entries INTEGER NOT NULL, sha256 TEXT NOT NULL,
            dirty INTEGER NOT NULL, closed INTEGER NOT NULL)""")
        db.execute("INSERT INTO archive_manifest VALUES (1,0,?,0,0)", (_EMPTY,))
        # Out-of-band edits invalidate the manifest even on an already open service.
        for action in ("INSERT", "UPDATE", "DELETE"):
            db.execute(f"""CREATE TRIGGER archive_{action} AFTER {action} ON receipt_archive
                BEGIN UPDATE archive_manifest SET dirty=1; END""")
        db.execute("PRAGMA user_version=1")
    if db.execute("PRAGMA user_version").fetchone()[0] != 1:
        raise ArchiveError("Unknown receipt archive version")
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='archived_id'").fetchone():
        # Upgrading a rebuilt source table also invalidates its dependent view.
        db.execute("DROP VIEW IF EXISTS receipt_history")
        db.execute("""CREATE TRIGGER archived_id BEFORE INSERT ON receipts
            WHEN EXISTS (SELECT 1 FROM receipt_archive WHERE operation_id=NEW.operation_id)
            BEGIN SELECT RAISE(ABORT, 'Archived operation'); END""")
    if service:
        # Archiving the newest receipts lets SQLite reuse their rowids. A
        # subsequent resume must still sort after them even if the clock moved back.
        db.execute("CREATE INDEX IF NOT EXISTS archive_order ON receipt_archive(receipt_order)")
        db.execute("""CREATE TRIGGER IF NOT EXISTS preserve_receipt_order AFTER INSERT ON receipts
            WHEN NEW.rowid <= (SELECT max(receipt_order) FROM receipt_archive)
            BEGIN
                UPDATE receipts SET rowid=(SELECT max(receipt_order)+1 FROM receipt_archive)
                WHERE rowid=NEW.rowid;
            END""")
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='receipt_history'").fetchone():
        if service:
            db.execute("""CREATE VIEW receipt_history AS
                SELECT r.*,o.owner_human_id,r.rowid AS receipt_order,0 AS archived
                FROM receipts r LEFT JOIN receipt_owners o USING(operation_id)
                UNION ALL SELECT *,1 FROM receipt_archive
                WHERE (SELECT dirty FROM archive_manifest)=0""")
        else:
            db.execute("""CREATE VIEW receipt_history AS SELECT * FROM receipts
                UNION ALL SELECT * FROM receipt_archive
                WHERE (SELECT dirty FROM archive_manifest)=0""")
    check_integrity(db)


def check_integrity(db):
    if verify(db):
        return True
    db.execute("UPDATE archive_manifest SET dirty=1,closed=1")
    return False


def manifest(db):
    row = db.execute("SELECT * FROM archive_manifest WHERE id=1").fetchone()
    if row is None:
        raise ArchiveError("Missing receipt archive manifest")
    return row


def _chain(rows, count=0, seal=_EMPTY):
    for row in rows:
        count += 1
        seal = digest([seal, list(row)])
    return count, seal


def _scan(db):
    return _chain(db.execute("SELECT * FROM receipt_archive ORDER BY rowid"))


def verify(db):
    saved = manifest(db)
    return not saved["dirty"] and _scan(db) == (saved["entries"], saved["sha256"])


def move(db, rows, *, service=False):
    """Copy exact records, check the stored bytes, then retire only these active IDs."""
    if not rows:
        return
    saved = manifest(db)
    if saved["dirty"] or not db.in_transaction:
        raise ArchiveError("Unverified receipt archive")
    values = [tuple(row) for row in rows]
    ids = [(row[0],) for row in values]
    previous = db.execute("SELECT coalesce(max(rowid),0) FROM receipt_archive").fetchone()[0]
    placeholders = ",".join("?" for _ in values[0])
    db.executemany(f"INSERT INTO receipt_archive VALUES ({placeholders})", values)
    stored = db.execute("SELECT * FROM receipt_archive WHERE rowid>? ORDER BY rowid", (previous,))
    if [tuple(row) for row in stored] != values:
        raise ArchiveError("Incomplete receipt archive")
    seal = _chain(values, saved["entries"], saved["sha256"])
    if service:
        db.executemany("DELETE FROM receipt_owners WHERE operation_id=?", ids)
    deleted = db.executemany("DELETE FROM receipts WHERE operation_id=?", ids)
    if deleted.rowcount != len(values):
        raise ArchiveError("Concurrent receipt change")
    db.execute("UPDATE archive_manifest SET entries=?,sha256=?,dirty=0", seal)


def purge(db, commands):
    """Called only by the existing confirmed, prefix-fenced deletion transaction."""
    if not verify(db):
        raise ArchiveError("Unverified receipt archive")
    db.executemany("DELETE FROM receipt_archive WHERE operation_id=?", ((op,) for op in commands))
    db.execute("UPDATE archive_manifest SET entries=?,sha256=?,dirty=0", _scan(db))


def _active_bytes(db, occupied):
    # Only the live control b-trees and their indexes consume the active budget.
    # Query by name so SQLite need not walk the historical b-trees on admission.
    try:
        return db.execute("""SELECT coalesce(sum(pgsize),0) FROM dbstat WHERE name IN
            (SELECT name FROM sqlite_schema WHERE tbl_name IN
             ('archive_manifest','settings','observations','grants','receipts','dispatches',
              'events','rotation','birth_commits','birth_intents','retained_obligations',
              'joint_plans','receipt_owners','startup_notices','sqlite_sequence')
             UNION ALL SELECT 'sqlite_schema')""").fetchone()[0]
    except sqlite3.OperationalError as error:
        if "no such table: dbstat" not in str(error):
            raise
        # SQLite builds without DBSTAT must never undercharge the working set.
        return occupied


def storage(db, space, *, detailed=False, legacy_closed=False):
    """The file may grow with history. Measure live pages independently of disk free space."""
    page_size = db.execute("PRAGMA page_size").fetchone()[0]
    size = db.execute("PRAGMA page_count").fetchone()[0] * page_size
    reusable = db.execute("PRAGMA freelist_count").fetchone()[0] * page_size
    occupied = size - reusable
    saved = manifest(db)
    warning = ADMISSION_BYTES * 4 // 5
    # Below warning, even charging the entire file cannot affect either gate.
    active = _active_bytes(db, occupied) if detailed or occupied >= warning else occupied
    exhausted = active >= ADMISSION_BYTES
    blocked = bool(saved["closed"] or legacy_closed or saved["dirty"] or exhausted)
    reason = ("archive_invalid" if saved["dirty"] else "ledger_recovery_required" if blocked else
              "disk_space_unknown" if space["free_bytes"] is None else
              "disk_headroom_insufficient" if space["admission_closed"] else None)
    return {**space, "occupied_bytes": occupied, "file_bytes": size, "reusable_bytes": reusable,
            "active_bytes": active, "active_limit_bytes": ACTIVE_LIMIT,
            "active_admission_bytes": ADMISSION_BYTES, "warning_bytes": warning,
            "archived_receipts": saved["entries"], "archive_valid": not saved["dirty"],
            "recovery_required": blocked, "reason": reason, "admission_closed": reason is not None,
            "alert": blocked or active >= warning or space["alert"]}


def maintenance_fits(storage):
    """Leave control headroom after budgeting a source journal and a destination copy."""
    free = storage["free_bytes"]
    return free is not None and free > (storage["reserve_bytes"] + storage["write_margin_bytes"]
                                        + 2 * storage["active_bytes"])


def latch(db, storage):
    if storage["recovery_required"]:
        db.execute("UPDATE archive_manifest SET closed=1 WHERE closed=0")
