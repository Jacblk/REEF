"""Connect original brain operations to durable account and execution grants."""

import hashlib
import sqlite3

from reef.capabilities.contracts import COMMAND_BYTES, CommandSpec, Field, Outcome, json_copy
from reef._foundation import control_waits, digest
from reef._state_storage import failure_state
from reef.brains import BrainsAdapter, ModelRequestPolicy, ModelStepError, RefreshUnknown

from .accounts import identifier, reply
from .model_access import _MemberModel
from .model_recovery import RECOVERABLE_STATES, prepare_foreground
from .routes import (api_key_route, direct_route, local_no_auth_route, matches_grant,
                     matches_subscription, subscription_route)


def validate_submit(member_id, operation_id, objective, generation=1):
    """Apply the same fields and UTF-8 command envelope as Session.execute."""
    arguments = {"member_id": member_id, "generation": max(1, generation), "prompt": objective}
    BrainsAdapter.commands["submit"].validate(arguments)
    if not objective.strip():
        raise ValueError("Objective is required")
    json_copy({"version": BrainsAdapter.version, "action": "submit",
               "arguments": arguments, "operation_id": operation_id}, COMMAND_BYTES)


def habitat_ready(core, member_id):
    try:
        allocation = core.habitats.allocation(core.context, member_id)
        return allocation.state == "running" and core.habitats.verify(allocation)
    except (PermissionError, OSError, ValueError):
        return False


def open_operation_id(core, member_id, generation):
    name = "open" if generation == 1 else "open:" + str(generation)
    return hashlib.sha256((core.profile["profile_id"] + member_id + name).encode()).hexdigest()[:32]


def failed_open(core, member_id, generation):
    """Positive evidence of a failed Reef session check before submit."""
    if type(generation) is not int or generation < 1:
        return False
    op = open_operation_id(core, member_id, generation)
    saved = core.brain(member_id, "lookup", operation_id=op)
    result = saved.get("result") or {}
    brain = result.get("brain") or {}
    current = core.brain(member_id, "read")
    return (saved["status"] == current["status"] == "known"
            and (saved.get("operation") or {}).get("operation_id") == op
            and result.get("operation_state") == brain.get("state") == "unknown"
            and brain.get("member_id") == member_id and brain.get("generation") == generation
            and (brain.get("connection") or {}).get("protocol") == "reef_agent"
            and brain.get("session_id") is None and brain.get("turn_id") is None
            and brain.get("reason") == "backend_outcome_unavailable"
            and brain == current["result"]["brain"])


def api_key_ready(core, connection):
    """Local key presence only. This does not call the provider."""
    from .runtime import ModelNotConfigured
    if local_no_auth_route(connection):
        return True
    try:
        status = core.model_access(connection["connection_id"]).status()
    except (PermissionError, OSError, ValueError, KeyError, ModelNotConfigured):
        return False
    return type(status) is dict and status.get("state") == "ready"


def _connection(core, member_id, observed):
    brain = (observed.get("result") or {}).get("brain") or {}
    return core._route(member_id, brain)


def _held_turn(observed, member_id, original):
    brain = (observed.get("result") or {}).get("brain") or {}
    return (observed["status"] == "known" and brain.get("member_id") == member_id
            and brain.get("turn_id") == original and (brain.get("state") == "held" or
            brain.get("state") == "auth_required" and direct_route(brain.get("connection"))))


def _unrecorded(receipt):
    return receipt["status"] == "unknown" and receipt.get("reason") == "operation_unknown"


def release_unused(core, member_id, operation_id, demand_hash, reason):
    """Only the first, unclaimed reservation can be returned on handoff failure."""
    prior = core._resources.lookup(operation_id)
    grant = prior.get("result") or {}
    if (prior["status"] != "known" or grant.get("member_id") != member_id
            or grant.get("operation_id") != operation_id or grant.get("demand_hash") != demand_hash
            or (grant.get("state") not in {"active", "ended"} and not (
                grant.get("state") == "unknown" and grant.get("reason") == "operation_not_found"
                and grant.get("stop_operation_id") and grant.get("stop_state") == "recovery_needed"))):
        return False
    result = core._resources.finish(operation_id, "ended", reason=reason, worker_quiescent=True,
                                    expected=grant, unused_for=member_id)
    return result["status"] == "known" and result["result"]["state"] == "ended"


