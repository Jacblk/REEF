"""Review and isolate one interrupted model request under the service lock."""

from contextlib import nullcontext
from dataclasses import dataclass
import json
import sqlite3
import time

from reef._foundation import canonical, digest
from reef.brains import BackendCall, BrainsAdapter, ReefAgentBackend
from .accounts import identifier
from .routes import direct_route, matches_grant, subscription_route


# A resume worker can be lost before it updates the original paused binding.
RECOVERABLE_STATES = frozenset({"unknown", "held", "auth_required", "waiting_permission"})


def _reject(reason):
    return {"status": "rejected", "reason": reason, "result": None}


def _foreground_claim(grant):
    return (grant is not None and grant.get("foreground") is True and not grant.get("service_resume")
            and grant["operation_id"] == grant["turn_id"] and grant["stop_state"] == "none")


def check(service, member_id, target_operation_id):
    """Read only original local evidence. No provider call, resume or key check."""
    return _service_review(service, member_id, target_operation_id, repair=False)


def _service_review(service, member_id, original, *, repair):
    core = service.core
    if member_id in service._active or member_id in service._controls:
        return _reject("member_busy")
    with service._database() as db:
        pending = db.execute("SELECT operation_id,outcome FROM receipts WHERE member_id=? "
                             "AND action='model_recovery_fence' AND state='unknown' LIMIT 1",
                             (member_id,)).fetchone()
    if pending:
        review = json.loads(pending["outcome"])["pending_fence"]
        if not isinstance(review, dict) or review.get("target_operation_id") != original:
            return _reject("target_activity_changed")
        return {"status": "unknown", "reason": "model_recovery_pending", "result": {
            "member_id": member_id, "target_operation_id": original, "operation_id": pending["operation_id"]}}
    grant = core._resources.owner(member_id)
    if not grant or grant["operation_id"] != original or grant["turn_id"] != original:
        return _reject("target_activity_changed")
    if (grant["worker"] or grant["state"] != "unknown"
            or repair and grant["stop_state"] != "none"
            or grant.get("request_kind") not in {"human", "autonomous"}):
        return _reject("model_recovery_unavailable")
    current = core.brain(member_id, "read")
    brain = (current.get("result") or {}).get("brain") or {}
    if current["status"] != "known" or brain.get("turn_id") != original:
        return _reject("original_turn_unavailable")
    receipt = service._activity_receipts([original]).get(original)
    resume = grant.get("service_resume")
    if resume and grant.get("foreground") and receipt is None:
        # A direct foreground submission has no service run receipt. The
        # service owns only the exact resume pinned when it claimed the turn.
        with service._database() as db:
            row = db.execute("SELECT * FROM receipts WHERE operation_id=? AND action='resume'", (resume,)).fetchone()
        receipt = service._view(row) if row else None
    if resume and (not receipt or receipt["operation_id"] != resume):
        return _reject("original_turn_unavailable")
    # An explicit foreground claim predates the service. A missing service
    # receipt by itself never authorizes recovery of a service-owned worker.
    foreground = _foreground_claim(grant) and receipt is None
    if not foreground and not matches_receipt(receipt, member_id, original, brain["generation"]):
        return _reject("original_turn_unavailable")
    cause = grant.get("reason") if foreground else receipt["outcome"].get("reason")
    lost = (cause == "service_execution_interrupted"
            and grant.get("execution_id") not in {None, core._activity_instance})
    unreported = cause == "backend_outcome_unavailable" and brain.get("reason") == cause
    if repair and (lost or unreported):
        if _recover_worker(core, member_id, brain, grant, receipt):
            return check(service, member_id, original)
    if brain.get("state") != "unknown":
        return _reject("original_turn_unavailable")
    checked = _review(core, member_id, original, brain, grant, receipt)
    if checked["status"] == "known":
        review = checked["result"]
        counts = core._resources.dispatch_counts(original)
        review.update(request_kind=grant["request_kind"], reason=grant["reason"],
                      model_requests=sum(c["total"] for c in counts if c["kind"] in {"model", "compaction"}))
        source = original if foreground else receipt["operation_id"]
        review["confirmation"] = digest([core.profile["profile_id"], source, grant, counts, review])
    return checked


