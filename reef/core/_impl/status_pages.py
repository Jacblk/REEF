"""Versioned, read-only pagination of already-authorized Core status metadata."""

import sqlite3

from reef._foundation import StatusReadDeadline, canonical, digest
from reef._state_storage import failure_state
from .page_cursor import parse_cursor


KEYS = {"members": "member_id", "accounts": "account_id", "account_bindings": "member_id",
        "connections": "connection_id", "activities": "operation_id", "observations": "route_id",
        "login_attempts": "operation_id", "operations": "operation_id", "births": "request_id",
        "active_controls": "operation_id", "obligations": "reference"}


DETAILS = {
    "birth_status": ("requests", "queue", "events"),
    "lifecycle_status": ("controls", "deletions", "work_orders", "queued_births", "state_loss_disclosures"),
    "state_loss_disclosures": ("disclosures",),
    "private_state_inspect": ("state_loss_disclosures",),
}


def validate_detail(arguments):
    parse_cursor(arguments.get("cursor", ""))
    limit = arguments.get("limit", 32)
    if type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError("Invalid detail limit")


def detail(epoch, actor, action, arguments, reply, frame_bytes):
    """Page parallel lists in the authorized view under one revision and offset."""
    if reply["status"] != "known":
        return reply
    result = reply["result"]
    target = arguments.get("member_id") or arguments.get("request_id")
    version = digest([epoch, actor, action, target, result])
    previous, start = parse_cursor(arguments.get("cursor", ""))
    if previous and previous != version:
        return {"status": "unknown", "reason": "snapshot_changed", "result": None}
    available = {key: len(result[key]) for key in DETAILS[action] if key in result}
    total = max(available.values(), default=0)
    if start and start >= total:
        raise ValueError("Invalid detail offset")

    def window(end):
        page = {**result, "version": version, "offset": start, "available": available,
                "next_cursor": f"{version}:{end}" if end < total else ""}
        page.update({key: result[key][start:end] for key in available})
        return {**reply, "result": page}

    # Include the actual escaped metadata, framing and cursor in the budget.
    # Try the full window first. On overflow only partial windows have a cursor.
    low, high = start + 1, min(total, start + arguments.get("limit", 32))
    end = high
    best = None
    while True:
        candidate = window(end)
        if len(canonical({"request_id": "0" * 32, **candidate})) + 1 <= frame_bytes:
            best, low = candidate, end + 1
        else:
            high = end - 1
        if low > high:
            return best or {"status": "unknown", "reason": "status_item_too_large", "result": None}
        end = (low + high) // 2


def validate(arguments):
    section, cursor = arguments.get("section"), arguments.get("cursor", "")
    parse_cursor(cursor)
    limit, target = arguments.get("limit", 32), arguments.get("item_id")
    if (type(section) is not str or section not in KEYS
            or set(arguments) - {"section", "cursor", "limit", "item_id"}
            or type(limit) is not int or not 1 <= limit <= 32
            or target is not None and (cursor or type(target) is not str or not 1 <= len(target) <= 192)):
        raise ValueError("Invalid status page")


def section_version(epoch, section, revision):
    return digest([epoch, section, revision])


def page(epoch, arguments, rows, *, project=None, revision=None, total=None):
    """Reject stale offsets. The order and membership must be reproduced by the reader."""
    section = arguments["section"]
    cursor, limit = arguments.get("cursor", ""), arguments.get("limit", 32)
    key = KEYS[section]
    version = section_version(epoch, section, rows if revision is None else revision)
    previous, start = parse_cursor(cursor)
    if previous and version != previous:
        return {"status": "unknown", "reason": "snapshot_changed", "result": None}
    target = arguments.get("item_id")
    if total is None:
        if target:
            rows = [row for row in rows if row.get(key) == target]
        total = len(rows)
        rows = rows[start:start + limit]
    if target and not rows:
        return {"status": "rejected", "reason": "status_item_unavailable", "result": None}
    if start and start >= total:
        raise ValueError("Invalid status offset")
    items, remaining = [], 120 * 1024
    for row in rows:
        value = project(row) if project else row
        size = len(canonical(value)) + 1
        if size > remaining:
            if items:
                break
            return {"status": "unknown", "reason": "status_item_too_large", "result": None}
        items.append(value)
        remaining -= size
    end = start + len(items)
    return {"status": "known", "reason": None, "result": {
        "section": section, "version": version, "available": total, "returned": len(items),
        "offset": start, "items": items, "next_cursor": f"{version}:{end}" if end < total else ""}}


def window(arguments):
    _, start = parse_cursor(arguments.get("cursor", ""))
    return {"start": start, "limit": arguments.get("limit", 32), "target": arguments.get("item_id")}


def registrations(snapshot):
    """Whitelist the non-secret registration and binding fields on every read path."""
    data = {name: [{key: row[key] for key in allowed if key in row} for row in snapshot[name]]
            for name, allowed in (
                ("accounts", ("account_id", "alias", "provider", "state", "account_ref", "canonical_account_id",
                              "subscription")),
                ("bindings", ("member_id", "account_id", "account_ref", "state", "version",
                              "pending_operation_id")))}
    for binding, row in zip(data["bindings"], snapshot["bindings"]):
        pending = row.get("pending_assignment")
        if binding.get("state") == "pending" and type(pending) is dict:
            binding["pending_assignment"] = {
                key: pending[key] for key in ("connection_id", "account_id", "expected_generation",
                                              "expected_version")
                if key in pending and type(pending[key]) in (str, int)}
    return data


class Sections:
    """Keep independent status reads available without disguising gaps as empty results."""

    def __init__(self):
        self.unavailable = set()

    def read(self, name, load, fallback):
        try:
            return load()
        except StatusReadDeadline:
            raise
        except sqlite3.Error as error:
            if failure_state(error) == "busy":
                raise
            self.unavailable.add(name)
            return fallback
        except (OSError, ValueError, TypeError, KeyError):
            self.unavailable.add(name)
            return fallback
