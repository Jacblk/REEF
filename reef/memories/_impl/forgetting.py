"""Member-only review and irreversible removal of a single protected revision."""

import json

from reef._foundation import canonical, digest
from reef.capabilities.contracts import Outcome
from . import capacity, influence


def _impact(store, db, member, reference, state, envelope, withdrawn):
    view = influence.Perspective(store, db, member)
    affected = view.dependents(reference)
    visible = [item for item in affected if view.fetch(item)]
    removed = {item["revision"] for item in [reference, *affected]}
    current = bool(state["current"] and state["current"]["revision"] in removed)
    selected = [item for item in state["selection"]
                if item["mode"] == "current" and current or item.get("revision") in removed]
    other = db.execute("SELECT revision FROM records WHERE member_id=? AND record_id=? "
                       "AND revision!=? AND withdrawn=0 ORDER BY revision",
                       (member, reference["record_id"], reference["revision"]))
    alternatives = digest([row[0] for row in other])
    source = envelope.get("source")
    observation = None
    if source:
        _, observed = store._source_state(db, member, [source["source_id"]])
        observation = observed.get(source["source_id"])
    terms = [row[0] for row in db.execute("SELECT term FROM memory_terms WHERE member_id=? "
        "AND record_id=? AND revision=? ORDER BY term", (member, reference["record_id"], reference["revision"]))]
    dependencies = store.memory_uses(member, reference) if store.memory_uses else {"coverage": "store_only"}
    impact = {"reference": reference, "dependencies": dependencies,
              "dependent_memories": visible[:16], "dependent_count": len(visible),
              "indexed_topics": sum(len(term) == 64 for term in terms),
              "current": current, "selection": selected,
              "withdrawn": bool(withdrawn), "irreversible": True,
              "scope": ["active_revision", "sole_host_key", "backups_using_this_key"],
              "unverified": ["prior_plaintext", "journals", "independent_copies", "guest_files",
                             "other_memories", "external_tasks", "independent_summaries"],
              "risk": "This may be the last usable copy. Prior plaintext and independent copies may survive."}
    impact["confirmation"] = digest([member, impact, envelope["key_id"], alternatives, observation, terms, affected])
    return impact


def _finish(store, db, member, operation_id, pending):
    # The tombstone is already durable. A crash at either checkpoint leaves
    # a resumable original operation and never makes the content eligible.
    encoded = canonical(pending)
    reference = pending["forgotten"]
    key = (member, reference["record_id"], reference["revision"])
    row = db.execute("SELECT key_bytes FROM records WHERE member_id=? AND record_id=? AND revision=? "
                     "AND withdrawn=2", key).fetchone()
    if not row or not row["key_bytes"]:
        return Outcome("unknown", reason="memory_removal_pending")
    try:
        store.keys.finish_removal(pending.pop("key_id"))
    except OSError:
        return Outcome("unknown", reason="memory_removal_pending")
    store.checkpoint("memory_key_removed")
    receipt = {**pending, "operation_state": "completed", "host_key": "removed", "stopped_ns": store.clock()}
    updated = canonical(receipt)
    db.execute("UPDATE operations SET receipt=? WHERE member_id=? AND operation_id=?",
               (updated, member, operation_id))
    db.execute("UPDATE records SET key_bytes=0 WHERE member_id=? AND record_id=? AND revision=?", key)
    capacity.charge(db, member, len(updated) - len(encoded) - row["key_bytes"], receipt["stopped_ns"])
    return Outcome("known", receipt)