def _recover_worker(core, member, brain, grant, receipt):
    """Only a lost execution under exclusive ownership can leave a pending send."""
    if not core._execution.owned:
        return False
    original = brain["turn_id"]
    connection = matched_connection(core, member, brain, grant, receipt)
    if connection is None:
        return False
    recorded = _inference(core, member, brain, connection, allow_active=True)
    if not recorded:
        return False
    resume = recorded.get("resume_id")
    if resume is not None:
        identifier(resume)
    if receipt and (resume or original) != receipt["operation_id"]:
        return False
    effect = core._resources.uncertain_inference(original, allow_active=True) if grant else recorded
    if not effect or any(effect[field] != recorded[field] for field in ("dispatch_id", "kind")):
        return False
    with core._brain_sessions_lock:
        if member in core._brain_sessions:
            return False
        manager, _, _ = core._make_brain_session(member, {"result": {"brain": brain}})
        try:
            return manager.recover_inference(core.context, member, original, brain["generation"], effect,
                                             resume_id=resume)
        finally:
            manager.close()


def matches_receipt(receipt, member, original, generation):
    if (not receipt or receipt["member_id"] != member or receipt["state"] != "unknown"
            or not isinstance(receipt["outcome"], dict)):
        return False
    outcome = receipt["outcome"]
    if receipt["action"] == "resume":
        if outcome.get("target_operation_id") != original:
            return False
    elif receipt["action"] != "run" or receipt["operation_id"] != original:
        return False
    required = {"turn_id": original, "generation": generation,
                "brain_state": "unknown", "operation_state": "unknown"}
    # A process loss can leave only the original submission and binding.
    # Accept that exact interrupted shape, never contradictory evidence.
    if outcome.get("status") == "unknown" and outcome.get("reason") == "service_execution_interrupted":
        return (not {"turn_id", "brain_state", "operation_state"} & outcome.keys()
                and type(outcome.get("generation", generation)) is int
                and outcome.get("generation", generation) == generation)
    return (outcome.get("status") in {"known", "unknown"} and type(outcome.get("generation")) is int
            and all(outcome.get(key) == value for key, value in required.items()))


def matched_connection(core, member, brain, grant, receipt):
    route = core._route(member, brain)
    if not route:
        return None
    connection = core._brain_connection(route["connection_id"])
    if brain.get("connection") != connection.public():
        return None
    if grant is None:
        # A standalone direct turn has no resource journal or service receipt.
        if not direct_route(connection) or core._resources.lookup(brain["turn_id"]).get("reason") != "operation_unknown":
            return None
    else:
        binding = core.member_account(member) if subscription_route(connection) else None
        if (not matches_grant(connection, grant, binding)
                or grant.get("generation", brain["generation"]) != brain["generation"]
                or receipt is not None and (
                    receipt["outcome"].get("account_binding") != binding
                    or receipt["outcome"].get("execution_id", grant.get("execution_id")) != grant.get("execution_id")
                    or grant.get("execution_operation_id", receipt["operation_id"]) != receipt["operation_id"]
                    or receipt["outcome"].get("demand_hash", grant.get("demand_hash")) != grant.get("demand_hash"))):
            return None
    return connection


def _inference(core, member, brain, connection, *, allow_active=False):
    original = brain["turn_id"]
    call = BackendCall(connection, member, brain["generation"], brain.get("session_id"), original,
                       original, context=core.context, original_operation_id=original)
    return ReefAgentBackend.interrupted_inference(core.root / "harness", call, allow_active=allow_active)


def _review(core, member_id, original, brain, grant, receipt=None):
    """Bind the current generation to the original brain, dispatch and (if any) local claim."""
    lookup = core.brain(member_id, "lookup", operation_id=original)
    recorded = lookup.get("result") or {}
    previous = recorded.get("brain") or {}
    if (lookup["status"] != "known" or recorded.get("operation_state") != "unknown"
            or previous.get("state") != "unknown" or previous.get("turn_id") != original
            or previous.get("member_id") != member_id or previous.get("connection") != brain.get("connection")
            or (previous.get("generation") != brain.get("generation") and brain.get("state") != "bound")):
        return _reject("original_turn_unavailable")
    connection = matched_connection(core, member_id, previous, grant, receipt)
    if connection is None:
        return _reject("model_recovery_unavailable")
    effect = _inference(core, member_id, previous, connection)
    if not effect or grant and effect != core._resources.uncertain_inference(original):
        return _reject("effects_unresolved")
    review = {"member_id": member_id, "target_operation_id": original,
              "provider": connection.provider, "model": connection.model, "connection_id": connection.connection_id,
              "generation": previous["generation"], "dispatch_id": effect["dispatch_id"], "kind": effect["kind"]}
    if subscription_route(connection):
        review["subscription"] = core._resources.subscription_owner(grant)
    return {"status": "known", "result": review, "reason": None}


