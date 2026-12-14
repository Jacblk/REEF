"""Connection-scoped context choices and the read-only legacy model-name projection."""

from dataclasses import asdict, replace

from reef.brains import AuthRequired, ContextCompactionPolicy, ModelStepError, RefreshUnknown
from reef.brains.contracts import valid_model_name
from reef.capabilities.contracts import json_copy


AUTO = object()


def _by_model(profile):
    result = {}
    for key, connection in profile.get("connections", {}).items():
        if type(connection) is dict and type(connection.get("model")) is str:
            result.setdefault(connection["model"], []).append(key)
    return result


def _policy(entry):
    if (type(entry) is not dict or set(entry) != {"policy", "metadata"} or type(entry["policy"]) is not dict
            or type(entry["metadata"]) is not dict or type(entry["metadata"].get("source")) is not str
            or not entry["metadata"]["source"]):
        raise ValueError("Invalid model context policy")
    return ContextCompactionPolicy(**entry["policy"]), json_copy(entry["metadata"])


def upgrade_legacy(profile):
    """Read even the v1 profiles that were writable but rejected on restart."""
    if {"context_policies", "context_windows", "unresolved_context", "request_policies"} & profile.keys():
        raise ValueError("Unexpected connection policies in legacy bootstrap")
    configured = profile.pop("context_compaction", None)
    overrides = profile.pop("context_compaction_overrides", {})
    if configured is not None and (
            type(configured) is not dict or set(configured) != {"version", "models"}
            or type(configured["version"]) is not int or configured["version"] != 2
            or type(configured["models"]) is not dict or not configured["models"]):
        raise ValueError("Invalid core context compaction configuration")
    if type(overrides) is not dict:
        raise ValueError("Invalid context window overrides")
    routes = _by_model(profile)
    for section, entries in (("context_policies", configured["models"] if configured else {}),
                             ("context_windows", overrides)):
        for model, entry in entries.items():
            if not valid_model_name(model, allow_slash=True) or model not in routes:
                raise ValueError("Context policy requires a registered model")
            if section == "context_policies":
                _policy(entry)
            else:
                ContextCompactionPolicy(context_window_tokens=entry)
            if len(routes[model]) != 1:
                # A shared old policy does not identify which endpoint was queried.
                profile.setdefault("unresolved_context", {}).setdefault(model, {})[section] = entry
                continue
            profile.setdefault(section, {})[routes[model][0]] = entry
    return profile


def validate(profile):
    routes = profile.get("connections", {})
    _legacy_windows(profile)
    for key, entry in profile.get("context_policies", {}).items():
        if key not in routes:
            raise ValueError("Unregistered context policy")
        _policy(entry)
    for key, window in profile.get("context_windows", {}).items():
        if key not in routes:
            raise ValueError("Unregistered context window")
        ContextCompactionPolicy(context_window_tokens=window)


def selected(profile, key):
    entry = profile.get("context_policies", {}).get(key)
    return _policy(entry) if entry is not None else None


def _legacy_windows(profile):
    """Keep the old values inspectable without treating them as verified."""
    windows = {}
    if not profile.get("unresolved_context"):
        return windows
    routes = _by_model(profile)
    for model, entries in profile["unresolved_context"].items():
        if (len(routes.get(model, ())) < 2 or type(entries) is not dict or not entries
                or entries.keys() - {"context_policies", "context_windows"}):
            raise ValueError("Invalid ambiguous context policy")
        windows[model] = values = {}
        if "context_policies" in entries:
            values["policy_tokens"] = _policy(entries["context_policies"])[0].context_window_tokens
        if "context_windows" in entries:
            window = entries["context_windows"]
            ContextCompactionPolicy(context_window_tokens=window)
            values["override_tokens"] = window
    return windows


def unresolved(profile):
    policies = profile.get("context_policies", {})
    routes = _by_model(profile)
    return sorted(model for model in profile.get("unresolved_context", {})
                  if any(key not in policies for key in routes[model]))


