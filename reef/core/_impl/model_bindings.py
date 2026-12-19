"""Per-member (credential_ref, model, reasoning_effort) bindings and non-secret catalog projection."""

from reef._foundation import digest
from reef.brains.contracts import valid_model_name
from .accounts import identifier
from .api_providers import (
    ApiKeyRegistrationError,
    configure_effort,
    effective_effort,
    effort_choices,
    find_provider,
    model_accepted,
    protocol_for,
    validate_api_route,
)
from .client_profiles import ClientProfile
from .coding_cli import accepts_model as accepts_coding_model
from .routes import CODING_PROVIDERS, COPILOT, direct_route, matches_subscription, subscription_route


UNSET = object()
_OPENAI_EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
_OPTIONAL_EFFORT_PROTOCOLS = frozenset({"openai-chat", "anthropic"})
_DIRECT_REASON_MAP = {
    "invalid_api_model": "unsupported_model",
    "invalid_api_reasoning_effort": "invalid_reasoning_effort",
}


class ModelBindingError(ValueError):
    """Rejected member model or reasoning-tier selection with a stable reason code."""

    def __init__(self, reason, message):
        self.reason = reason
        super().__init__(message)


def _unavailable_options(reason):
    return {
        "available": False,
        "reason": reason,
        "provider": None,
        "auth_method": None,
        "current_model": None,
        "current_reasoning_effort": None,
        "effort_optional": False,
        "reasoning_efforts": [],
        "allow_custom_model": False,
        "models": [],
        "credential_ready": False,
    }


def _dedupe(values):
    seen = []
    for item in values:
        if item and item not in seen:
            seen.append(item)
    return seen


def _read_only_account_dir(core, account):
    """Build the private account directory path without creating directories on disk."""
    owner = core._account_owner(account)
    if core.humans.is_admin(owner):
        return core.root / "accounts" / account["account_id"]
    return core.root / "humans" / owner / "accounts" / account["account_id"]


def _resolve_member_route(core, member_id):
    """Resolve a member's active bound connection and single-hop root credential reference."""
    identifier(member_id)
    if not core._member_available(member_id):
        raise ModelBindingError("member_unavailable", "Registered active member is required")
    if core.humans.activity_paused(member_id):
        raise ModelBindingError("human_suspended", "Member root human is suspended")
    creator_id = core.humans.member_creator(member_id)
    if not creator_id:
        raise ModelBindingError("member_creator_unavailable", "Member root human attribution is unavailable")

    observed = core._read_brain(member_id)
    if observed.get("status") != "known":
        raise ModelBindingError("member_state_unavailable", "Member brain state is unavailable")
    brain = (observed.get("result") or {}).get("brain")
    bound_conn = brain.get("connection") if isinstance(brain, dict) and brain.get("state") != "unbound" else None
    if isinstance(bound_conn, dict) and type(bound_conn.get("connection_id")) is str:
        connection_id = bound_conn["connection_id"]
    else:
        connection_id = core._member_connection(member_id)
    if connection_id is None:
        raise ModelBindingError("model_not_configured", "Member has no configured model connection")

    connections = core.profile.get("connections", {})
    raw = connections.get(connection_id)
    if not isinstance(raw, dict):
        raise ModelBindingError("model_not_configured", "Member connection is not registered")
    if core._connection_owner(raw) != creator_id:
        raise ModelBindingError("model_not_configured", "Member connection owner mismatch")
    configured = core.connection(connection_id, actor_human_id=creator_id)

    credential_ref = configured.get("credential_ref") or connection_id
    raw_base = connections.get(credential_ref)
    if not isinstance(raw_base, dict) or core._connection_owner(raw_base) != creator_id:
        raise ModelBindingError("model_not_configured", "Parent credential connection is unavailable")
    base = core.connection(credential_ref, actor_human_id=creator_id)
    if "credential_ref" in base:
        raise ModelBindingError("invalid_credential_reference", "Nested credential references are forbidden")

    account_binding = None
    account = None
    if subscription_route(configured):
        account_binding = core.member_account(member_id)
        account_id = account_binding.get("account_id")
        if (account_binding.get("state") != "bound" or not account_id
                or not matches_subscription(configured, account_binding)):
            raise ModelBindingError("account_binding_required", "Member subscription account binding is required")
        account_state = core._accounts.read()
        account = account_state.get("accounts", {}).get(account_id)
        if not isinstance(account, dict):
            raise ModelBindingError("account_binding_required", "Member subscription account is missing")
        if core._account_owner(account) != creator_id:
            raise ModelBindingError("account_owner_mismatch", "Subscription account owner does not match root human")

    return {
        "connection_id": connection_id,
        "credential_ref": credential_ref,
        "configured": configured,
        "base": base,
        "account_binding": account_binding,
        "account": account,
        "root_human_id": creator_id,
    }