def _settle(core, original_id, outcome, *, worker_command=None):
    """Controls and retries can observe a turn but cannot end it by failing."""
    grant = core._resources.lookup(original_id).get("result") or {}
    if grant.get("operation_id") != original_id or grant.get("state") == "ended":
        return
    worker_quiescent = worker_command is not None
    if worker_quiescent and (grant.get("execution_id") != core._activity_instance
                             or grant.get("execution_operation_id") != worker_command):
        return reply("unknown", reason="execution_owner_unconfirmed")
    result = outcome.get("result") or {}
    phase = result.get("operation_state")
    brain = result.get("brain") or {}
    reason = outcome.get("reason") or brain.get("reason")
    if not worker_quiescent and grant["worker"] and phase not in {"completed", "failed", "cancelled"}:
        return
    same_turn = (outcome["status"] == "known"
                 and (outcome.get("operation") or {}).get("operation_id") == original_id
                 and brain.get("member_id") == grant["member_id"] and brain.get("turn_id") == original_id
                 and brain.get("generation") == grant.get("generation", brain.get("generation"))
                 and grant.get("turn_id") in {None, original_id})
    if same_turn and phase in {"completed", "failed", "cancelled"}:
        state = "ended"
    elif same_turn and phase in {"held", "auth_required", "waiting_permission"}:
        state = "held"
    elif (worker_quiescent and outcome["status"] == "rejected" and grant.get("turn_id") is None
          and "recovering" not in grant and not core._resources.dispatches(original_id)):
        state = "ended"
    else:
        state = "unknown"
    return core._resources.finish(original_id, state, reason=reason, worker_quiescent=worker_quiescent,
                                  expected=grant)


