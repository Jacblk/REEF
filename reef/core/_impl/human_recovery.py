"""Reconcile original human activities under exclusive service ownership."""

import re
import sqlite3

from reef.brains import ReefAgentBackend

from .activity import failed_open, release_unused
from .control_storage import receipt_data


_TERMINAL = {"completed", "failed", "cancelled"}
_HELD = {"held", "auth_required", "waiting_permission"}


def _matches(grant, member, original, prior):
    binding = prior.get("account_binding")
    if "account_binding" in prior:
        if (not isinstance(binding, dict) or binding.get("state") != "bound"
                or binding.get("member_id") != member or not binding.get("account_ref")
                or binding["account_ref"] != grant["account_ref"] or binding.get("account_id") != grant["route_id"]
                or type(binding.get("version")) is not int or type(grant.get("binding_version")) is not int
                or binding["version"] != grant["binding_version"]):
            return False
    return (grant.get("operation_id") == original and grant.get("member_id") == member
            and grant.get("request_kind") == "human" and grant.get("turn_id") in {None, original}
            and prior.get("turn_id") in (None, original)
            and prior.get("original_operation_id", original) == original
            and ("generation" not in prior or type(prior["generation"]) is int and prior["generation"] > 0
                 and grant.get("generation", prior["generation"]) == prior["generation"])
            and prior.get("demand_hash", grant.get("demand_hash")) == grant.get("demand_hash"))


def _unused(core, grant, prior, observation, effects):
    """No initial execution claim is possible after the exclusive owner changes."""
    if (observation.get("status") != "unknown" or observation.get("reason") != "operation_not_found"
            or grant.get("turn_id") is not None or effects or "recovering" in grant
            or not grant.get("demand_hash")):
        return None
    member, original = grant["member_id"], grant["operation_id"]
    if grant.get("execution_id", False) is None and "execution_operation_id" not in grant:
        reason = grant.get("reason") or prior.get("reason") or "unused_grant_reconciled"
        if ((grant["state"] == "ended" and not grant["worker"])
                or release_unused(core, member, original, grant["demand_hash"], reason)):
            return {"status": "rejected", "operation_state": "not_started", "reason": reason}
    # Old Core could claim a worker and fail in the local session handshake
    # before it ever issued submit. Require the exact persisted open result;
    # missing turn or dispatch rows alone do not establish that boundary.
    if (grant.get("reason") == "backend_outcome_unavailable" and not grant["worker"]
            and prior.get("brain_state") == "unknown" and prior.get("turn_id") is None
            and grant["state"] in {"unknown", "ended"}):
        generation = prior.get("generation")
        if (failed_open(core, member, generation)
                and ReefAgentBackend.turn_evidence(core.root / "harness", core.context,
                                                   member, generation, original) is None):
            if grant["state"] != "ended":
                result = core._resources.finish(original, "ended", reason=grant["reason"],
                                                 worker_quiescent=True, expected=grant)
                if result["status"] != "known" or result["result"]["state"] != "ended":
                    return None
            return {"status": "rejected", "operation_state": "not_started",
                    "reason": "session_open_failed", "next_action": "verify_habitat_and_session"}
    return None


def _executor_matches(service, grant):
    original = grant["operation_id"]
    executor = grant.get("execution_operation_id", original)
    with service._database() as db:
        row = db.execute("SELECT * FROM receipt_history WHERE operation_id=? AND member_id=?",
                         (executor, grant["member_id"])).fetchone()
    if not row:
        # A foreground turn may have a service control but no run receipt.
        return executor == original and "execution_operation_id" not in grant
    saved = receipt_data(row)
    if saved is None or not _matches(grant, grant["member_id"], original, saved):
        return False
    if "execution_operation_id" in grant:
        # Controls need not repeat an account, but the actual worker's
        # service receipt must attest its original subscription binding.
        if grant.get("admission") == "api_key":
            if ("account_binding" in saved or not grant.get("connection_id") or grant.get("account_ref") != ""
                    or grant.get("route_id") is not None):
                return False
        elif not saved.get("account_binding"):
            return False
    if executor == original:
        if row["action"] != "run":
            return False
    elif row["action"] != "resume" or saved.get("target_operation_id") != original:
        return False
    return (("execution_operation_id" not in grant or "execution_id" in saved)
            and saved.get("execution_id", grant["execution_id"]) == grant["execution_id"]
            and ("generation" not in saved or "generation" not in grant
                 or saved["generation"] == grant["generation"]))