def _direct_credential_ready(core, credential_ref, configured):
    if configured["auth_method"] == "none":
        return True, None
    access = core.model_access(credential_ref)
    try:
        if hasattr(access, "credential_status"):
            ready = bool(access.credential_status().get("ready"))
        else:
            ready = access.status().get("state") == "ready"
        return ready, None if ready else "auth_required"
    except PermissionError:
        raise
    except (OSError, ValueError, KeyError, TypeError):
        return False, "auth_required"


def _project_catalog(core, resolved):
    configured = resolved["configured"]
    credential_ref = resolved["credential_ref"]
    provider = configured["provider"]
    auth_method = configured["auth_method"]
    account = resolved["account"]

    if auth_method == "oauth" and provider == "OpenAI":
        current_effort = configured.get("reasoning_effort")
        if core._codex.enabled:
            summary = core._codex.summary(account)
            catalog_models = summary.get("models") if isinstance(summary.get("models"), dict) else {}
            models = []
            seen_efforts = set()
            for name in sorted(catalog_models):
                raw_efforts = catalog_models[name]
                if not valid_model_name(name) or not isinstance(raw_efforts, (list, tuple)):
                    continue
                efforts = [e for e in _OPENAI_EFFORT_ORDER if e in raw_efforts]
                if not efforts:
                    continue
                models.append({"model": name, "reasoning_efforts": efforts})
                seen_efforts.update(efforts)
            all_efforts = [e for e in _OPENAI_EFFORT_ORDER if e in seen_efforts]
            ready = bool(summary.get("eligible"))
            reason = None if ready else (summary.get("reason") or "provider_availability_unknown")
            return {
                "available": True,
                "reason": reason,
                "provider": provider,
                "auth_method": auth_method,
                "current_model": configured["model"],
                "current_reasoning_effort": current_effort,
                "effort_optional": False,
                "reasoning_efforts": all_efforts,
                "allow_custom_model": False,
                "models": models,
                "credential_ready": ready,
            }
        efforts = list(_OPENAI_EFFORT_ORDER)
        ready = account is not None and account.get("state") == "verified"
        return {
            "available": True,
            "reason": None if ready else "auth_required",
            "provider": provider,
            "auth_method": auth_method,
            "current_model": configured["model"],
            "current_reasoning_effort": current_effort,
            "effort_optional": False,
            "reasoning_efforts": efforts,
            "allow_custom_model": True,
            "models": [{"model": configured["model"], "reasoning_efforts": efforts}],
            "credential_ready": ready,
        }

    if auth_method == "oauth" and provider == COPILOT:
        available_cli = bool(core._copilot_python)
        ready = available_cli and account is not None and account.get("state") == "verified"
        reason = None if ready else ("adapter_unavailable" if not available_cli else "auth_required")
        return {
            "available": True,
            "reason": reason,
            "provider": provider,
            "auth_method": auth_method,
            "current_model": configured["model"],
            "current_reasoning_effort": None,
            "effort_optional": True,
            "reasoning_efforts": [],
            "allow_custom_model": True,
            "models": [{"model": configured["model"], "reasoning_efforts": []}],
            "credential_ready": ready,
        }

    if auth_method == "oauth" and provider in CODING_PROVIDERS:
        row = CODING_PROVIDERS[provider]
        available_cli = provider in core._coding_clients
        has_profile = (account is not None
                       and ClientProfile.saved(_read_only_account_dir(core, account) / row.slug))
        ready = available_cli and account is not None and account.get("state") == "verified" and has_profile
        reason = None if ready else ("adapter_unavailable" if not available_cli else "auth_required")
        known = _dedupe([configured["model"], row.suggested_model])
        return {
            "available": True,
            "reason": reason,
            "provider": provider,
            "auth_method": auth_method,
            "current_model": configured["model"],
            "current_reasoning_effort": None,
            "effort_optional": True,
            "reasoning_efforts": [],
            "allow_custom_model": True,
            "models": [{"model": name, "reasoning_efforts": []} for name in known],
            "credential_ready": ready,
        }

    # Direct routes: API-key presets, Custom HTTPS, or admin-registered local loopback.
    row = find_provider(provider, core._api_key_providers)
    protocol = protocol_for(configured, core._api_key_providers)
    if protocol is None:
        return _unavailable_options("model_not_configured")
    efforts = list(effort_choices(protocol, row))
    effort_optional = protocol in _OPTIONAL_EFFORT_PROTOCOLS
    current_effort = effective_effort(configured, protocol)
    ready, reason = _direct_credential_ready(core, credential_ref, configured)
    if row is not None and row.models is not None:
        models = [{"model": name, "reasoning_efforts": efforts} for name in row.models]
        allow_custom = False
    else:
        known = _dedupe([configured["model"], row.default_model if row is not None else None])
        models = [{"model": name, "reasoning_efforts": efforts} for name in known]
        allow_custom = True
    return {
        "available": True,
        "reason": reason,
        "provider": provider,
        "auth_method": auth_method,
        "current_model": configured["model"],
        "current_reasoning_effort": current_effort,
        "effort_optional": effort_optional,
        "reasoning_efforts": efforts,
        "allow_custom_model": allow_custom,
        "models": models,
        "credential_ready": ready,
    }


