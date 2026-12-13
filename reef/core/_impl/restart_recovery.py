"""One startup judgment per interrupted activity. Never submit a replacement."""

from reef._foundation import digest
from .decision import consult


def evidence(core, member, original):
    """Bind the choice to the exact live owner and brain, exposing counts only."""
    grant = core._resources.owner(member)
    if (not grant or grant["operation_id"] != original or grant["state"] != "unknown"
            or grant.get("turn_id") not in {original, None} or grant["worker"]):
        return None, "original_turn_unavailable"
    if grant["stop_state"] != "none":
        return None, "activity_stopped"
    if core._resources.host_frozen():
        return None, "host_exhaustion_admission_frozen"
    if not core._member_available(member) or core._decisions.blocks_admission(member):
        return None, "member_execution_held"
    private = core.inspect_private_state(member)
    if private["status"] != "known" or private["result"]["loss_detected"]:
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
    revision = digest([grant, brain["generation"], brain["state"], effects])
    return (projection, revision), None


def decide(core, member, original):
    if core._decision_model is None:
        return {"state": "abstained", "reason": "decision_model_not_configured"}, None
    snapshot, reason = evidence(core, member, original)
    if snapshot is None:
        return {"state": "blocked", "reason": reason}, None
    projection, revision = snapshot
    candidates = [
        {"id": "resume", "description": "Resume the original activity from its journal. "
         "Check outstanding effects without repeating any dispatched action."},
        {"id": "leave_pending", "description": "Leave the original activity pending. "
         "Retain its commitments without deciding what the member should do next."},
    ]
    result = consult(core._decision_model, projection, candidates,
                     purpose="resume_interrupted_activity", snapshot_revision=revision,
                     policy_revision="original-activity-v1")
    if result["candidate_id"] != "resume":
        state = "declined" if result["status"] == "selected" else "abstained"
        return {"state": state, "reason": result["reason"]}, None
    return None, revision