def _reconcile(service, grant, command, prior, action, dispatches):
    core = service.core
    original, member = grant["operation_id"], grant["member_id"]
    observed = core.brain(member, "lookup", operation_id=original)
    execution = grant.get("execution_id")
    if execution is not None and (not isinstance(execution, str) or not re.fullmatch("[a-f0-9]{32}", execution)
                                  or not _executor_matches(service, grant)):
        return None, "execution_owner_unconfirmed"
    if (action in {"interrupt", "activity_stop"} and grant["state"] == "ended"
            and grant["worker"] is False and all(item["state"] == "settled" for item in dispatches)):
        stop = core._resources.stop_evidence(command, original, member)
        receipt = stop.get("result") or {}
        # A late control can observe an already ended task without owning
        # its original stop. Its own fingerprint must still name this task.
        ended_before_stop = receipt.get("state") == "ended" and receipt.get("worker") is False
        stopped_here = (grant["stop_state"] == "ended" and grant.get("stop_operation_id") == command
                        and receipt.get("stop_operation_id") == command)
        if (stop["status"] == "known" and receipt.get("operation_id") == original
                and receipt.get("member_id") == member and (ended_before_stop or stopped_here)):
            return {"status": "known", "operation_state": "ended",
                    "turn_id": grant.get("turn_id"), "reason": "original_stop_reconciled"}, None
        return None, "control_outcome_unconfirmed"
    if action == "run":
        unused = _unused(core, grant, prior, observed, dispatches)
        if unused:
            return unused, None
    if execution is None:
        if ("recovering" in grant and action == "resume" and grant.get("turn_id") == original
                and grant.get("execution_operation_id", command) == command):
            # Reacquisition committed but this resume never claimed the worker.
            # Retain the original account and every prior effect.
            previous = core._resources.lookup(command)
            acquired = previous.get("result") or {}
            if (previous["status"] == "known" and acquired.get("operation_id") == original
                    and acquired.get("member_id") == member and acquired.get("turn_id") == original):
                if grant["state"] == "active":
                    core._resources.finish(original, "unknown", reason="resume_interrupted",
                                           worker_quiescent=True, expected=grant)
                return {"status": "rejected", "operation_state": "not_started",
                        "reason": "resume_interrupted", "next_action": "resume_original_turn"}, None
        return None, "execution_owner_unconfirmed"
    if any(item["state"] != "settled" for item in dispatches):
        return None, "effects_unresolved"
    result = observed.get("result") or {}
    brain = result.get("brain") or {}
    phase = result.get("operation_state")
    generation = brain.get("generation")
    if (observed["status"] != "known" or (observed.get("operation") or {}).get("operation_id") != original
            or brain.get("member_id") != member or brain.get("turn_id") != original
            or type(generation) is not int or generation < 1
            or grant.get("generation", generation) != generation
            or prior.get("generation", generation) != generation
            or phase not in _TERMINAL | _HELD or brain.get("state") != phase):
        return None, "original_turn_unconfirmed"
    current = core.brain(member, "read")
    binding = (current.get("result") or {}).get("brain") or {}
    if (current["status"] != "known" or binding.get("member_id") != member
            or binding.get("generation") != generation or binding.get("turn_id") != original):
        return None, "original_binding_changed"
    if grant.get("admission") == "api_key":
        route = grant.get("connection_id")
        if not route or any((item.get("connection") or {}).get("connection_id") != route for item in (brain, binding)):
            return None, "original_binding_changed"
    evidence = ReefAgentBackend.turn_evidence(core.root / "harness", core.context, member, generation, original)
    effects = [(item["dispatch_id"], item["kind"], item["state"]) for item in dispatches]
    if (not evidence or evidence["state"] != phase or evidence["prompt_hash"] != grant.get("demand_hash")
            or sorted(effects) != sorted(evidence["effects"])
            or effects and grant.get("turn_id") != original
            or phase == "completed" and not any(kind == "model" for _, kind, _ in effects)):
        return None, "dispatch_evidence_incomplete"
    state = "ended" if phase in _TERMINAL else "held"
    if state == "held" and (grant["state"] == "ended" or grant["stop_state"] != "none"):
        return None, "original_stop_unresolved"
    if command != original:
        # A stop acknowledgement is not proof of cancellation, and the
        # original's result alone cannot establish a particular resume ran.
        control = core.brain(member, "lookup", operation_id=command)
        detail = control.get("result") or {}
        target = detail.get("brain") or {}
        if (control["status"] != "known" or target.get("member_id") != member
                or target.get("generation") != generation or target.get("turn_id") != original
                or (control.get("operation") or {}).get("operation_id") != command
                or detail.get("operation_state") not in _TERMINAL | _HELD):
            return None, "control_outcome_unconfirmed"
        phase = detail["operation_state"]
    if grant["state"] != state or grant["worker"]:
        finished = core._resources.finish(original, state, reason=brain.get("reason"),
                                          worker_quiescent=True, expected=grant)
        if finished["status"] != "known" or finished["result"]["state"] != state:
            return None, "activity_changed"
    summary = {"status": "known", "operation_state": phase, "brain_state": brain["state"],
               "turn_id": original, "generation": generation,
               "reason": brain.get("reason") or "original_completion_reconciled"}
    if phase in _HELD:
        summary["next_action"] = "resume_original_turn"
    return summary, None