def member_model_options(core, member_id):
    """Project strictly non-secret model and tier options for one member's bound connection."""
    core._current()
    try:
        resolved = _resolve_member_route(core, member_id)
    except ModelBindingError as exc:
        return _unavailable_options(exc.reason)
    return _project_catalog(core, resolved)


def _validate_selection_against_route(core, resolved, options, *, model=None, reasoning_effort=UNSET):
    configured = resolved["configured"]
    provider = configured["provider"]
    auth_method = configured["auth_method"]

    if not options["available"]:
        raise ModelBindingError(options["reason"] or "model_not_configured",
                                "Member model connection is unavailable")

    chosen_model = options["current_model"] if model is None else model
    if type(chosen_model) is not str or not chosen_model:
        raise ModelBindingError("unsupported_model", "Model name must be a non-empty string")

    catalog_by_model = {entry["model"]: entry["reasoning_efforts"] for entry in options["models"]}
    if not options["allow_custom_model"]:
        if chosen_model not in catalog_by_model:
            raise ModelBindingError("unsupported_model", "Selected model is outside the supported catalog")
    else:
        if auth_method == "oauth" and provider in CODING_PROVIDERS:
            if not accepts_coding_model(provider, chosen_model):
                raise ModelBindingError("unsupported_model", "Selected model is not accepted by coding provider")
        elif auth_method == "oauth":
            if not valid_model_name(chosen_model):
                raise ModelBindingError("unsupported_model", "Invalid subscription model name")
        else:
            row = find_provider(provider, core._api_key_providers)
            protocol = protocol_for(configured, core._api_key_providers)
            allow_slash = row.allow_slash if row is not None else protocol != "deepseek-responses"
            if not valid_model_name(chosen_model, allow_slash=allow_slash) or (
                    row is not None and not model_accepted(row, chosen_model)):
                raise ModelBindingError("unsupported_model", "Selected model is not accepted by provider")

    allowed_efforts = catalog_by_model.get(chosen_model, options["reasoning_efforts"])
    if reasoning_effort is UNSET:
        if chosen_model == options["current_model"]:
            chosen_effort = options["current_reasoning_effort"]
        elif options["effort_optional"]:
            chosen_effort = None
        elif options["current_reasoning_effort"] in allowed_efforts:
            chosen_effort = options["current_reasoning_effort"]
        else:
            raise ModelBindingError("invalid_reasoning_effort",
                                    "Explicit reasoning_effort tier is required for selected model")
    else:
        chosen_effort = reasoning_effort

    if chosen_effort is None:
        if not options["effort_optional"]:
            raise ModelBindingError("invalid_reasoning_effort",
                                    "A reasoning_effort tier is required for this connection")
    else:
        if type(chosen_effort) is not str or chosen_effort not in allowed_efforts:
            raise ModelBindingError("invalid_reasoning_effort",
                                    "Selected reasoning_effort is not supported for this model")

    return chosen_model, chosen_effort


def snapshot_member_model_binding(core, member_id, *, model=None, reasoning_effort=UNSET):
    """Validate and snapshot a member's (credential_ref, model, reasoning_effort) selection."""
    core._current()
    resolved = _resolve_member_route(core, member_id)
    options = _project_catalog(core, resolved)
    chosen_model, chosen_effort = _validate_selection_against_route(
        core, resolved, options, model=model, reasoning_effort=reasoning_effort,
    )
    account_binding = resolved["account_binding"]
    return {
        "credential_ref": resolved["credential_ref"],
        "source_connection_id": resolved["connection_id"],
        "root_human_id": resolved["root_human_id"],
        "provider": resolved["configured"]["provider"],
        "auth_method": resolved["configured"]["auth_method"],
        "model": chosen_model,
        "reasoning_effort": chosen_effort,
        "account_id": account_binding["account_id"] if account_binding else None,
        "account_ref": account_binding["account_ref"] if account_binding else None,
        "credential_ready": options["credential_ready"],
        "readiness_reason": options["reason"],
    }