def _confirmed(review, rotation):
    result = rotation.get("result") or {}
    current, previous = result.get("brain") or {}, result.get("previous_brain") or {}
    original = review["target_operation_id"]
    return (rotation["status"] == "known" and result.get("operation_state") == "completed"
            and (result.get("previous_operation") or {}).get("operation_id") == original
            and previous.get("turn_id") == original and previous.get("state") == "unknown"
            and previous.get("generation") == review["generation"]
            and current.get("generation") == review["generation"] + 1
            and current.get("connection") == previous.get("connection")
            and all(brain.get("member_id") == review["member_id"] and
                    (brain.get("connection") or {}).get("connection_id") == review["connection_id"]
                    for brain in (current, previous)))


def recover_foreground_worker(core, member, operation, objective):
    """Borrow the exclusive service lock only when an earlier foreground execution looks lost."""
    try:
        identifier(member)
        identifier(operation)
        observed = core._read_brain(member)
        brain = (observed.get("result") or {}).get("brain") or {}
        if brain.get("state") not in RECOVERABLE_STATES or brain.get("turn_id") == operation:
            return
        BrainsAdapter.commands["submit"].validate({"member_id": member, "generation": 1, "prompt": objective})
        with nullcontext() if core._execution.owned else core.execution_owner():
            if core._decisions.blocks_admission(member) or core._resources.lookup(operation).get("reason") != "operation_unknown":
                return
            current = core._read_brain(member)
            if current["status"] == "known" and current["result"]["brain"] == brain:
                prepare_foreground(core, member, operation, brain, core._resources.owner(member))
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        # A live foreground process can hold a shared lock. Normal admission
        # still checks the previous owner's evidence and cannot replace it.
        return


def prepare_foreground(core, member, operation, brain, grant):
    """Only a fresh independent run can retire an interrupted foreground session."""
    if core._chat_service and not core._chat_service._auto_isolate_models:
        return False
    try:
        return _isolate_foreground(core, member, operation, brain, grant)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return False


def _isolate_foreground(core, member, operation, brain, grant):
    if grant is None:
        original = brain.get("turn_id")
    elif _foreground_claim(grant) and grant["state"] in {"active", "unknown"}:
        original = grant["operation_id"]
    else:
        return False
    if (not original or operation == original or core._resources.host_frozen()
            or core.brain(member, "lookup", operation_id=operation).get("reason") != "operation_not_found"):
        return False
    if (brain["state"] in RECOVERABLE_STATES and brain["turn_id"] == original
            and _recover_worker(core, member, brain, grant, None)):
        brain = core._read_brain(member)["result"]["brain"]
        if grant:
            grant = core._resources.finish(original, "unknown", worker_quiescent=True,
                                           reason="activity_execution_interrupted")["result"]
    if grant and (grant["worker"] or grant["state"] != "unknown"):
        return False
    return _finish_foreground(core, member, original, brain, grant)


def _recover_foreground_release(core, member, original):
    """Only look up a prior foreground rotation after the binding has already changed."""
    grant = core._resources.owner(member)
    if (not _foreground_claim(grant) or grant["operation_id"] != original
            or grant["worker"] or grant["state"] != "unknown"):
        return False
    observed = core._read_brain(member)
    brain = (observed.get("result") or {}).get("brain") or {}
    return (observed["status"] == "known" and brain.get("state") == "bound"
            and _finish_foreground(core, member, original, brain, grant))


