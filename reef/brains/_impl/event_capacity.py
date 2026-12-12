"""Estimate physical headroom for output before a brain submit is dispatched."""

import shutil
import sqlite3

from reef.brains._impl import transcripts


def outstanding(db, exclude=""):
    """Count live output obligations once across concurrent manager sessions."""
    return db.execute("""
        SELECT count(*) FROM bindings b JOIN operations o ON o.operation_key=b.active_key
        LEFT JOIN transcript_retention t ON t.operation_key=o.operation_key
        WHERE o.action='submit' AND o.operation_key!=?
          AND o.state NOT IN ('completed','failed','cancelled')
          AND COALESCE(t.expired,0)=0
          AND NOT (
            ((o.state='held' AND o.phase='settled') OR (o.state='auth_required' AND o.phase='queued'))
            AND NOT EXISTS (SELECT 1 FROM operations c WHERE c.target_key=o.operation_key
                            AND (c.phase!='settled' OR c.state='unknown'))
            AND NOT EXISTS (SELECT 1 FROM permissions p WHERE p.operation_key=o.operation_key AND p.resolved=0)
          )
    """, (exclude,)).fetchone()[0]


def headroom(db, root):
    """Return free bytes, SQLite capacity, reusable bytes and page size."""
    free = shutil.disk_usage(root).free
    page = db.execute("PRAGMA page_size").fetchone()[0]
    maximum = db.execute("PRAGMA max_page_count").fetchone()[0]
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    reusable = db.execute("PRAGMA freelist_count").fetchone()[0]
    if type(free) is not int or free < 0 or not 0 <= reusable <= pages <= maximum or page <= 0:
        raise ValueError("Journal storage observation unavailable")
    return free, (maximum - pages + reusable) * page, reusable * page, page


def can_admit(db, root, key, *, continuing=False):
    """Check inside the manager's write transaction, counting this submit once."""
    try:
        free, space, reusable, _ = headroom(db, root)
        others = outstanding(db, key)
    except (OSError, AttributeError, NotImplementedError, TypeError, ValueError, sqlite3.Error):
        return False
    # Respect the effective SQLite ceiling without imposing a retention
    # policy on an unmarked store. Reused pages still require journal space.
    needed = (others + 1) * transcripts.MANAGER_TURN_BYTES
    reserve = transcripts.MANAGER_RESERVE_BYTES
    if continuing:
        # An authorized reply or recovery can use one turn of the control
        # margin. Still cover every live output, including this one, and
        # leave the rest for interruption and durable settlement.
        reserve = max(0, reserve - transcripts.MANAGER_TURN_BYTES)
    growth = max(0, needed - reusable)
    return free >= growth + reserve and space >= needed + reserve