def execute(store, context, action, arguments, operation_id):
    write = action == "forget"
    if write and store._admitting():
        return Outcome("rejected", reason="admission_in_progress")
    member = context.principal
    ref = arguments["reference"]
    key = (member, ref["record_id"], ref["revision"])
    request_hash = digest([action, arguments])
    with store._connect(write=write) as db:
        if not store._allowed(context, action, arguments, operation_id):
            return Outcome("rejected", reason="not_authorized")
        if write:
            original = store._operation(db, member, operation_id)
            if original:
                if original["arguments_hash"] != request_hash:
                    return Outcome("rejected", reason="operation_conflict")
                pending = json.loads(original["receipt"])
                if pending["operation_state"] == "completed":
                    return Outcome("known", pending)
                if (store.keys is None or pending.get("operation_state") != "key_removal_pending"
                        or pending.get("forgotten") != ref):
                    return Outcome("unknown", reason="memory_removal_pending")
                return _finish(store, db, member, operation_id, pending)
        row = db.execute("SELECT * FROM records WHERE member_id=? AND record_id=? AND revision=?", key).fetchone()
        if not row or row["withdrawn"] in (2, 3):
            return Outcome("rejected", reason="record_unavailable")
        envelope = json.loads(row["envelope"])
        if "key_id" not in envelope or store.keys is None:
            return Outcome("rejected", reason="memory_key_migration_required")
        try:
            record = store.keys.read(envelope)
        except (OSError, ValueError):
            return Outcome("rejected", reason="memory_key_unavailable")
        if (record["member_id"], record["record_id"], record["revision"]) != key:
            return Outcome("rejected", reason="record_unavailable")
        state = store._collection(db, member)
        impact = _impact(store, db, member, ref, state, envelope, row["withdrawn"])
        if not write:
            return Outcome("known", impact)
        if arguments["confirmation"] != impact["confirmation"]:
            return Outcome("rejected", reason="forgetting_review_changed")
        if (impact["current"] or impact["selection"]) and not arguments["remove_selection"]:
            return Outcome("rejected", reason="selection_decision_required")
        current = None if impact["current"] else state["current"]
        selection = [item for item in state["selection"] if item not in impact["selection"]]
        receipt = {"operation_state": "key_removal_pending", "committed_head": state["head"] + 1,
                   "forgotten": ref, "host_key": "pending", "key_id": envelope["key_id"],
                   "active_record": "removed", "other_copies": "unverified", "requested_ns": store.clock()}
        encoded = canonical(receipt)
        # Keep the primary key to reject attempts to restore the exact revision.
        delta = (len(encoded) + 384 + len("{}") - len(row["envelope"])
                 + len(canonical(current)) - len(canonical(state["current"]))
                 + len(canonical(selection)) - len(canonical(state["selection"])))
        terms = db.execute("SELECT count(*) FROM memory_terms WHERE member_id=? AND record_id=? AND revision=?",
                           key).fetchone()[0]
        delta -= terms * capacity.TERM_BYTES
        reason = store._ordinary_capacity(db, member, added_bytes=delta, control=True)
        if reason:
            return Outcome("rejected", reason=reason)
        capacity.charge(db, member, delta, receipt["requested_ns"], records=-1, operations=1)
        db.execute("DELETE FROM memory_terms WHERE member_id=? AND record_id=? AND revision=?", key)
        db.execute("UPDATE records SET envelope='{}', withdrawn=2 "
                   "WHERE member_id=? AND record_id=? AND revision=?", key)
        db.execute("UPDATE collections SET head=?,current_ref=?,initial_refs=? WHERE member_id=?",
                   (receipt["committed_head"], canonical(current), canonical(selection), member))
        db.execute("INSERT INTO operations VALUES(?,?,?,?)", (member, operation_id, request_hash, encoded))
        store.checkpoint("memory_before_key_removal")
        if not store._allowed(context, action, arguments, operation_id):
            raise PermissionError("Member authority changed during review")
        if store.memory_uses and store.memory_uses(member, ref) != impact["dependencies"]:
            db.rollback()
            return Outcome("rejected", reason="forgetting_review_changed")
        db.commit()
        store.checkpoint("memory_removal_pending")
        db.execute("BEGIN IMMEDIATE")
        original = store._operation(db, member, operation_id)
        pending = json.loads(original["receipt"])
        if pending["operation_state"] == "completed":
            return Outcome("known", pending)
        return _finish(store, db, member, operation_id, pending)
