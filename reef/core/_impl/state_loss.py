"""Restartable B46 continuation under Core configuration and lifecycle ownership."""

from dataclasses import asdict
from uuid import uuid4

from reef._foundation import digest
from reef._state_storage import LOSS
from reef.memories import MemoryStore


RUNTIME = "member_private_runtime"
MEMORY = "member_private_memory"


def losses(stores):
    return [{"store": name, "condition": status["state"], "reason": status["reason"],
             "private_content_reconstructed": False}
            for name, status in stores.items() if status["state"] in LOSS]


def _custody(core):
    kind, profile = core._configured_memory_profile()
    return digest([core.profile["profile_id"], core.context.principal, core.context.scope,
                   str(core.memory_root), kind, asdict(profile) if profile else None])


def _disclosure(intent, member, stores):
    return {
        "member_id": member, "event_id": intent["events"][member],
        "detected_at_ns": intent["detected_at_ns"],
        "what_lost": [item for item in intent["losses"] if item["store"] in stores],
        "continued_from": {
            "state": "post_total_state_loss_baseline", "baseline_kind": "verified_empty_continuation_baseline",
            "member_id": member, "preserved_identity": True, "is_fresh_birth": False,
            "is_historical_recovery": False, "reconstructed_private_state": False,
            "reinitialized_stores": [name for name in (RUNTIME, MEMORY) if name in stores],
        },
        "termination_triggered": False, "new_birth_created": False, "is_fresh_birth": False,
        "reconstructed_private_state": False, "private_content": False,
    }


def _response(core, member, disclosure=None, *, baseline=None):
    history = core._decisions.state_loss_disclosures(member)
    post_loss = bool(history or disclosure or baseline == "post_total_state_loss")
    return {"status": "known", "reason": None, "result": {
        "state": "continued" if post_loss else "healthy", "member_id": member,
        "identity_preserved": True, "termination_triggered": False, "new_birth_created": False,
        "is_fresh_birth": not post_loss, "reconstructed_private_state": False,
        "newly_detected": disclosure is not None,
        "continuation_state": "post_total_state_loss" if post_loss else "birth_initial",
        "disclosure": disclosure or (history[-1] if history else None),
        "disclosures": history, "private_content": False,
    }}


def _refused(member, reason):
    result = {"member_id": member, "revived": False}
    if reason in ("member_removed", "termination_committed"):
        result["b17_enforced"] = True
    return {"status": "rejected", "reason": reason, "result": result}


def start(core, member, operation_id):
    decisions = core._decisions
    if operation_id is not None:
        prior = decisions.lookup_state_loss_operation(operation_id, member)
        if prior is not None:
            return prior
    observed = core.members.inspect_private_state(core.context, member)
    if observed.status != "known":
        return {"status": "rejected", "result": None, "reason": observed.reason}
    if decisions.is_terminated_sealed(member):
        return _refused(member, "termination_committed")
    identity = observed.result["identity_state"]
    if identity != "registered":
        return _refused(member, "member_removed" if identity == "removed" else "member_not_registered")
    _, profile = core._configured_memory_profile()
    stores = {RUNTIME: observed.result["private_runtime"], MEMORY: core._memory_health(profile)}
    for status in stores.values():
        if not status["healthy"] and status["state"] not in LOSS:
            return {"status": "rejected", "reason": status["reason"], "result": None}
    lost = losses(stores)
    if not lost:
        if profile is not None and core.memories is None:
            core._reopen_memory_store()
        response = _response(core, member, baseline=stores[RUNTIME]["baseline"])
        if operation_id is not None:
            return decisions.record_state_loss(member, response, operation_id=operation_id)
        return response

    with core.members.state_loss_bindings(core.context) as bindings:
        sealed = decisions.sealed_identities()
        if member not in bindings or member in sealed:
            return _refused(member, "termination_committed" if member in sealed else "member_removed")
        event_id = operation_id or uuid4().hex
        originals = {name: {"state": status["state"], "original": status.get("original"), "token": uuid4().hex}
                     for name, status in stores.items() if status["state"] in LOSS}
        targets = {mid: binding for mid, binding in bindings.items()
                   if mid not in sealed and (mid == member or MEMORY in originals)}
        intent = {
            "member_id": member, "operation_id": operation_id, "detected_at_ns": core._decision_clock(),
            "custody": _custody(core), "bindings": targets, "stores": originals, "losses": lost,
            "events": {mid: event_id if mid == member else digest([event_id, mid])[:32] for mid in targets},
        }
        prior = decisions.begin_state_loss(intent)
        if prior is not None:
            return prior
        return _finish(core, intent, bindings)


def resume(core, intent):
    with core._decisions.member_lock(intent["member_id"]), core.members.state_loss_bindings(core.context) as bindings:
        return _finish(core, intent, bindings)


def _finish(core, intent, bindings):
    """An installed token proves the effect even if the receipt transaction rolled back."""
    core._current(exact=True)
    member, stores = intent["member_id"], intent["stores"]
    if (_custody(core) != intent["custody"] or core.profile.get("ordinary_memory_pending")
            or any(mid in bindings and bindings[mid] != binding for mid, binding in intent["bindings"].items())):
        raise PermissionError("State-loss custody changed")
    with core._decisions.state_loss_settlement(intent) as (db, sealed):
        targets = (intent["bindings"].keys() & bindings.keys()) - sealed
        installed = set()
        # Process shared memory first so a recovered original never becomes
        # part of the member runtime's embedded disclosure.
        if MEMORY in stores and targets:
            _, profile = core._configured_memory_profile()
            result = MemoryStore.reinitialize_after_loss(
                core.memory_root, profile=profile, scope=core.context.scope,
                event_id=intent["events"][member], recovery=stores[MEMORY])
            if result["reinitialized"]:
                installed.add(MEMORY)
            core._reopen_memory_store()
        elif core.memories is None and targets:
            core._reopen_memory_store()
        if RUNTIME in stores and member in targets:
            outcome = core.members.continue_after_private_state_loss(
                core.context, member, _disclosure(intent, member, installed | {RUNTIME}),
                recovery=stores[RUNTIME])
            if outcome.status != "known":
                raise PermissionError("Member continuation unavailable")
            if outcome.result["reinitialized"]:
                installed.add(RUNTIME)

        disclosure = None
        if member not in targets:
            response = _refused(member, "termination_committed" if member in sealed else "member_removed")
        else:
            if installed:
                disclosure = _disclosure(intent, member, installed)
            response = _response(core, member, disclosure)
        others = [(mid, _disclosure(intent, mid, {MEMORY})) for mid in sorted(targets - {member})
                  if MEMORY in installed]
        core._current(exact=True)
        return core._decisions.record_state_loss(
            member, response, disclosure=disclosure, operation_id=intent["operation_id"],
            extra_disclosures=others, settlement=db)
