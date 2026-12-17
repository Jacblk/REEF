"""One temporary extension per member. Expiry closes growth without erasure."""

import json
import re

from . import capacity


_COLUMNS = ("grant_id", "bytes", "purpose", "acquired_ns", "renewed_ns", "expires_at_ns", "operation_id")


def install(db):
    db.execute("""CREATE TABLE storage_leases(
        member_id TEXT PRIMARY KEY, grant_id TEXT NOT NULL, bytes INTEGER NOT NULL CHECK(bytes>0),
        purpose TEXT NOT NULL, acquired_ns INTEGER NOT NULL, renewed_ns INTEGER NOT NULL,
        expires_at_ns INTEGER NOT NULL, operation_id TEXT NOT NULL)""")
    db.execute("PRAGMA user_version=5")


def validate(request):
    action = request.get("action")
    fields = {
        "request": {"action", "bytes", "purpose", "expires_at_ns"},
        "renew": {"action", "grant_id", "expires_at_ns"},
        "release": {"action", "grant_id"},
        "convert": {"action", "grant_id"},
    }
    if type(action) is not str or fields.get(action) != set(request):
        raise ValueError("Specify a single storage lease action")
    for field in ("bytes", "expires_at_ns"):
        if field in request and (type(request[field]) is not int or not 1 <= request[field] < 2**63):
            raise ValueError("Invalid lease amount or expiry")
    if action == "request":
        # This purpose is a short code, never a free-form copy of a memory.
        if request["purpose"] not in ("project", "migration", "review", "practice"):
            raise ValueError("Specify the intended storage use")
    elif not re.fullmatch("[a-f0-9]{32}", request["grant_id"]):
        raise ValueError("An original grant ID is required")


def current(db, member):
    if db.execute("PRAGMA user_version").fetchone()[0] < 5:
        return None
    row = db.execute("""SELECT l.*,u.extra,o.receipt FROM storage_leases l
        LEFT JOIN memory_usage u USING(member_id)
        LEFT JOIN operations o ON o.member_id=l.member_id AND o.operation_id=l.operation_id
        WHERE l.member_id=?""", (member,)).fetchone()
    if row is None:
        return None
    lease = {key: row[key] for key in _COLUMNS}
    if (not row["receipt"] or not row["extra"] or row["extra"] < row["bytes"]
            or json.loads(row["receipt"]).get("storage_lease") != {**lease, "state": "active"}):
        raise ValueError("Storage lease differs from its recorded extension")
    return lease


def active(lease, now):
    return bool(lease and lease["renewed_ns"] <= now < lease["expires_at_ns"])


def propose(db, member, previous, request, op, now):
    action = request["action"]
    if action == "request":
        if previous or request["expires_at_ns"] <= now:
            return None
        return {"grant_id": op, "operation_id": op, "acquired_ns": now, "renewed_ns": now,
                "bytes": request["bytes"], "expires_at_ns": request["expires_at_ns"],
                "purpose": request["purpose"], "state": "active"}
    if not previous or request["grant_id"] != previous["grant_id"] or previous["renewed_ns"] > now:
        return None
    if action == "renew":
        if request["expires_at_ns"] <= max(now, previous["expires_at_ns"]):
            return None
        return {**previous, "state": "active", "operation_id": op, "renewed_ns": now,
                "expires_at_ns": request["expires_at_ns"]}
    # Recount active custody before making any reservation available to others.
    capacity.verified(db, member)
    return {**previous, "state": "released" if action == "release" else "converted", "operation_id": op}


def publish(db, member, lease):
    if db.execute("PRAGMA user_version").fetchone()[0] < 5:
        install(db)
    if lease["state"] == "active":
        db.execute("INSERT OR REPLACE INTO storage_leases VALUES(?,?,?,?,?,?,?,?)",
                   (member, *(lease[key] for key in _COLUMNS)))
    else:
        db.execute("DELETE FROM storage_leases WHERE member_id=?", (member,))
