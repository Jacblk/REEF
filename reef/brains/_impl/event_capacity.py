"""Estimate physical headroom for output before a brain submit is dispatched."""

import shutil
import sqlite3

from reef.brains._impl import transcripts


def can_admit(db, root, key, *, continuing=False):
    """Check inside the manager's write transaction, counting this submit once."""
    try:
        free = shutil.disk_usage(root).free
        if type(free) is not int or free < 0:
            return False
        page_size = db.execute("PRAGMA page_size").fetchone()[0]
        pages = db.execute("PRAGMA page_count").fetchone()[0]
        reusable = db.execute("PRAGMA freelist_count").fetchone()[0]
        maximum = db.execute("PRAGMA max_page_count").fetchone()[0]
        # A binding points at its own active operation. Exclude this key on
        # the second check, when the queued submit is already in the database.
        others = db.execute("""
            SELECT count(*) FROM bindings b JOIN operations o ON o.operation_key=b.active_key
            LEFT JOIN transcript_retention t ON t.operation_key=o.operation_key
            WHERE o.action='submit' AND o.operation_key!=?
              AND o.state NOT IN ('completed','failed','cancelled')
              AND COALESCE(t.expired,0)=0
        """, (key,)).fetchone()[0]
        if not 0 <= reusable <= pages <= maximum or page_size <= 0:
            return False
    except (OSError, AttributeError, NotImplementedError, TypeError, sqlite3.Error):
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
    growth = max(0, needed - reusable * page_size)
    return (free >= growth + reserve
            and (maximum - pages + reusable) * page_size >= needed + reserve)
