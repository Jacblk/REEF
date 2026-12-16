"""Project one human's connection at a time, without exposing raw provider responses."""

from reef._foundation import canonical, digest
from reef.brains import AuthRequired, ContextCompactionPolicy, ModelStepError, RefreshUnknown


ACTIONS = {
    "connection_models": {"connection_id"},
    "connection_policy": {"connection_id"},
    "connection_configure": {"connection_id", "expected_revision", "kind", "changes"},
}


def _reply(status, result=None, reason=None):
    return {"status": status, "result": result, "reason": reason}


def _read(core, key, route):
    status = core.compaction_status()
    context = status.get("connections", {}).get(key)
    if context is not None:
        context = {k: v for k, v in context.items() if k not in {"metadata", "endpoint", "provider", "model"}}
    visible = {"connection_id": key, "model": route["model"], "request": core.request_policy(key),
               "context": context, "window_override": core.profile.get("context_windows", {}).get(key)}
    return {**visible, "revision": digest(visible)}


def _catalog(core, key, offset):
    if type(offset) is not int or offset < 0:
        raise ValueError("Invalid catalog offset")
    rows = core.model_access(key).catalog()
    if not isinstance(rows, list):
        raise ModelStepError("model_catalog_unavailable")
    size = 0
    page = {"models": []}
    for i, item in enumerate(rows[offset:], offset):
        slug = item["slug"]
        name = item.get("display_name") or slug
        if any(type(v) is not str or not v.isprintable() or not 1 <= len(v) <= 256 for v in (slug, name)):
            raise ModelStepError("model_catalog_unavailable")
        row = {"slug": slug, "display_name": name}
        size += len(canonical(row)) + 1
        if size > 65536:
            page["next_offset"] = i
            break
        page["models"].append(row)
    return _reply("known", page)


def _change(core, key, route, kind, changes):
    if type(changes) is not dict:
        raise ValueError("Invalid model settings")
    if kind == "request":
        if not changes or changes.keys() - core.request_policy(key).keys():
            raise ValueError("Unknown request policy field")
        core.configure_request(key, **changes)
        return
    if kind == "disable" and not changes:
        core.configure_compaction(connection_id=key, policy=None)
        return
    if kind == "manual" and set(changes) == {"window"}:
        core.configure_compaction(connection_id=key, policy=ContextCompactionPolicy(changes["window"]),
                                   context_window_overrides={route["model"]: changes["window"]})
        return
    if kind == "catalog" and set(changes) <= {"window"} and route["auth_method"] != "oauth":
        overrides = {route["model"]: changes["window"]} if "window" in changes else None
        core.configure_compaction(connection_id=key, context_window_overrides=overrides)
        return
    raise ValueError("Select one context policy")


def handle(service, actor, action, args):
    core = service.core
    key = args["connection_id"]
    try:
        route = core.connection(key, actor_human_id=actor)
        if action == "connection_models":
            if route["auth_method"] == "oauth":
                return _reply("rejected", reason="subscription_account_required")
            return _catalog(core, key, args.get("offset", 0))
        if action == "connection_policy":
            return _reply("known", _read(core, key, route))
        # A catalog lookup can block. Never hold the execution or snapshot lock over it.
        if not service._policy_change.acquire(blocking=False):
            return _reply("rejected", reason="connection_policy_busy")
        try:
            if _read(core, key, route)["revision"] != args["expected_revision"]:
                return _reply("rejected", reason="stale_connection_policy")
            _change(core, key, route, args["kind"], args["changes"])
            return _reply("known", _read(core, key, route))
        finally:
            service._policy_change.release()
    except ModelStepError as error:
        return _reply("rejected", reason=error.reason)
    except (RefreshUnknown, AuthRequired):
        return _reply("rejected", reason="model_access_required")