def _finish_foreground(core, member, original, brain, grant):
    checked = _review(core, member, original, brain, grant)
    if checked["status"] != "known":
        return False
    review = dict(checked["result"], automatic=True)
    # The same auditable ID repairs a lost local commit from a prior invocation.
    # A manual rotation or a newer turn cannot release this claim.
    op = digest([core.profile["profile_id"], "foreground_isolation", review])[:32]
    if (brain["state"] == "unknown" and brain["turn_id"] == original
            and brain["generation"] == review["generation"]):
        rotated = core.rotate_model(member, review["connection_id"], review["generation"], op)
    elif grant and brain["state"] == "bound" and brain["generation"] == review["generation"] + 1:
        rotated = core.brain(member, "lookup", operation_id=op)
    else:
        return False
    return _confirmed(review, rotated) and (grant is None or core._resources.close_fenced_inference(review, op))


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
    original = review["target_operation_id"]
    if rotation["status"] == "rejected" or rotation.get("reason") == "operation_not_found":
        reason = rotation.get("reason") if rotation["status"] == "rejected" else "model_rotation_not_applied"
        state, outcome = "refused", {"status": "rejected", "reason": reason}
    elif _confirmed(review, rotation) and service.core._resources.close_fenced_inference(review, op):
        service._finish_model_isolation(member, original)
        state, outcome = "settled", {"status": "known", "target_operation_id": original,
            "operation_state": "isolated", "generation": review["generation"] + 1}
        if review.get("automatic"):
            outcome["automatic"] = True
    else:
        return _record(service, row)
    with service._database() as db:
        service._update(db, op, member, state, outcome)
        completed = db.execute("SELECT * FROM receipts WHERE operation_id=?", (op,)).fetchone()
    service._recovery.resolved(member, original, retry=bool(
        review.get("automatic") and rotation.get("reason") in {
            "operation_not_found", "runtime_fence_unavailable", "runtime_not_quiescent"}))
    return _record(service, completed)


def reconcile(service, pending=None):
    """Repair a lost acknowledgement from a prior rotation. Never initiate a rotation here."""
    rows = [pending]
    if pending is None:
        with service._database() as db:
            rows = db.execute("SELECT * FROM receipts WHERE action='model_recovery_fence' "
                              "AND state='unknown'").fetchall()
    for row in rows:
        try:
            review = json.loads(row["outcome"])["pending_fence"]
            if not isinstance(review, dict):
                continue
            if review.get("automatic"):
                service._recovery.track(review, row["operation_id"])
            rotation = service.core.brain(row["member_id"], "lookup", operation_id=row["operation_id"])
            # A denied lookup tells us nothing about a previously attempted rotation.
            if rotation["status"] != "rejected":
                _resolve(service, row, rotation)
        except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
            # Missing custody evidence must not bring down the service or unlock the member.
            continue


@dataclass
class _Repair:
    control: str | None = None
    receipt: tuple[str, dict] | None = None
    attempts: int = 0
    due: float = 0
    delay: int = 1

    def defer(self):
        self.due = time.monotonic() + self.delay
        self.delay = min(60, 2 * self.delay)


