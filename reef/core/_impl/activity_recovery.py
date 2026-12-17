"""Continue unsent steps and reconcile lost acknowledgements on their original turns."""

from dataclasses import dataclass
import sqlite3
import threading
import time

from reef.brains import BackendCall, ReefAgentBackend
from . import model_recovery
from .control_storage import headroom


# A matching reason alone is never proof of non-delivery.
_TRANSIENT = frozenset({
    "codex_cli_check_failed", "codex_cli_unavailable", "codex_identity_unavailable",
    "coding_cli_unavailable", "copilot_adapter_unavailable",
    "model_connection_unavailable", "model_first_response_timeout",
})


def admission_delay(service, member):
    """Temporary barriers to a recovery worker. Recheck before submitting a control."""
    core = service.core
    if core._resources.host_frozen():
        return "host_exhaustion_admission_frozen"
    if core.humans.activity_paused(member):
        return "human_suspended"
    if core._decisions.blocks_admission(member):
        return "member_execution_held"
    if headroom(service._path)["admission_closed"]:
        return "service_receipt_capacity_unavailable"
    return core._resources.standalone_reason()


@dataclass
class _Pause:
    original: str
    state: str
    reason: str
    attempt: int
    due_ns: int
    delay: int
    refresh: threading.Event | None = None

    def ready(self, now):
        return self.due_ns <= now or self.refresh is not None and self.refresh.is_set()

    def defer(self):
        self.refresh = None
        self.delay = min(self.delay * 2, 300)
        self.due_ns = time.time_ns() + self.delay * 1_000_000_000


