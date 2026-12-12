"""Check original activity dependencies before deleting terminal evidence."""

from contextlib import ExitStack
import json
import sqlite3

from reef._foundation import recovery_read, safe_directory

from .accounts import identifier


def _service_pending(db, targets):
    # Resume and stop receipts have their own command IDs. Only their recorded
    # original activity can repair an interrupted handoff.
    for row in db.execute("SELECT operation_id,action,outcome FROM receipts "
                          "WHERE action IN ('run','resume','activity_stop','interrupt') "
                          "AND state NOT IN ('settled','refused')"):
        outcome = json.loads(row["outcome"])
        if not isinstance(outcome, dict):
            return True
        target = row["operation_id"] if row["action"] == "run" else outcome.get("target_operation_id")
        if identifier(target) in targets:
            return True
    return False


def recovery_pending(core, operation_ids) -> bool:
    """Require exclusive execution ownership and no outstanding database locks."""
    try:
        targets = {identifier(operation) for operation in operation_ids}
        root = safe_directory(core.root)
        with ExitStack() as locks:
            def source(name, filename):
                folder = root / name
                try:
                    folder.lstat()
                except FileNotFoundError:
                    if getattr(core, "_" + name, None) is None:
                        return None
                    raise
                return locks.enter_context(recovery_read(folder / filename))

            conversations = source("conversations", "messages.sqlite3")
            autonomy = source("autonomy", "opportunities.sqlite3")
            service = source("service", "receipts.sqlite3")
            for operation in targets:
                if conversations is not None and conversations.execute(
                        "SELECT 1 FROM wakes WHERE operation_id=? "
                        "AND state NOT IN ('ended','refused','not_requested')", (operation,)).fetchone():
                    return True
                if autonomy is not None and autonomy.execute(
                        "SELECT 1 FROM operations WHERE operation_id=? AND kind='attempt' "
                        "AND state NOT IN ('ended','refused')", (operation,)).fetchone():
                    return True
            return service is not None and _service_pending(service, targets)
    except (OSError, sqlite3.Error, TypeError, ValueError, RecursionError):
        # A missing, damaged or busy enabled store cannot authorize deletion.
        return True