def operate(core, member_id, action, **options):
    """Keep control, lookup and new dispatch on the same original identities."""
    if action in {"run", "resume"}:
        try:
            held = core._decisions.blocks_admission(member_id)
        except ValueError:
            held = False
        if held:
            return reply("rejected", reason="member_execution_held")
    operation_id = options.get("operation_id")
    if action not in {"run", "resume", "interrupt"}:
        return core._operate_brain(member_id, action, **options)
    identifier(operation_id)
    core._current()
    recorded = core._resources.lookup(operation_id)
    if recorded.get("reason") == "operation_retired":
        return recorded
    if not core._member_available(member_id):
        raise PermissionError("Member unavailable")
    observed = core._read_brain(member_id)
    if observed["status"] != "known":
        return observed
    brain = observed["result"]["brain"]
    if action == "run":
        validate_submit(member_id, operation_id, options["objective"], brain["generation"])
    owner = core._resources.owner(member_id)
    if (action == "run" and _unrecorded(recorded)
            and (brain["state"] in RECOVERABLE_STATES or (owner or {}).get("foreground"))
            and prepare_foreground(core, member_id, operation_id, brain, owner)):
        observed = core._read_brain(member_id)
        if observed["status"] != "known":
            return observed
        owner = core._resources.owner(member_id)
        brain = observed["result"]["brain"]
        validate_submit(member_id, operation_id, options["objective"], brain["generation"])
    connection = _connection(core, member_id, observed)
    if connection is None:
        if action == "interrupt" and owner is None and observed["result"]["brain"]["state"] == "unbound":
            return reply("rejected", reason="target_activity_not_active")
        return reply("rejected", reason="model_not_configured")
    subscription = subscription_route(connection)
    api_key = direct_route(connection)
    target = options.get("target_operation_id")
    if action == "resume" and target is not None:
        current = owner["operation_id"] if owner else observed["result"]["brain"].get("turn_id")
        if current != target:
            return reply("rejected", reason="target_activity_changed")
    target_grant = core._resources.lookup(target) if action == "interrupt" and target is not None else {}
    managed_target = (target_grant.get("result") or {}).get("member_id") == member_id
    service = core._chat_service
    if action == "resume" and service is not None and service._recovery_pending(member_id):
        return reply("rejected", reason="original_operation_unresolved")
    managed = service is not None and service._owns_activity(member_id, operation_id)
    service_resume = action == "resume" and managed
    if not subscription and owner is None and not managed_target and not service_resume:
        if recorded["status"] == "rejected":
            return recorded
        if (recorded.get("result") or {}).get("state") == "ended":
            return reply("rejected", reason="original_activity_ended")
        if not _unrecorded(recorded):
            return reply("rejected", reason="operation_conflict")
        if action != "interrupt" and core._resources.host_frozen():
            return reply("rejected", reason="host_exhaustion_admission_frozen")
        if action != "interrupt":
            reason = core._resources.standalone_reason()
            if reason:
                original = core._operate_brain(member_id, "lookup", operation_id=operation_id)
                if original["status"] != "known":
                    return reply("rejected", reason=reason)
        # Direct calls, including existing API-key experiments, keep their route.
        # Service run admits a local worker first, so that path has an owner.
        return core._operate_brain(member_id, action, **options)
    if not subscription and action != "interrupt" and not (
            api_key and (service_resume and owner is None
                         or owner is not None and owner.get("admission") == "api_key")):
        # A rotated direct route cannot replace an unresolved subscription turn.
        return reply("rejected", reason="original_activity_unresolved")
    if action == "interrupt":
        target = options.get("target_operation_id")
        if target is None:
            target = owner["operation_id"] if owner else None
        if target is None:
            return reply("rejected", reason="target_activity_not_active")
        stopped = core._resources.stop(operation_id, target, member_id)
        if stopped["status"] != "known":
            return stopped
        if stopped["result"]["state"] == "ended":
            return reply("known", {"activity": stopped["result"], "operation_state": "ended"})
        if stopped["result"].get("execution_id") is None and stopped["result"].get("turn_id") is None:
            # Stop won before begin. The recorded intent prevents a future
            # claim. Only the worker or the next exclusive owner can return it.
            return reply("known", {"activity": stopped["result"], "operation_state": "stopping"})
        options["target_operation_id"] = target
        result = core._operate_brain(member_id, action, **options)
        original = core._operate_brain(member_id, "lookup", operation_id=target)
        _settle(core, target, original)
        return result
    if action == "resume":
        if owner is None:
            # A foreground API turn has no grant. A service resume (or a
            # repair onto a subscription) must acquire one for that exact turn.
            brain = observed["result"]["brain"]
            if not _unrecorded(recorded):
                return reply("rejected", reason="operation_conflict")
            if not brain.get("turn_id") or not _held_turn(observed, member_id, brain["turn_id"]):
                return reply("rejected", reason="original_activity_unavailable")
            original_id = identifier(brain["turn_id"])
            admitted, _ = reserve(core, member_id, original_id, None, recovering_turn=True)
            if admitted["status"] == "known":
                core._resources.attach_turn(original_id, original_id)
        else:
            original_id = owner["operation_id"]
            admitted = core._resources.resume(original_id, operation_id, generation=brain["generation"],
                                               turn_id=brain.get("turn_id"))
    else:
        # Existing original receipts win over new admission, including a lost
        # completion acknowledgement. This path never submits a new turn.
        original = core._operate_brain(member_id, "lookup", operation_id=operation_id)
        if original["status"] == "known":
            prior = recorded
            if prior["status"] == "known":
                grant = prior.get("result") or {}
                if grant.get("demand_hash") not in {None, digest(options.get("objective"))}:
                    return reply("rejected", reason="operation_conflict")
                if original["result"].get("operation_state") in {"completed", "failed", "cancelled"}:
                    _settle(core, operation_id, original)
                if grant.get("demand_hash") is not None:
                    return original
            return core._operate_brain(member_id, action, **options)
        if original.get("reason") != "operation_not_found":
            return original
        original_id = operation_id
        admitted, _ = reserve(core, member_id, operation_id, options.get("objective"))
    if admitted["status"] != "known":
        return admitted
    grant = admitted["result"]
    if grant["state"] != "active":
        return reply("rejected", reason="original_activity_unresolved")
    foreground = owner is None or not managed
    claimed = core._resources.begin(original_id, core._activity_instance, foreground=foreground,
                                    service_resume=operation_id if service_resume else None,
                                    generation=max(1, brain["generation"]), command_id=operation_id)
    if claimed["status"] != "known":
        if claimed["status"] == "rejected" and action == "run":
            release_unused(core, member_id, original_id, digest(options["objective"]), claimed.get("reason"))
        return claimed
    try:
        if action == "resume":
            options["target_operation_id"] = original_id
            core._resume_autonomous(member_id, original_id)
        result = core._operate_brain(member_id, action, **options)
        current = core._resources.lookup(original_id)
        grant = current.get("result") or {}
        if grant.get("stop_state", "none") != "none":
            # Stop can precede the brain's submit while its local session opens.
            # Reapply only that original intent after the submit is observable.
            control_id = digest(["stop_reconcile", grant.get("stop_operation_id"), original_id])[:32]
            core._operate_brain(member_id, "interrupt", operation_id=control_id,
                                target_operation_id=original_id, wait_seconds=None)
            result = core._operate_brain(member_id, "lookup", operation_id=original_id)
        observation = result
        if action == "resume":
            observation = core._operate_brain(member_id, "lookup", operation_id=original_id)
        settled = _settle(core, original_id, observation, worker_command=operation_id)
        if settled and (settled["status"] != "known" or settled["result"]["state"] == "unknown"):
            if (result.get("result") or {}).get("operation_state") not in {"unknown", "running", "queued"}:
                return reply("unknown", reason=settled.get("reason") or "original_turn_unconfirmed")
        return result
    except BaseException:
        _settle(core, original_id, reply("unknown", reason="activity_execution_interrupted"),
                worker_command=operation_id)
        raise