def _default_effort_for_base(core, base, model):
    if direct_route(base):
        protocol = protocol_for(base, core._api_key_providers)
        if model != base["model"] and protocol in _OPTIONAL_EFFORT_PROTOCOLS:
            return None
        return effective_effort(base, protocol)
    if base["provider"] == "OpenAI":
        return base.get("reasoning_effort")
    return None


def _build_derived_route(core, base, credential_ref, *, model, reasoning_effort):
    if type(model) is not str or not model:
        raise ModelBindingError("unsupported_model", "Model name must be a non-empty string")
    target = {
        "provider": base["provider"],
        "auth_method": base["auth_method"],
        "model": model,
        "endpoint": base["endpoint"],
    }
    for key in ("protocol", "allow_env", "owner_human_id"):
        if key in base:
            target[key] = base[key]

    if direct_route(base):
        protocol = protocol_for(target, core._api_key_providers)
        if protocol is None:
            raise ModelBindingError("model_not_configured", "No matching API protocol")
        if reasoning_effort is None and protocol not in _OPTIONAL_EFFORT_PROTOCOLS:
            raise ModelBindingError("invalid_reasoning_effort",
                                    "A reasoning_effort tier is required for this connection")
        configure_effort(target, core._api_key_providers, reasoning_effort)
        try:
            validate_api_route(target, core._api_key_providers)
        except ApiKeyRegistrationError as exc:
            reason = _DIRECT_REASON_MAP.get(exc.reason, exc.reason)
            raise ModelBindingError(reason, str(exc)) from None
    elif base["provider"] == "OpenAI":
        if not valid_model_name(model):
            raise ModelBindingError("unsupported_model", "Invalid OpenAI OAuth model name")
        if type(reasoning_effort) is not str or reasoning_effort not in _OPENAI_EFFORT_ORDER:
            raise ModelBindingError("invalid_reasoning_effort", "Invalid OpenAI OAuth reasoning effort")
        target["reasoning_effort"] = reasoning_effort
    elif base["provider"] == COPILOT:
        if not valid_model_name(model):
            raise ModelBindingError("unsupported_model", "Invalid Copilot model name")
        if reasoning_effort is not None:
            raise ModelBindingError("invalid_reasoning_effort", "Copilot does not support reasoning_effort")
    elif base["provider"] in CODING_PROVIDERS:
        if not accepts_coding_model(base["provider"], model):
            raise ModelBindingError("unsupported_model", "Invalid coding subscription model name")
        if reasoning_effort is not None:
            raise ModelBindingError("invalid_reasoning_effort", "Coding CLI does not support reasoning_effort")
    else:
        raise ModelBindingError("model_not_configured", "Unsupported provider connection")

    # If the selection matches the root connection itself, reuse it directly.
    stored_base = core.profile["connections"][credential_ref]
    if target == stored_base:
        return credential_ref, None

    target["credential_ref"] = credential_ref
    derived_id = "mb-" + digest([
        credential_ref,
        target["model"],
        target.get("reasoning_effort"),
        target.get("effort_mode"),
    ])[:16]
    return derived_id, target


def prepare_derived_connection(core, *, credential_ref, model, reasoning_effort=UNSET, owner_human_id):
    """Validate and compute a candidate derived connection without mutating profile state."""
    base = core.connection(credential_ref)
    if core._connection_owner(base) != owner_human_id:
        raise PermissionError("Registered model connection unavailable")
    if "credential_ref" in base:
        raise ModelBindingError("invalid_credential_reference",
                                "Derived connection must reference a primary credential connection")
    chosen_model = base["model"] if model is None else model
    chosen_effort = (_default_effort_for_base(core, base, chosen_model)
                     if reasoning_effort is UNSET else reasoning_effort)
    return _build_derived_route(
        core, base, credential_ref, model=chosen_model, reasoning_effort=chosen_effort,
    )


def ensure_derived_connection(core, *, credential_ref, model, reasoning_effort=UNSET, owner_human_id, lock_ctx):
    """Idempotently resolve or register a derived connection sharing credential_ref."""
    with lock_ctx():
        core._current(exact=True)
        target_id, target_route = prepare_derived_connection(
            core,
            credential_ref=credential_ref,
            model=model,
            reasoning_effort=reasoning_effort,
            owner_human_id=owner_human_id,
        )
        if target_route is None:
            return target_id
        connections = dict(core.profile.get("connections", {}))
        if target_id in connections:
            if connections[target_id] != target_route:
                raise PermissionError("Derived model connection conflict")
            return target_id
        connections[target_id] = target_route
        core._save_profile({**core.profile, "connections": connections})
        return target_id
