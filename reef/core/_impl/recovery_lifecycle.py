"""Allowlisted governance facts in a restricted v4 checkpoint.

Keep the registry's original identity distinct from service admission. This
metadata can explain a refusal, but cannot authorize new access or execution.
"""

import json

from reef._foundation import recovery_rows
from .accounts import identifier


# Each projection names its columns explicitly. In particular, a decision's
# reason, intent, reviewer note, login and notification content stay on the host.
HUMANS = {
    "humans": ("human_id,role,state,suspended,access_revision,created_at_ns,departed_at_ns", "human_id"),
    "member_creators": ("member_id,creator_human_id,created_at_ns", "member_id"),
    "human_operations": ("operation_id,actor_human_id,action,fingerprint,created_at_ns", "operation_id"),
    "departure_jobs": ("human_id,operation_id,initiated_by,phase,started_at_ns,updated_at_ns", "human_id"),
    "departure_member_tasks": ("human_id,member_id,state,verified,updated_at_ns", "human_id,member_id"),
}
LIFECYCLE = {
    "birth_requests": ("request_id,state,member_id,submitted_at_ns,queued_at_ns,ready_since_ns,"
                       "reminder_sent_at_ns,clock_stopped_at_ns,approved_at_ns,committed_at_ns,"
                       "terminal_at_ns,delivery_uncertain", "request_id"),
    "birth_operations": ("operation_id,request_id,fingerprint,settled", "operation_id"),
    "operations": ("operation_id,fingerprint", "operation_id"),
    "controls": ("operation_id,member_id,kind,actor_kind,requester_member_id,scope,effective_scope,"
                 "expires_at_ns,effective,resolution", "operation_id"),
    "terminations": ("member_id,stage,initiator_human_id,stage_a_at_ns,ready_since_ns,reminder_sent_at_ns,"
                     "clock_stopped_at_ns,withdrawn_at_ns,delivery_uncertain", "member_id"),
    "lifecycle_events": ("sequence,member_id,operation_id,kind,outcome,at_ns", "sequence"),
    "deletions": ("member_id,scope,state", "member_id,scope"),
    "work": ("operation_id,member_id", "operation_id"),
    "member_revisions": ("member_id,revision", "member_id"),
    "governance_events": ("sequence,operation_id,action,at_ns", "sequence"),
    "state_loss_disclosures": ("sequence,event_id,member_id,detected_at_ns", "sequence"),
    "state_loss_intent": ("record", "singleton"),
}
COVERAGE = {
    "execution": "forbidden",
    "included": ["registry_identity", "human_roles_and_access_revisions", "creator_links", "departure_tasks",
                 "public_route_owners_and_defaults", "member_routes", "lifecycle_events", "controls_and_expiry",
                 "termination_stage", "deletion_states", "state_loss_disclosures", "state_loss_intent_ids",
                 "retained_obligations", "operation_ids_and_fingerprints"],
    "omitted": ["linux_logins", "private_notes", "notification_content", "decision_payloads", "credentials",
                "private_state_baselines", "working_disks", "proof_of_physical_erasure"],
    "required_before_execution": ["independent_current_rights", "original_owner_fence", "complete_identity_and_custody",
                                  "lifecycle_and_deletion_review", "compatible_verified_disks_and_private_state",
                                  "current_provider_authority", "reconciled_original_effects"],
}


def collect(db, tables, emit):
    """Represent a never-created table separately from a verified empty one."""
    present = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    missing = sorted(tables.keys() - present)
    result = {"state": "partial" if missing else "captured", "missing_tables": missing}
    for name, (columns, order) in tables.items():
        rows = ()
        if name in present:
            rows = db.execute(f"SELECT {columns} FROM {name} ORDER BY {order}")
        result[name] = recovery_rows(name, (_project(name, row) for row in rows), emit)
    return result


def _project(name, row):
    if name == "state_loss_intent":
        value = json.loads(row["record"])
        return {key: identifier(value[key]) for key in ("operation_id", "member_id")}
    record = dict(row)
    if name == "state_loss_disclosures":
        record["continuation_state"] = "post_total_state_loss"
    return record


class MemberCheckpoint:
    """Accumulate one requested identity, with no unbounded event history."""

    def __init__(self, member_id, current):
        self.member_id = member_id
        self.identity = None
        self.facts = {"execution_allowed": False, "coverage": "restricted" if current else "legacy_incomplete",
                      "stage": None, "departure": None, "creator_human_id": None, "continuation_state": None,
                      "state_loss_pending": False, "disclosure_count": 0}

    def visit(self, section, row):
        if row.get("member_id") != self.member_id:
            return
        if section == "members.members":
            if self.identity is not None:
                raise ValueError("Ambiguous recovery identity")
            self.identity = row
        elif section == "core.humans.member_creators":
            self.facts["creator_human_id"] = row["creator_human_id"]
        elif section == "core.humans.departure_member_tasks":
            self.facts["departure"] = row["state"]
        elif section == "core.lifecycle.terminations":
            self.facts["stage"] = row["stage"]
        elif section == "core.lifecycle.state_loss_disclosures":
            self.facts["continuation_state"] = "post_total_state_loss"
            self.facts["disclosure_count"] += 1
        elif section == "core.lifecycle.state_loss_intent":
            self.facts["state_loss_pending"] = True