class PausedActivities:
    """One pending retry per member. Only the service scheduler consumes these."""

    def __init__(self, service):
        self.service = service
        self.pending = {}

    def forget(self, member, original):
        pause = self.pending.get(member)
        if pause and pause.original == original:
            del self.pending[member]

    def restore_pause(self, grant, command):
        """Exclusive startup recovery of an admitted control with no brain receipt."""
        member, original = grant["member_id"], grant["operation_id"]
        core = self.service.core
        try:
            control = core.brain(member, "lookup", operation_id=command)
            if control["status"] != "unknown" or control.get("reason") != "operation_not_found":
                return None
            previous = core.brain(member, "lookup", operation_id=original)
            outcome = previous.get("result") or {}
            brain = outcome.get("brain") or {}
            if (previous["status"] != "known" or outcome.get("operation_state") != "held"
                    or brain.get("turn_id") != original or brain.get("member_id") != member
                    or brain.get("state") != "held" or brain.get("reason") not in _TRANSIENT):
                return None
            current = core.brain(member, "read")
            if current["status"] != "known" or (current.get("result") or {}).get("brain") != brain:
                return None
            return core._resources.restore_unused_resume(original, command, brain["reason"])
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError):
            return None

    def watch(self, grant):
        """Schedule a check from receipt metadata. Never read a turn journal under the service lock."""
        member, original = grant["member_id"], grant["operation_id"]
        self.forget(member, original)
        unsent = grant["state"] == "held" and grant.get("reason") in _TRANSIENT
        lookup = grant["state"] == "unknown" and grant.get("reason") in {
            "tool_outcome_unknown", "backend_outcome_unavailable"}
        if (not self.service._auto_isolate_models or not (unsent or lookup) or grant["worker"]
                or grant["stop_state"] != "none" or grant["turn_id"] != original):
            return
        # The durable grant is the watch intent, including across restart.
        # Keep one provisional timer until the receipt can be read. It never
        # authorizes a resume by itself or advances the saved retry count.
        self.pending[member] = _Pause(original, grant["state"], grant["reason"], 0,
                                      time.time_ns() + 2_000_000_000, 2)
        try:
            receipt = self._receipt(grant, verify_step=False)
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError):
            return
        self._schedule(grant, receipt)

    def _schedule(self, grant, receipt):
        member, original = grant["member_id"], grant["operation_id"]
        previous = receipt["outcome"].get("recovery_attempt", 0) if receipt else None
        if type(previous) is not int or previous < 0:
            self.forget(member, original)
            return
        delay = min(2 ** min(9, previous + 1), 300)
        due_ns = min(time.time_ns(), receipt["updated_at_ns"]) + delay * 1_000_000_000
        self.pending[member] = _Pause(original, grant["state"], grant["reason"], previous + 1, due_ns, delay)

    def status(self, member):
        pause = self.pending.get(member)
        if pause:
            return {"operation_id": pause.original, "attempt": max(1, pause.attempt),
                    "next_check_ns": pause.due_ns}
        startup = self.service._restart_recovery.get(member)
        if startup and startup["state"] == "pending" and startup.get("next_check_ns"):
            return {"operation_id": startup["operation_id"], "attempt": 1,
                    "next_check_ns": startup["next_check_ns"]}
        return None

    def _verified_step(self, grant, brain, receipt, connection, **evidence):
        core = self.service.core
        original = grant["operation_id"]
        call = BackendCall(connection, grant["member_id"], brain["generation"], brain.get("session_id"),
                           original, receipt["operation_id"], context=core.context, original_operation_id=original)
        return ReefAgentBackend.resumable_inference(core.root / "harness", call, **evidence)

    def recorded_result(self, grant, brain, receipt=None, *, verify_step=True):
        """A response can be durable even when its dispatch acknowledgement was lost."""
        core = self.service.core
        member, original = grant["member_id"], grant["operation_id"]
        effect = core._resources.uncertain_inference(original, allow_active=True)
        if not effect or effect["state"] != "active":
            return False
        if receipt is None:
            receipt = self.service._activity_receipts([original]).get(original)
        if (not model_recovery.matches_receipt(receipt, member, original, brain["generation"])
                or receipt["operation_id"] != grant.get("service_resume", original)):
            return False
        connection = model_recovery.matched_connection(core, member, brain, grant, receipt)
        if not connection:
            return False
        return not verify_step or self._verified_step(grant, brain, receipt, connection, effect=effect)

    def _receipt(self, grant, *, verify_step):
        core = self.service.core
        member, original = grant["member_id"], grant["operation_id"]
        receipt = self.service._activity_receipts([original]).get(original)
        state = grant["state"]
        if (not receipt or receipt["member_id"] != member
                or receipt["operation_id"] != grant.get("service_resume", original)):
            return None
        result = receipt["outcome"]
        observed = core.brain(member, "read")
        brain = (observed.get("result") or {}).get("brain") or {}
        if (observed["status"] != "known" or brain.get("state") != state
                or brain.get("turn_id") != original or brain.get("reason") != grant["reason"]):
            return None
        if state == "unknown" and grant["reason"] == "backend_outcome_unavailable":
            return receipt if self.recorded_result(grant, brain, receipt, verify_step=verify_step) else None
        if (state == "held" and receipt["state"] == "unknown" and result.get("status") == "unknown"
                and result.get("reason") == "service_execution_interrupted"):
            # The process can exit between the durable pause and the service reply.
            # Require the original operation to independently confirm the same pause.
            lookup = core.brain(member, "lookup", operation_id=original)
            saved = lookup.get("result") or {}
            if (lookup["status"] != "known" or saved.get("operation_state") != state
                    or saved.get("brain") != brain):
                return None
        elif (receipt["state"] != ("unknown" if state == "unknown" else "settled")
                or result.get("status") != "known" or result.get("operation_state") != state
                or result.get("turn_id") != original or result.get("reason") != grant["reason"]
                or result.get("generation") != brain.get("generation")):
            return None
        connection = model_recovery.matched_connection(core, member, brain, grant, receipt)
        if not connection:
            return None
        outstanding = [row for row in core._resources.dispatch_counts(original) if row["state"] != "settled"]
        if state == "unknown":
            # The harness looks up this reference before it can run another step.
            return receipt if outstanding == [{"kind": "tool", "state": "unknown", "total": 1}] else None
        if outstanding or not core.request_policy(connection.connection_id)["max_retries"]:
            return None
        if not verify_step or self._verified_step(grant, brain, receipt, connection, reason=grant["reason"]):
            return receipt
        return None

    def poll(self):
        service = self.service
        core = service.core
        with service._lock:
            if service._closing:
                return
            now = time.time_ns()
            member = next((m for m, p in self.pending.items() if p.ready(now)
                           and m not in service._active and m not in service._controls), None)
            if member is None:
                return
            pause = self.pending.pop(member)
            self.pending[member] = pause
            pause.defer()
        try:
            grant = core._resources.owner(member)
            if (not grant or grant["operation_id"] != pause.original or grant["turn_id"] != pause.original
                    or grant["stop_state"] != "none" or grant["worker"]
                    or grant["state"] != pause.state
                    or grant["reason"] != pause.reason):
                with service._lock:
                    if self.pending.get(member) is pause:
                        del self.pending[member]
                return
            receipt = self._receipt(grant, verify_step=True)
            if not receipt or not pause.attempt:
                with service._lock:
                    if self.pending.get(member) is pause:
                        self._schedule(grant, receipt)
                return
            if admission_delay(service, member) or not core._member_available(member):
                return
            private = core.inspect_private_state(member)
            if (private["status"] != "known" or private["result"]["loss_detected"]
                    or not private["result"]["continuation_permitted"] or private["result"]["recovery_pending"]):
                return
            if pause.state == "held" and grant.get("admission") != "api_key":
                evidence = core._resources.observation(grant["account_ref"], grant["route_id"])
                issue = core._resources.provider_reason(evidence)
                if issue:
                    if (issue in {"provider_availability_unknown", "provider_observation_expired", "authorization_unknown"}
                            and evidence and evidence.get("source") == "codex_cli"):
                        # Eligibility can advance one recheck, never grant
                        # permission to bypass the original admission checks.
                        refresh = service._subscriptions.request_refresh(grant["route_id"])
                        with service._lock:
                            if self.pending.get(member) is pause:
                                pause.refresh = refresh
                    return
            with service._lock:
                if (self.pending.get(member) is not pause or service._closing or service._autonomy_stop.is_set()
                        or member in service._controls or member in service._active
                        or core._resources.owner(member) != grant):
                    return
                service._submit("resume", {"member_id": member, "operation_id": core._resources.fresh_id()},
                                expected_target=pause.original, recovery_attempt=pause.attempt)
        except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError):
            # Keep the existing pause when the current evidence is unavailable.
            return
