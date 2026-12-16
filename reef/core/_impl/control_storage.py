"""Free-space admission for routine writes sharing Core's control files."""

import json
import shutil


RESERVE = 8 * 1024**2
WRITE_MARGIN = 256 * 1024


def receipt_data(row):
    """Leave damaged bytes intact. They cannot authorize a transition for this activity."""
    try:
        data = json.loads(row["outcome"])
    except (ValueError, TypeError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def receipt_outcome(value):
    if "refused" in value:
        return {"status": "rejected", "reason": value["refused"], "details_expired": True}
    return value


def headroom(path, *, disk_free=None, reserve=RESERVE):
    """An admission margin for SQLite journals and settlement, not preallocation."""
    try:
        free = disk_free() if disk_free else shutil.disk_usage(path).free
    except OSError:
        free = None
    if type(free) is not int or free < 0:
        free = None
    return {"free_bytes": free, "reserve_bytes": reserve, "write_margin_bytes": WRITE_MARGIN,
            "alert": free is None or free <= 2 * (reserve + WRITE_MARGIN),
            "admission_closed": free is None or free <= reserve + WRITE_MARGIN}