def status(profile):
    routes = _by_model(profile)
    connections, models = {}, {}
    windows = profile.get("context_windows", {})
    result = {"enabled": bool(profile.get("context_policies"))}
    if profile.get("unresolved_context"):
        result["legacy_windows"] = _legacy_windows(profile)
        if pending := unresolved(profile):
            result["unresolved_legacy_models"] = pending
    if windows:
        overrides = {model: windows[ids[0]] for model, ids in routes.items()
                     if len(ids) == 1 and ids[0] in windows}
        if overrides:
            result["context_window_overrides"] = overrides
        if len(overrides) != len(windows):
            result["connection_window_overrides"] = dict(windows)
    if result["enabled"]:
        for key, entry in profile["context_policies"].items():
            policy, metadata = _policy(entry)
            connection = profile["connections"][key]
            model = connection["model"]
            fields = {**asdict(policy), "trigger_tokens": policy.trigger_tokens,
                      "usable_tokens": policy.usable_tokens, "metadata": metadata}
            connections[key] = {"provider": connection["provider"], "endpoint": connection["endpoint"],
                                "model": model, **fields}
            if len(routes[model]) == 1:
                models[model] = fields
        result.update(version=2, connections=connections, models=models)
    return result


def _entry(policy, window, discover):
    if policy is AUTO:
        metadata = json_copy(discover())
        if type(metadata) is not dict or type(metadata.get("source")) is not str or not metadata["source"]:
            raise ValueError("Model context metadata is unavailable")
        chosen = ContextCompactionPolicy(**{name: metadata[name] for name in (
            "context_window_tokens", "auto_compact_token_limit", "effective_context_window_percent",
            "max_input_tokens", "retained_history_tokens") if name in metadata})
    else:
        chosen = policy
        metadata = {"source": "trusted_operator", **asdict(policy)}
    if window is not None:
        if policy is AUTO:
            maximum = metadata.get("max_context_window_tokens", chosen.context_window_tokens)
            if type(maximum) is not int or window > maximum:
                raise ValueError("The context window override exceeds the model catalog maximum")
        chosen = replace(chosen, context_window_tokens=window,
                         max_input_tokens=min(chosen.max_input_tokens, window) if chosen.max_input_tokens else None,
                         auto_compact_token_limit=min(chosen.auto_compact_token_limit, window)
                         if chosen.auto_compact_token_limit else None)
        metadata = {"source": "trusted_operator", "catalog": metadata,
                    "selected_context_window_tokens": window}
    return {"policy": asdict(chosen), "metadata": metadata}


def update(profile, policy, overrides, keys, discover):
    if policy is not AUTO and policy is not None and type(policy) is not ContextCompactionPolicy:
        raise ValueError("A trusted context compaction policy is required")
    policies = dict(profile.get("context_policies", {}))
    windows = dict(profile.get("context_windows", {}))
    if overrides is not None:
        if type(overrides) is not dict:
            raise ValueError("A context window override patch must be a mapping")
        routes = _by_model(profile)
        for model, window in overrides.items():
            matches = [key for key in routes.get(model, ()) if key in keys]
            if len(matches) != 1:
                raise ValueError("A context window override requires one matching connection")
            if window is None:
                windows.pop(matches[0], None)
            else:
                ContextCompactionPolicy(context_window_tokens=window)
                windows[matches[0]] = window
    for key in keys:
        if policy is None:
            policies.pop(key, None)
        else:
            policies[key] = _entry(policy, windows.get(key), lambda: discover(key))
    return {**profile, "context_policies": policies, "context_windows": windows}


def refresh(profile, discover):
    """Stage trusted per-route refreshes without losing an independent success."""
    policies = dict(profile.get("context_policies", {}))
    windows = profile.get("context_windows", {})
    report = {"refreshed": [], "retained": [], "unavailable": []}
    for key in profile.get("connections", {}):
        try:
            value = _entry(AUTO, windows.get(key), lambda: discover(key))
            _policy(value)
        except (AuthRequired, RefreshUnknown, ModelStepError, ValueError, TypeError, OSError):
            # Do not expose catalog diagnostics or use a different credential.
            report["retained" if key in policies else "unavailable"].append(key)
        else:
            report["refreshed"].append(key)
            policies[key] = value
    return {**profile, "context_policies": policies}, report
