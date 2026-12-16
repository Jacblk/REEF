"""Private maintenance of completed activity history inside the resource transaction."""

import json
import secrets

from reef._foundation import canonical

from . import ledger_archive


def unused_range(db):
    """Reserve an unused range of 48-bit prefixes once, before the first rotation.

    Merge the two ordered indexes. No per-ID blacklist survives a full deletion.
    Leave 80 random bits per ID and start at an unpredictable point in the gap.
    """
    start, size, lower = 0, 0, 0
    for row in db.execute("""SELECT operation_id FROM receipt_history
            UNION ALL SELECT operation_id FROM joint_plans ORDER BY operation_id"""):
        value = int(row[0][:12], 16)
        if value - lower > size:
            start, size = lower, value - lower
        lower = value + 1
    if 2**48 - lower > size:
        start, size = lower, 2**48 - lower
    first = start + secrets.randbelow(max(1, size // 2))
    return format(first, "012x"), format(start + size - 1, "012x")


def install(db):
    # Older receipts only stored the initial response. Index successful control
    # and allocation references once so cleanup does not scan all prior requests.
    if "activity_id" not in {row["name"] for row in db.execute("PRAGMA table_info(receipts)")}:
        db.execute("ALTER TABLE receipts ADD COLUMN activity_id TEXT")
        for row in db.execute("SELECT operation_id,response FROM receipts"):
            activity = target(json.loads(row["response"]), row["operation_id"])
            if activity is not None:
                db.execute("UPDATE receipts SET activity_id=? WHERE operation_id=?",
                           (activity, row["operation_id"]))
    if "pending" not in {row["name"] for row in db.execute("PRAGMA table_info(joint_plans)")}:
        db.execute("ALTER TABLE joint_plans ADD COLUMN pending INTEGER NOT NULL DEFAULT 0")
        for row in db.execute("SELECT operation_id,response FROM joint_plans"):
            if json.loads(row["response"])["status"] != "known":
                db.execute("UPDATE joint_plans SET pending=1 WHERE operation_id=?", (row["operation_id"],))
    db.execute("CREATE INDEX IF NOT EXISTS pending_plans ON joint_plans(pending) WHERE pending=1")
    db.execute("CREATE INDEX IF NOT EXISTS activity_receipts ON receipts(activity_id) WHERE activity_id IS NOT NULL")
    db.execute("CREATE INDEX IF NOT EXISTS unsettled_dispatches ON dispatches(operation_id) WHERE state!='settled'")
    db.execute("CREATE INDEX IF NOT EXISTS completed_grants ON grants(state)")


def target(response, operation_id):
    result = response.get("result") or {}
    grant = result.get("grant") or result
    original = grant.get("operation_id")
    if original != operation_id and "request_kind" in grant:
        return original
    return None


def settled(db, operation_id):
    row = db.execute("SELECT data FROM grants WHERE operation_id=? AND state='ended' AND worker=0",
                     (operation_id,)).fetchone()
    if row is None or db.execute("SELECT 1 FROM dispatches WHERE operation_id=? AND state!='settled'",
                                 (operation_id,)).fetchone():
        return None
    grant = json.loads(row[0])
    if (grant["state"] != "ended" or grant["worker"] or grant["operation_id"] != operation_id
            or grant["stop_state"] not in {"none", "ended"}):
        return None
    return grant


def pending_dispatches(db):
    pending = set()
    for row in db.execute("SELECT response FROM joint_plans WHERE pending=1"):
        result = json.loads(row[0])["result"]
        if "operation_ids" not in result:
            return None
        pending.update(result["operation_ids"])
    return pending


_RECOVERY_FIELDS = ("account_ref", "route_id", "binding_version", "admission", "connection_id", "execution_id",
                    "execution_operation_id", "generation", "recovering", "stop_operation_id")


def recovery_evidence(proof, recovery):
    """Read the private, sealed execution binding separately from the public receipt."""
    if not isinstance(recovery, dict) or "execution_id" not in recovery:
        return None
    binding = {key: recovery[key] for key in _RECOVERY_FIELDS if key in recovery}
    dispatches = [{"dispatch_id": effect, "kind": kind, "state": state}
                  for effect, kind, state in recovery["dispatches"]]
    return {**proof, **binding}, dispatches


def compact_one(db, operation_id, pending):
    if pending is None or operation_id in pending:
        return False
    grant = settled(db, operation_id)
    if grant is None or grant.get("fenced_by"):
        return False
    # A damaged or ambiguous original receipt cannot be turned into proof of success.
    original = db.execute("SELECT response FROM receipts WHERE operation_id=?", (operation_id,)).fetchone()
    if original is None:
        return False
    recorded = json.loads(original[0])
    if (recorded.get("status") != "known" or (recorded.get("result") or {}).get("operation_id") != operation_id):
        return False
    # Keep the attribution and demand binding needed by original lookup,
    # autonomous recovery and the service's lost-acknowledgement path.
    proof = {key: grant[key] for key in ("operation_id", "member_id", "request_kind",
             "turn_id", "state", "reason", "worker", "stop_state", "demand_hash")}
    response = {"status": "known", "result": proof, "reason": None}
    # A terminal grant can precede the final service or chat acknowledgement.
    # Preserve the exact claimed worker, binding and effects in the sealed row.
    # Neither requests nor outputs belong in this record.
    if grant["request_kind"] == "human":
        recovery = {key: grant[key] for key in _RECOVERY_FIELDS if key in grant}
        recovery["dispatches"] = [list(row) for row in db.execute(
            "SELECT dispatch_id,kind,state FROM dispatches WHERE operation_id=? ORDER BY rowid",
            (operation_id,))]
        response["recovery"] = recovery
    if not db.execute("UPDATE receipts SET response=? WHERE operation_id=?",
                      (canonical(response), operation_id)).rowcount:
        return False
    for row in db.execute("SELECT operation_id,response FROM receipts WHERE activity_id=?", (operation_id,)):
        prior = json.loads(row["response"])
        if prior.get("status") != "known":
            continue
        result = prior["result"]
        if "grant" in result:
            result.update(state="ended", grant={"member_id": grant["member_id"],
                          "operation_id": operation_id, "state": "ended", "worker": False})
            result.pop("decision", None)
        else:
            prior["result"] = {key: result[key] for key in
                               ("operation_id", "member_id", "turn_id", "stop_operation_id") if key in result}
            prior["result"].update(state="ended", worker=False, stop_state=grant["stop_state"])
        db.execute("UPDATE receipts SET response=? WHERE operation_id=?",
                   (canonical(prior), row["operation_id"]))
    rows = db.execute("SELECT * FROM receipts WHERE operation_id=? OR activity_id=?",
                      (operation_id, operation_id)).fetchall()
    ledger_archive.move(db, rows)
    db.execute("DELETE FROM dispatches WHERE operation_id=?", (operation_id,))
    db.execute("DELETE FROM grants WHERE operation_id=?", (operation_id,))
    return True


def archive_terminal(db, pending):
    """Migrate old proofs, independent final control responses and durable denials."""
    if pending is None:
        return
    cursor = ""
    while True:
        rows = db.execute("""SELECT r.* FROM receipts r WHERE operation_id>?
            AND NOT EXISTS (SELECT 1 FROM grants g WHERE g.operation_id=coalesce(r.activity_id,r.operation_id))
            AND NOT EXISTS (SELECT 1 FROM dispatches d WHERE d.operation_id=coalesce(r.activity_id,r.operation_id))
            ORDER BY operation_id LIMIT 128""", (cursor,)).fetchall()
        if not rows:
            return
        eligible = []
        for row in rows:
            cursor = row["operation_id"]
            if cursor in pending or row["activity_id"] in pending:
                continue
            response = json.loads(row["response"])
            result = response.get("result") or {}
            if response["status"] == "rejected" or (response["status"] == "known"
                    and result.get("state") in {None, "ended", "deferred"}):
                eligible.append(row)
        ledger_archive.move(db, eligible)


def deletion_scope(db, activities):
    """Collect the precise records covered by a human's activity selection."""
    commands, owners = set(activities), {}
    for operation in activities:
        receipt = db.execute("SELECT * FROM receipt_history WHERE operation_id=?", (operation,)).fetchone()
        if receipt is None or receipt["activity_id"] is not None:
            return None
        result = json.loads(receipt["response"]).get("result") or {}
        if result.get("operation_id") != operation or "request_kind" not in result:
            return None
        owners[operation] = result["member_id"]
        grant = settled(db, operation)
        if grant and grant.get("fenced_by"):
            return None
        if grant is None:
            # A previously compacted terminal proof has neither grant nor effects.
            if (result.get("state") != "ended" or result.get("worker") is not False
                    or db.execute("SELECT 1 FROM grants WHERE operation_id=?", (operation,)).fetchone()
                    or db.execute("SELECT 1 FROM dispatches WHERE operation_id=?", (operation,)).fetchone()):
                return None
        commands.update(row[0] for row in db.execute(
            "SELECT operation_id FROM receipt_history WHERE activity_id=?", (operation,)))

    # A shared plan is separate custody. Never erase a sibling's evidence.
    plans = []
    for row in db.execute("SELECT operation_id,response FROM joint_plans ORDER BY operation_id"):
        response = json.loads(row["response"])
        result = response.get("result") or {}
        if response["status"] != "known":
            if "operation_ids" not in result or activities.intersection(result["operation_ids"]):
                return None
            continue
        outcomes = result["outcomes"]
        remaining = [item for item in outcomes if item["state"] == "rejected"
                     or owners.get(item["operation_id"]) != item["member_id"]]
        if len(outcomes) == len(remaining):
            continue
        if remaining:
            result.update(outcomes=remaining, partial_history=True)
        plans.append((row["operation_id"], canonical(response) if remaining else None))
    return sorted(commands), plans


def delete(db, activities, commands, plans):
    """Called only after the old request namespace is closed in this transaction."""
    for operation in activities:
        db.execute("DELETE FROM dispatches WHERE operation_id=?", (operation,))
        db.execute("DELETE FROM grants WHERE operation_id=?", (operation,))
    ledger_archive.purge(db, commands)
    db.executemany("DELETE FROM receipts WHERE operation_id=?", ((op,) for op in commands))
    for operation, remaining in plans:
        if remaining is None:
            db.execute("DELETE FROM joint_plans WHERE operation_id=?", (operation,))
        else:
            db.execute("UPDATE joint_plans SET response=? WHERE operation_id=?", (remaining, operation))
    affected = set(commands)
    events = []
    for row in db.execute("SELECT sequence,data FROM events"):
        event = json.loads(row["data"])
        if event["operation_id"] in affected and (event["kind"] in {
                "turn_attached", "stop_requested", "allocation_decided"}
                or event["kind"].startswith(("activity_", "dispatch_", "execution_"))):
            events.append((row["sequence"],))
    db.executemany("DELETE FROM events WHERE sequence=?", events)