def reserve_new_run(core, member_id, operation_id, objective, *, require_habitat, deadline):
    """Finish a just-written human intent before any worker can start."""
    def attempt():
        return reserve(core, member_id, operation_id, objective, request_kind="human",
                       require_habitat=require_habitat)

    try:
        return attempt()
    except sqlite3.OperationalError as error:
        # Recheck once under the caller's existing control deadline. A grant,
        # refusal or unreadable ledger cannot prove a clean first attempt.
        if failure_state(error) != "busy":
            raise
        with control_waits(deadline):
            if not _unrecorded(core._resources.lookup(operation_id)):
                raise
            return attempt()


def reserve(core, member_id, operation_id, objective, *, recovering_turn=False, request_kind="human",
            require_habitat=False):
    """Order binding changes with the account grant's final admission."""
    with core._model_admission():
        core._current()
        observed = core._read_brain(member_id)
        if observed["status"] != "known":
            return observed, None
        brain = observed["result"]["brain"]
        if objective is not None:
            validate_submit(member_id, operation_id, objective, brain["generation"])
        connection = _connection(core, member_id, observed)
        if connection is None:
            return reply("rejected", reason="model_not_configured"), None
        if not subscription_route(connection) and not direct_route(connection):
            return reply("rejected", reason="subscription_route_required"), None
        if core._decisions.blocks_admission(member_id):
            return reply("rejected", reason="member_execution_held"), None
        prior = core._resources.lookup(operation_id)
        if recovering_turn and (not _held_turn(observed, member_id, operation_id)
                or not (_unrecorded(prior) or prior.get("reason") == "operation_retired")):
            return reply("rejected", reason="original_activity_unavailable"), None
        prior_grant = prior.get("result") or {}
        demand_hash = digest(objective) if objective is not None else None
        request_kind = prior_grant.get("request_kind", request_kind)
        binding = core.member_account(member_id)
        if binding["state"] == "pending":
            return reply("rejected", reason="account_binding_unresolved"), binding
        if require_habitat and not habitat_ready(core, member_id):
            return reply("rejected", reason="running_habitat_required"), None
        if direct_route(connection):
            if not api_key_ready(core, connection):
                return reply("rejected", reason="auth_required"), None
            result = core._resources.admit_api_key(member_id, operation_id,
                connection_id=connection["connection_id"], demand_hash=demand_hash,
                request_kind=request_kind, recovering_turn=recovering_turn)
            return result, None
        issue = core._codex.binding_issue(connection, binding) if _unrecorded(prior) else None
        if binding["state"] != "bound" or not matches_subscription(connection, binding):
            return reply("rejected", reason=issue or "account_binding_unresolved"), binding
        result = core._resources.admit(member_id, binding.get("account_ref"), operation_id,
            binding_version=binding["version"], demand_hash=demand_hash,
            route_id=binding["account_id"], request_kind=request_kind, recovering_turn=recovering_turn,
            binding_issue=issue)
        return result, binding


