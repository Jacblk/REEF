"""Operator review of one interrupted DeepSeek request under the service lock."""

import json
import sqlite3
import time

from reef._foundation import canonical, digest
from .api_providers import API_KEY_PROVIDERS, find_provider
from .routes import api_key_route


def _reject(reason):
    return {"status": "rejected", "reason": reason, "result": None}


def check(service, member_id, target_operation_id):
    """Read only original local evidence. No provider call, resume or key check."""
    core, original = service.core, target_operation_id
    if member_id in service._active or member_id in service._controls:
        return _reject("member_busy")
    with service._database() as db:
        pending = db.execute("SELECT operation_id,outcome FROM receipts WHERE member_id=? "
                             "AND action='model_recovery_fence' AND state='unknown' LIMIT 1",
                             (member_id,)).fetchone()
    if pending:
        review = json.loads(pending["outcome"])["pending_fence"]
        if review["target_operation_id"] != original:
            return _reject("target_activity_changed")
        return {"status": "unknown", "reason": "model_recovery_pending", "result": {
            "member_id": member_id, "target_operation_id": original, "operation_id": pending["operation_id"]}}
    grant = core._resources.owner(member_id)
    if not grant or grant["operation_id"] != original or grant["turn_id"] != original:
        return _reject("target_activity_changed")
    if (grant["worker"] or grant["state"] != "unknown" or grant.get("admission") != "api_key"
            or grant["account_ref"] or grant.get("request_kind") not in {"human", "autonomous"}):
        return _reject("model_recovery_unavailable")
    with service._database() as db:
        receipt = db.execute("SELECT * FROM receipts WHERE operation_id=? AND member_id=? "
                             "AND action='run' AND state IN ('unknown','settled')",
                             (original, member_id)).fetchone()
    if receipt is None:
        return _reject("original_turn_unavailable")
    current = core.brain(member_id, "read")
    brain = (current.get("result") or {}).get("brain") or {}
    lookup = core.brain(member_id, "lookup", operation_id=original)
    recorded = lookup.get("result") or {}
    previous = recorded.get("brain") or {}
    if (current["status"] != "known" or lookup["status"] != "known" or brain.get("state") != "unknown"
            or brain.get("turn_id") != original or recorded.get("operation_state") != "unknown"
            or any(previous.get(k) != brain.get(k) for k in ("member_id", "turn_id", "generation", "connection"))):
        return _reject("original_turn_unavailable")
    route = core._route(member_id, brain)
    if (not api_key_route(route) or route["connection_id"] != grant["connection_id"]
            or route["provider"] not in {"DeepSeek", "DeepSeek-Chat"}
            or route["endpoint"] != find_provider(route["provider"], API_KEY_PROVIDERS).endpoint):
        return _reject("model_recovery_unavailable")
    effect = core._resources.uncertain_inference(original)
    if not effect:
        return _reject("effects_unresolved")
    counts = core._resources.dispatch_counts(original)
    review = {"member_id": member_id, "target_operation_id": original,
              "request_kind": grant["request_kind"], "provider": route["provider"],
              "model": route["model"], "connection_id": route["connection_id"],
              "generation": brain["generation"], "reason": grant["reason"],
              "dispatch_id": effect["dispatch_id"], "kind": effect["kind"],
              "model_requests": sum(c["total"] for c in counts if c["kind"] in {"model", "compaction"})}
    review["confirmation"] = digest([core.profile["profile_id"], grant, counts, review])
    return {"status": "known", "result": review, "reason": None}


def _record(service, row):
    receipt = service._view(row)
    if receipt["state"] == "refused":
        return _reject(receipt["outcome"]["reason"])
    return {"status": "known" if receipt["state"] == "settled" else "unknown",
            "result": receipt, "reason": receipt["outcome"].get("reason")}


def _resolve(service, row, rotation):
    """Only the persisted matching rotation can release this one worker reservation."""
    member, op = row["member_id"], row["operation_id"]
    review = json.loads(row["outcome"])["pending_fence"]
    result = rotation.get("result") or {}
    current, previous = result.get("brain") or {}, result.get("previous_brain") or {}
    original = review["target_operation_id"]
    if rotation["status"] == "rejected" or rotation.get("reason") == "operation_not_found":
        reason = rotation.get("reason") if rotation["status"] == "rejected" else "model_rotation_not_applied"
        state, outcome = "refused", {"status": "rejected", "reason": reason}
    elif (rotation["status"] == "known" and result.get("operation_state") == "completed"
            and (result.get("previous_operation") or {}).get("operation_id") == original
            and previous.get("turn_id") == original and previous.get("state") == "unknown"
            and previous.get("generation") == review["generation"]
            and current.get("generation") == review["generation"] + 1
            and all(brain.get("member_id") == member and
                    (brain.get("connection") or {}).get("connection_id") == review["connection_id"]
                    for brain in (current, previous))
            and service.core._resources.close_fenced_inference(review, op)):
        service._finish_model_isolation(member, original)
        state, outcome = "settled", {"status": "known", "target_operation_id": original,
            "operation_state": "isolated", "generation": current["generation"]}
    else:
        return _record(service, row)
    with service._database() as db:
        service._update(db, op, member, state, outcome)
        return _record(service, db.execute("SELECT * FROM receipts WHERE operation_id=?", (op,)).fetchone())


def reconcile(service, pending=None):
    """Repair a lost acknowledgement from a prior rotation. Never initiate a rotation here."""
    rows = [pending]
    if pending is None:
        with service._database() as db:
            rows = db.execute("SELECT * FROM receipts WHERE action='model_recovery_fence' "
                              "AND state='unknown'").fetchall()
    for row in rows:
        try:
            rotation = service.core.brain(row["member_id"], "lookup", operation_id=row["operation_id"])
            # A denied lookup tells us nothing about a previously attempted rotation.
            if rotation["status"] != "rejected":
                _resolve(service, row, rotation)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            # Missing custody evidence must not bring down the service or unlock the member.
            continue


def fence(service, arguments):
    """An exact human confirmation authorizes a new generation, never a replacement request."""
    if service._closing:
        return _reject("service_stopping")
    op, member = arguments["operation_id"], arguments["member_id"]
    action = "model_recovery_fence"
    fingerprint = digest([action, arguments])
    with service._database() as db:
        prior = db.execute("SELECT * FROM receipts WHERE operation_id=?", (op,)).fetchone()
    if prior:
        return _record(service, prior) if prior["request_hash"] == fingerprint else _reject("operation_conflict")
    checked = check(service, member, arguments["target_operation_id"])
    if checked["status"] != "known":
        return _reject(checked["reason"])
    review = checked["result"]
    if review["confirmation"] != arguments["confirmation"]:
        return _reject("model_recovery_changed")
    # Journal intent before the separate brain and resource commits. Use the
    # same original ID on both sides of the service / brain handoff.
    now = time.time_ns()
    with service._database() as db:
        db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                   (op, fingerprint, action, member, "unknown", now, now,
                    canonical({"status": "unknown", "pending_fence": review})))
        row = db.execute("SELECT * FROM receipts WHERE operation_id=?", (op,)).fetchone()
    rotated = service.core.rotate_model(member, review["connection_id"], review["generation"], op)
    return _resolve(service, row, rotated)