def recover(service, *, target=None):
    """Startup or a completed explicit control. Never dispatch, resume or stop."""
    core = service.core
    with service._database() as db:
        query = "SELECT * FROM receipts WHERE action IN ('run','resume','activity_stop','interrupt') "
        if target is None:
            rows = db.execute(query + "AND (state='unknown' OR (state='settled' AND action='run' "
                              "AND outcome LIKE '%worker_unavailable%'))").fetchall()
        else:
            rows = db.execute(query + "AND state='unknown' AND member_id=?", (target[0],)).fetchall()
    for row in rows:
        member, op, action = row["member_id"], row["operation_id"], row["action"]
        prior = receipt_data(row)
        if prior is None:
            continue
        if row["state"] == "settled" and (prior.get("reason") != "worker_unavailable"
                                          or prior.get("operation_state") == "not_started"):
            continue
        original = op if action == "run" else prior.get("target_operation_id")
        if (not isinstance(original, str) or not re.fullmatch("[0-9a-f]{32}", original)
                or target is not None and target != (member, original)):
            continue
        try:
            observed, dispatches = core._resources.recovery_evidence(original)
            grant = observed.get("result") or {}
            if grant.get("request_kind") == "autonomous":
                continue
            result, reason = None, "original_grant_unconfirmed"
            if observed["status"] == "known" and _matches(grant, member, original, prior):
                # Before converting a failed reacquisition to unknown, let the
                # existing pause path prove that a transient, unsent step never
                # reached the brain. Only the matching control may release it.
                if (target is None and action == "resume" and grant.get("state") == "active"
                        and prior.get("reason") == "service_execution_interrupted"
                        and grant.get("execution_operation_id", op) == op
                        and (grant.get("execution_id") is None or _executor_matches(service, grant))
                        and service._recover_held_control(grant, row) is not None):
                    continue
                result, reason = _reconcile(service, grant, op, prior, action, dispatches)
                if (not result and grant["state"] == "active" and grant["worker"]
                        and reason != "execution_owner_unconfirmed" and target is None):
                    # The exclusive owner proves local quiescence only.
                    core._resources.finish(original, "unknown", reason=reason,
                                           worker_quiescent=True, expected=grant)
            elif (action == "run" and prior.get("reason") == "service_admission_interrupted"
                  and not grant and (observed["status"] == "rejected"
                                    or observed.get("reason") == "operation_unknown")):
                # Only the committed pre-admission intent can take this path.
                result = {"status": "rejected", "operation_state": "not_started",
                          "reason": observed.get("reason") if observed["status"] == "rejected"
                          else "service_admission_interrupted"}
        except (OSError, sqlite3.Error, KeyError, TypeError, ValueError):
            result, reason = None, "original_evidence_unavailable"
        if result:
            for key in ("target_operation_id", "account_binding", "execution_id", "demand_hash", "generation"):
                if key in prior:
                    result[key] = prior[key]
            state = "refused" if observed["status"] == "rejected" else "settled"
        else:
            state = "unknown"
            result = {**prior, "status": "unknown", "original_operation_id": original,
                      "recovery_reason": reason, "next_action": "verify_original_dispatches"
                      if reason == "effects_unresolved" else "reconcile_original_operation"}
        if row["state"] != state or prior != result:
            with service._database() as db:
                service._update(db, op, member, state, result)