def dispatch(core, call, kind, dispatch_id):
    original = call.original_operation_id or call.turn_id or call.operation_id
    if kind == "tool" and api_key_route(call.connection):
        if not api_key_ready(core, core.connection(call.connection.connection_id)):
            return False
    if subscription_route(call.connection):
        grant = core._resources.lookup(original)
        if grant["status"] != "known" or not isinstance(grant.get("result"), dict):
            return False
        return _admit_dispatch(core, call, original, grant["result"], kind, dispatch_id)
    if not direct_route(call.connection):
        return True
    grant = core._resources.lookup(original)
    if grant["status"] != "known" and core._resources.host_frozen():
        return False
    if grant.get("reason") == "operation_retired":
        # Standalone direct turns have no ledger grant. A fresh resume command
        # may continue only the exact held turn still bound by the manager.
        if (call.context != core.context or call.turn_id != original or call.original_operation_id != original
                or call.operation_id == original or not _unrecorded(core._resources.lookup(call.operation_id))
                or core._resources.owner(call.member_id) is not None):
            return False
        observed = core._read_brain(call.member_id)
        return (_held_turn(observed, call.member_id, original)
                and observed["result"]["brain"]["generation"] == call.generation)
    if grant["status"] != "known":
        return _unrecorded(grant)
    if (grant.get("result") or {}).get("admission") != "api_key":
        return False
    return _admit_dispatch(core, call, original, grant["result"], kind, dispatch_id)


def _admit_dispatch(core, call, original, grant, kind, dispatch_id):
    if (grant.get("execution_id") != core._activity_instance or grant.get("state") != "active"
            or grant.get("operation_id") != original
            or grant.get("execution_operation_id", call.operation_id) != call.operation_id
            or grant.get("generation", call.generation) != call.generation
            or call.turn_id not in {None, original}):
        return False
    binding = core.member_account(call.member_id) if subscription_route(call.connection) else None
    if (call.context != core.context or grant["member_id"] != call.member_id
            or not matches_grant(call.connection, grant, binding)):
        return False
    attached = core._resources.attach_turn(original, original)
    if attached["status"] != "known":
        return False
    result = core._resources.dispatch(original, dispatch_id, kind=kind)
    return result["status"] == "known" and result["result"].get("admitted") is True


def settle_dispatch(core, call, kind, dispatch_id, state):
    original = call.original_operation_id or call.turn_id or call.operation_id
    if not subscription_route(call.connection):
        if not direct_route(call.connection):
            return
        grant = core._resources.lookup(original)
        if grant["status"] != "known" or (grant.get("result") or {}).get("admission") != "api_key":
            return
    result = core._resources.settle_dispatch(original, dispatch_id, state=state)
    if result["status"] != "known":
        raise RuntimeError("Dispatch evidence unavailable")


class ObservedModel:
    """Feed only bounded provider restriction evidence back to local admission."""

    def __init__(self, model, core, account_ref, route_id):
        self.model, self.core, self.account_ref, self.route_id = model, core, account_ref, route_id

    def step(self, **arguments):
        try:
            model = self.model
            attempt = arguments.get("attempt")
            if isinstance(model, _MemberModel):
                # Turns written before per-route policies retain the profile
                # defaults and cannot acquire live retries on upgrade.
                policy = attempt.policy if attempt is not None else ModelRequestPolicy(
                    first_response_seconds=self.core.profile["budgets"]["timeout_seconds"],
                    max_response_bytes=1048576, max_result_bytes=1048576, max_retries=0)
                model = model._for_turn(policy)
            return model.step(**arguments)
        except RefreshUnknown as error:
            # Credential recovery remains operator-owned. A confirmed unsent
            # inference can safely wait for it under the original turn ID.
            if getattr(error, "model_not_sent", False) is True:
                raise ModelStepError("credential_exchange_unconfirmed") from None
            raise
        except Exception as error:
            observation = getattr(error, "provider_observation", None)
            if self.account_ref is not None and isinstance(observation, dict):
                self.core._resources.provider_feedback(self.account_ref, observation, route_id=self.route_id)
            raise


class ResourceViewAdapter:
    """Only a member's own resource evidence enters its capability session."""

    name, version = "resources", 1
    commands = {
        "read": CommandSpec("Read your grants, provider observations and available journal bytes. Plan your own work. Space can change.", {}),
        "events": CommandSpec("Read resource changes since your last resource revision.",
                              {"cursor": Field(int, minimum=0)}),
    }

    def __init__(self, context, core):
        self.context, self.core = context, core

    def execute(self, action, arguments, operation_id):
        context = self.context
        if action == "read":
            return Outcome("known", self.core.resource_snapshot(context.principal))
        result = self.core.resource_events(arguments["cursor"], context.principal)
        return Outcome(result["status"], result.get("result"), result.get("reason"))

    def lookup(self, operation_id):
        return Outcome("unknown", reason="operation_not_found")
