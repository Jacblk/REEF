"""Live disk admission and small, transactionally maintained chat counters."""

from functools import wraps
import sqlite3

from reef._foundation import canonical
from .control_storage import RESERVE, WRITE_MARGIN


HOST_FLOOR = 256 * 1024**2
# Prepare settlement and release even when regular writes must stop.
_CLOSEOUT = 8192
UNSETTLED = "state NOT IN ('ended','refused','not_requested')"
_CONTROLS = {
    "conversations": ("conversations", "peer_chats"),
    "groups": ("groups",),
    "memberships": ("group_members",),
    "group_invitations": ("group_invitations",),
    "wakes": ("wakes",),
    "contacts": ("published_contacts", "closed_contacts"),
    "offers": ("offers",),
    "offer_details": ("offer_details",),
    "offer_receipts": ("offer_receipts",),
}


class _InsufficientSpace(Exception):
    """The chat writer can still roll this request back before commit."""


def admitted(method):
    @wraps(method)
    def guarded(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except _InsufficientSpace as error:
            # SQLite commit failures remain uncertain and never enter this path.
            return {"status": "rejected", "reason": str(error), "result": None}
    return guarded


def recheck(db, path, disk_free, external):
    """The journal already occupies disk. Cover outstanding file growth too."""
    page = db.execute("PRAGMA page_size").fetchone()[0]
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    growth = max(0, page * pages - path.stat().st_size)
    reason = capacity(db, disk_free, external, growth, 0)["reason"]
    if reason:
        raise _InsufficientSpace(reason)


def configure(db, human_id, history_bytes):
    custody = {"human_id": human_id, "history_bytes": history_bytes}
    value = canonical({"version": 2, **custody})
    legacy = canonical({"version": 1, **custody, "physical_bytes": 16 * 1024**3,
                        "headroom_bytes": 128 * 1024**2, "control_bytes": 128 * 1024**2,
                        "max_receipts": 262144})
    old = db.execute("SELECT value FROM settings WHERE singleton=1").fetchone()
    if old is None:
        db.execute("INSERT INTO settings VALUES (1,?)", (value,))
    elif old[0] == legacy:
        db.execute("UPDATE settings SET value=? WHERE singleton=1", (value,))
    elif old[0] != value:
        raise ValueError("Conversation custody settings differ from their original store")


def install(db):
    """Backfill once under the migration writer, then update with every receipt."""
    db.execute("CREATE TABLE IF NOT EXISTS control_totals (kind TEXT PRIMARY KEY, entries INTEGER NOT NULL)")
    installed = {row[0] for row in db.execute("SELECT kind FROM control_totals")}
    for kind, tables in _CONTROLS.items():
        if kind not in installed:
            # Static table names only. No read of private contents or attribution
            # of individual relationships to the human resource view.
            count = sum(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in tables)
            db.execute("INSERT INTO control_totals VALUES (?,?)", (kind, count))
            for table in tables:
                for event, change in (("insert", "+1"), ("delete", "-1")):
                    db.execute(f"""CREATE TRIGGER count_{table}_{event} AFTER {event} ON {table}
                        BEGIN UPDATE control_totals SET entries=entries{change} WHERE kind='{kind}'; END""")
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='receipt_totals'").fetchone():
        db.execute("""CREATE TABLE receipt_totals (
            kind TEXT PRIMARY KEY, entries INTEGER NOT NULL, response_bytes INTEGER NOT NULL)""")
        db.execute("INSERT INTO receipt_totals SELECT kind,count(*),sum(length(response)) "
                   "FROM receipts GROUP BY kind")
    # Canonical response JSON is ASCII. Count serialized bytes, not attributed
    # disk pages. Mixed tables and indexes share one physical file.
    increase = """INSERT INTO receipt_totals VALUES (new.kind,1,length(new.response))
        ON CONFLICT(kind) DO UPDATE SET entries=entries+1,response_bytes=response_bytes+length(new.response);"""
    decrease = """UPDATE receipt_totals SET entries=entries-1,response_bytes=response_bytes-length(old.response)
        WHERE kind=old.kind;"""
    for event, sql in (("insert", increase), ("delete", decrease), ("update", decrease + increase)):
        db.execute(f"CREATE TRIGGER IF NOT EXISTS count_receipt_{event} AFTER {event} ON receipts BEGIN {sql} END")
    db.execute("CREATE INDEX IF NOT EXISTS message_expiry ON messages(expires_ns)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS drop_unretained_message AFTER DELETE ON retention
        WHEN NOT EXISTS (SELECT 1 FROM retention WHERE message_id=old.message_id)
        BEGIN DELETE FROM messages WHERE message_id=old.message_id; END""")
    db.execute("CREATE INDEX IF NOT EXISTS wake_send ON wakes(send_operation_id,target_id)")
    db.execute(f"CREATE INDEX IF NOT EXISTS unsettled_wake ON wakes(state) WHERE {UNSETTLED}")
    db.execute("CREATE INDEX IF NOT EXISTS pending_invite ON group_invitations(expires_ns) WHERE state='pending'")


def capacity(db, disk_free, external, extra=0, changes=1):
    """Measure under the chat writer. Disk free already excludes occupied pages.

    Reserve new pages, possible rollback journal pages, B-tree splits and
    record alignment for this mutation. Existing unsettled writes are separate
    from the shared emergency margin for stop, revocation and recovery.
    """
    page = db.execute("PRAGMA page_size").fetchone()[0]
    try:
        free = disk_free()
        floor, other, frozen = external() if external else (HOST_FLOOR, 0, False)
    except (OSError, sqlite3.Error):
        free, floor, other, frozen = None, HOST_FLOOR, None, False
    if type(free) is not int or free < 0:
        free = None
    pending = db.execute(f"""SELECT
        (SELECT count(*) FROM wakes WHERE {UNSETTLED}) +
        (SELECT count(*) FROM group_invitations WHERE state='pending') +
        (SELECT count(*) FROM offers WHERE state IN ('pending','proposed'))""").fetchone()[0]
    committed = pending * max(_CLOSEOUT, 2 * page)
    data_pages = (extra + page - 1) // page
    # Per changed association allow splits in both indexes and the data tree.
    peak = WRITE_MARGIN + (data_pages + 6 * changes) * (2 * page + 512)
    headroom = None if other is None else floor + other + committed + RESERVE
    reason = ("conversation_storage_unmeasured" if free is None or headroom is None else
              "host_exhaustion_admission_frozen" if frozen else
              "history_physical_capacity_unavailable" if free < headroom + peak else None)
    return {"free_bytes": free, "host_reserve_bytes": floor, "other_control_bytes": other,
            "pending_bytes": committed, "closeout_reserve_bytes": RESERVE, "headroom_bytes": headroom,
            "write_peak_bytes": peak, "alert": bool(reason) or free < headroom + peak + RESERVE,
            "admission_closed": bool(reason), "reason": reason}


def snapshot(db, disk_free, external):
    page = db.execute("PRAGMA page_size").fetchone()[0]
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    unused = db.execute("PRAGMA freelist_count").fetchone()[0]
    totals = {row["kind"]: {"count": row["entries"], "response_bytes": row["response_bytes"]}
              for row in db.execute("SELECT * FROM receipt_totals WHERE entries>0 ORDER BY kind")}
    records = dict(db.execute("SELECT kind,entries FROM control_totals ORDER BY kind"))
    return {**capacity(db, disk_free, external), "database_bytes": pages * page, "control_rows": records,
            "occupied_bytes": (pages - unused) * page, "receipts": totals,
            "receipt_count": sum(item["count"] for item in totals.values())}