class AutomaticRecovery:
    """Own outstanding local repairs under the service lock. Never enqueue model work."""

    def __init__(self, service):
        self.service = service
        self._pending = {}

    def pending(self, member):
        """A resume cannot take over an unconfirmed local handoff."""
        return any(target == member for target, _ in self._pending)

    def lost_receipt(self, member, original, op, summary):
        # Keep only the same redacted summary that was meant for this row.
        if self.service._auto_isolate_models and not self.service._closing:
            repair = self._pending.setdefault((member, original), _Repair())
            repair.receipt = op, summary
            repair.defer()

    def _restore_receipt(self, member, original, repair):
        op, summary = repair.receipt
        expected = {key: summary[key] for key in ("target_operation_id", "account_binding", "execution_id",
                                                   "generation", "demand_hash") if key in summary}
        with self.service._database() as db:
            row = db.execute("SELECT * FROM receipts WHERE operation_id=?", (op,)).fetchone()
            if (row and row["state"] == "running" and row["member_id"] == member
                    and row["action"] == ("run" if op == original else "resume")
                    and self.service._view(row)["outcome"] == expected):
                self.service._update(db, op, member, "unknown", summary)
        repair.receipt = None

    def track(self, review, op):
        key = review["member_id"], review["target_operation_id"]
        self._pending.setdefault(key, _Repair()).control = op

    def resolved(self, member, original, *, retry=False):
        # A fresh intent requires proof that the preceding rotation did not happen.
        key = member, original
        repair = self._pending.pop(key, None)
        if retry and self.service._auto_isolate_models and repair and repair.attempts < 4:
            repair.control = None
            repair.attempts += 1
            repair.due = time.monotonic() + 2 ** (repair.attempts - 1)
            repair.delay = 1
            self._pending[key] = repair

    def repair_next(self):
        """Limit each maintenance pass to one local control or one fresh evidence check."""
        if self.service._closing or not self._pending:
            return
        key = next(iter(self._pending))
        repair = self._pending.pop(key)
        self._pending[key] = repair
        if time.monotonic() < repair.due:
            return
        if repair.control is None:
            self.isolate_if_safe(*key)
            return
        repair.defer()
        with self.service._database() as db:
            row = db.execute("SELECT * FROM receipts WHERE operation_id=? AND action='model_recovery_fence' "
                             "AND state='unknown'", (repair.control,)).fetchone()
        if row is None:
            self._pending.pop(key)
        else:
            reconcile(self.service, row)

    def isolate_if_safe(self, member, original):
        """After local execution, return whether recovery owns the turn or has finished."""
        service = self.service
        if service._closing:
            return False
        key = member, original
        repair = self._pending.get(key)
        if not service._auto_isolate_models and service._opened and not repair:
            return False
        if repair and (repair.control or time.monotonic() < repair.due):
            return True
        try:
            if repair and repair.receipt:
                self._restore_receipt(member, original, repair)
            checked = _service_review(service, member, original, repair=True)
            if (checked.get("reason") == "original_turn_unavailable"
                    and _recover_foreground_release(service.core, member, original)):
                service._finish_model_isolation(member, original)
                self._pending.pop(key, None)
                return True
            # Manual mode still reconciles a dead worker at startup. Only
            # a separately confirmed operator command may rotate its session.
            if checked["status"] != "known" or not service._auto_isolate_models:
                self._pending.pop(key, None)
                return False
            review = dict(checked["result"], automatic=True)
            op = service.core._resources.fresh_id()
            result = _isolate(service, review, op, digest(["automatic", review["confirmation"], op]))
            return result["status"] == "known" or key in self._pending
        except (OSError, sqlite3.Error):
            # Storage may be temporarily unavailable or a client may outlive
            # its host. Keep checking local evidence with capped backoff.
            self._pending.setdefault(key, _Repair()).defer()
        except (ValueError, KeyError, TypeError, AttributeError):
            if key in self._pending and not self._pending[key].control:
                self._pending.pop(key)
        return key in self._pending


def fence(service, arguments):
    """An exact human confirmation authorizes a new generation, never a replacement request."""
    if service._closing:
        return _reject("service_stopping")
    op, member = arguments["operation_id"], arguments["member_id"]
    action = "model_recovery_fence"
    fingerprint = digest([action, arguments])
    with service._database() as db:
        prior = db.execute("SELECT * FROM receipt_history WHERE operation_id=?", (op,)).fetchone()
    if prior:
        return _record(service, prior) if prior["request_hash"] == fingerprint else _reject("operation_conflict")
    checked = check(service, member, arguments["target_operation_id"])
    if checked["status"] != "known":
        return _reject(checked["reason"])
    review = checked["result"]
    if review["confirmation"] != arguments["confirmation"]:
        return _reject("model_recovery_changed")
    return _isolate(service, review, op, fingerprint)


def _isolate(service, review, op, fingerprint):
    member, action = review["member_id"], "model_recovery_fence"
    # Journal intent before the separate brain and resource commits. Use the
    # same original ID on both sides of the service / brain handoff.
    now = time.time_ns()
    with service._database() as db:
        db.execute("INSERT INTO receipts VALUES (?,?,?,?,?,?,?,?)",
                   (op, fingerprint, action, member, "unknown", now, now,
                    canonical({"status": "unknown", "pending_fence": review})))
        row = db.execute("SELECT * FROM receipts WHERE operation_id=?", (op,)).fetchone()
    if review.get("automatic"):
        service._recovery.track(review, op)
    rotated = service.core.rotate_model(member, review["connection_id"], review["generation"], op)
    return _resolve(service, row, rotated)
