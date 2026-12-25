"""Physical storage for current journal writes, independent of model budgets."""

import sqlite3

from reef.brains._impl import event_capacity, transcripts
from reef.brains._impl.request_clock import read_observer

# A chat writer may overlap a journal commit. Bound the SQLite lock wait
# while holding the chat transaction. Persistent contention fails closed.
_PROBE_TIMEOUT_SECONDS = 0.05


def _rollback_bytes(db, page):
    # A running SQLite rewrite may need to journal the existing row. Paused
    # turns retain their actual bytes on disk and release this scratch space.
    size, count = db.execute("""
        SELECT COALESCE(SUM(length(CAST(document AS BLOB))),0),count(*)
        FROM turns WHERE state='running'
    """).fetchone()
    return size + count * page


def _outputs(manager):
    # A new or pre-retention profile has no live Core submissions
    # until the manager installs its schema on first use.
    tracked = manager.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                              "AND name='transcript_retention'").fetchone()
    return event_capacity.outstanding(manager) * transcripts.MANAGER_TURN_BYTES if tracked else 0


def committed(root, manager_root, volume):
    """Read each same-device journal in one short snapshot."""
    device = volume.stat().st_dev
    needed = 0
    if root.stat().st_dev == device:
        with transcripts.database(root, "harness.sqlite", timeout=_PROBE_TIMEOUT_SECONDS) as db:
            db.execute("BEGIN")
            needed += _rollback_bytes(db, db.execute("PRAGMA page_size").fetchone()[0])
    if manager_root.stat().st_dev == device:
        with transcripts.database(manager_root, "brains.sqlite", timeout=_PROBE_TIMEOUT_SECONDS) as manager:
            manager.execute("BEGIN")
            reusable = (manager.execute("PRAGMA page_size").fetchone()[0]
                        * manager.execute("PRAGMA freelist_count").fetchone()[0])
            needed += max(0, _outputs(manager) - reusable)
    return needed


def remaining(db, root, manager_root, reader=None):
    """Report the tighter estimate. Never budget future prompts or tool calls."""
    free, space, _, page = event_capacity.headroom(db, root)
    free -= _rollback_bytes(db, page)
    if manager_root is not None:
        with (reader(manager_root) if reader else transcripts.database(manager_root, "brains.sqlite")) as manager:
            other_free, other_space, reusable, _ = event_capacity.headroom(manager, manager_root)
            outputs = _outputs(manager)
        growth = max(0, outputs - reusable)
        if root.stat().st_dev == manager_root.stat().st_dev:
            free -= growth
        free = min(free, other_free - growth)
        space = min(space, other_space - outputs)
    return max(0, min(free, space) - transcripts.MANAGER_RESERVE_BYTES)


def writable(db, root, manager_root, growth, *, reader=None):
    try:
        if reader is None:
            return remaining(db, root, manager_root) > growth
        return read_observer(remaining, db, root, manager_root, reader) > growth
    except (OSError, AttributeError, NotImplementedError, ValueError, sqlite3.Error):
        return False
