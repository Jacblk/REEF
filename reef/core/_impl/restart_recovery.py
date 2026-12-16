"""One startup judgment per interrupted activity. Never submit a replacement."""

import time

from reef._foundation import digest
from .decision import consult


def evidence(service, member, original):
    """Bind the choice to the exact live owner and brain, exposing counts only."""
    core = service.core
    grant = core._resources.owner(member)
    if (not grant or grant["operation_id"] != original or grant["state"] != "unknown"
            or grant.get("turn_id") not in {original, None} or grant["worker"]):
        return None, "original_turn_unavailable"
    if grant["stop_state"] != "none":
        return None, "activity_stopped"
    if core._resources.host_frozen():
        return None, "host_exhaustion_admission_frozen"
    if core.humans.activity_paused(member):
        return None, "human_suspended"
    if not core._member_available(member) or core._decisions.blocks_admission(member):
        return None, "member_execution_held"
    private = core.inspect_private_state(member)
    if (private["status"] != "known" or private["result"]["loss_detected"]
            or not private["result"]["continuation_permitted"] or private["result"]["recovery_pending"]):
        return None, "private_state_unavailable"
    read = core.brain(member, "read")
    brain = (read.get("result") or {}).get("brain") or {}
    if read["status"] != "known" or brain.get("turn_id") != original:
        return None, "target_activity_changed"
    lookup = core.brain(member, "lookup", operation_id=original)
    recorded = (lookup.get("result") or {}).get("brain") or {}
    if (lookup["status"] != "known" or recorded.get("turn_id") != original
            or recorded.get("generation") != brain["generation"]):
        return None, "original_turn_unavailable"
    unresolved = {"model": 0, "compaction": 0, "tool": 0}
    effects = core._resources.dispatch_counts(original)
    if grant.get("turn_id") is None and (effects or not grant.get("execution_id")):
        return None, "original_turn_unavailable"
    for item in effects:
        if item["state"] != "settled":
            unresolved[item["kind"]] += item["total"]
    projection = {"request_kind": grant["request_kind"], "outcome": "unknown",
                  "brain_state": brain["state"], "unresolved_effects": unresolved}
    ready = (service._auto_isolate_models and brain["state"] in {"unknown", "running"}
             and (not unresolved["model"] and not unresolved["compaction"]
                  or service._pauses.recorded_result(grant, brain)))
    revision = digest([grant, brain["generation"], brain["state"], effects, ready])
    return (projection, revision, ready), None


class StartupReview:
    """One bounded busy window across all interrupted turns at this startup."""

    def __init__(self, model, stop, snapshot):
        self.model, self.stop, self.snapshot = model, stop, snapshot
        self.deadline = None

    def decide(self, member, original):
        model = self.model
        snapshot, reason = self.snapshot(member, original)
        if snapshot is None:
            return {"state": "blocked", "reason": reason}, None
        projection, revision, ready = snapshot
        if ready:
            # Resume first looks up any dispatched tool by its original reference.
            # The grant prevents new work until all outstanding effects settle.
            return None, revision
        if model is None:
            return {"state": "abstained", "reason": "decision_model_not_configured"}, None
        candidates = [
            {"id": "resume", "description": "Resume the original activity from its journal. "
             "Check outstanding effects without repeating any dispatched action."},
            {"id": "leave_pending", "description": "Leave the original activity pending. "
             "Retain its commitments without deciding what the member should do next."},
        ]

        def ask(facts):
            return consult(model, facts, candidates, purpose="resume_interrupted_activity",
                           snapshot_revision=revision, policy_revision="original-activity-v1")

        result = ask(projection)
        if result.get("accepted") is False and callable(getattr(model, "wait_until_idle", None)):
            if self.deadline is None:
                self.deadline = time.monotonic() + model.timeout_seconds
            reason = model.wait_until_idle(deadline=self.deadline, stop=self.stop)
            if reason is not None:
                return {"state": "abstained", "reason": reason}, None
            fresh, reason = self.snapshot(member, original)
            if fresh is None or fresh[1] != revision or self.stop.is_set():
                return {"state": "blocked", "reason": reason or "recovery_evidence_changed"}, None
            if time.monotonic() >= self.deadline:
                return {"state": "abstained", "reason": "local_service_busy"}, None
            result = ask(fresh[0])
        if result["candidate_id"] != "resume":
            state = "declined" if result["status"] == "selected" else "abstained"
            return {"state": state, "reason": result["reason"]}, None
        return None, revision
