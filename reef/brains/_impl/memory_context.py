"""Trusted context lineage, independent of model text and provider protocols."""

from copy import deepcopy

from reef._foundation import canonical, digest


MUTABLE = {"head", "source_epoch", "records", "selection", "eligible_dependencies", "required_unavailable"}


def tokens(values):
    if type(values) is not list or any(type(value) is not str or not value for value in values):
        raise ValueError("Invalid trusted context dependencies")
    return sorted(set(values))


def validate(prepared):
    if (type(prepared) is not dict or set(prepared) != {"items", "manifest"}
            or type(prepared["items"]) is not list or type(prepared["manifest"]) is not dict):
        raise ValueError("Unsupported memory projection")
    manifest = prepared["manifest"]
    if (manifest.get("version") != 2 or type(manifest.get("selection")) is not list
            or len(manifest["selection"]) != len(prepared["items"])
            or type(manifest.get("records")) is not list
            or type(manifest.get("required_unavailable")) is not list):
        raise ValueError("Memory projection has no supported lineage")
    eligible = set(tokens(manifest["eligible_dependencies"]))
    for selected in manifest["selection"]:
        if (type(selected) is not dict or selected.get("requirement") not in {"required", "optional"}
                or selected.get("mode") not in {"current", "exact"}
                or not set(tokens(selected["dependencies"])) <= eligible):
            raise ValueError("Invalid selected memory lineage")
    return prepared


def binding(manifest):
    return {key: value for key, value in manifest.items() if key not in MUTABLE}


def selected_segments(prepared):
    return [{"kind": "memory", "items": [item], "dependencies": tokens(selected["dependencies"]),
             "required": selected["requirement"] == "required"}
            for item, selected in zip(prepared["items"], prepared["manifest"]["selection"])]


def flatten(segments):
    return [item for segment in segments for item in segment["items"]]


def dependencies(segments):
    return sorted({token for segment in segments for token in segment["dependencies"]})


def payload_manifest(document, purpose, deps=None):
    return {**document["memory"]["manifest"], "purpose": purpose,
            "dependencies": dependencies(document["context_segments"]) if deps is None else tokens(deps)}


def positions(segments):
    return [segment for segment in segments for _ in segment["items"]]


def projected(segments, indices):
    indexed = positions(segments)
    items = flatten(segments)
    result = []
    for index in indices:
        source = indexed[index]
        if result and result[-1].get("source") == id(source):
            result[-1]["items"].append(items[index])
        else:
            result.append({**source, "items": [items[index]], "source": id(source)})
    for segment in result:
        segment.pop("source", None)
    return result


def _current_model(segment, calls, eligible):
    """Keep independent call pairs only if all inherited lineage is known."""
    items = segment["items"]
    ids = {part["call_id"] for part in items if part.get("type") == "function_call"}
    results = {part["call_id"] for part in items if part.get("type") == "function_call_output"}
    if not results or not results <= ids or not ids <= calls.keys():
        return None
    base, classified, removed, retained = set(), set(), set(), set()
    for identifier in ids:
        call = calls[identifier]
        if call.get("context_step") != segment["step"] or "dependencies" not in call:
            return None
        base.update(call["dependencies"])
        if identifier in results:
            if "observation_dependencies" not in call:
                return None
            extra = set(call["observation_dependencies"])
            classified.update(extra)
            if extra <= eligible:
                retained.update(extra)
            else:
                removed.add(identifier)
    # Compacted, legacy or partially classified lineage cannot be split.
    if (not base <= eligible or base | classified != set(segment["dependencies"])
            or not removed or removed == ids):
        return None
    return {**segment, "dependencies": sorted(base | retained),
            "items": [part for part in items if part.get("call_id") not in removed]}


def rebuild(document, prepared, select=None):
    """Refresh selected memory and remove observations with stale lineage."""
    previous = document["memory"]["manifest"]
    if binding(previous) != binding(prepared["manifest"]):
        raise ValueError("Original memory recipient or profile changed")
    eligible = set(prepared["manifest"]["eligible_dependencies"])
    segments = document["context_segments"]
    calls = {item["call_id"]: item for item in document["calls"]}
    retained = []
    for segment in segments:
        if segment["kind"] == "memory":
            continue
        if set(segment["dependencies"]) <= eligible:
            retained.append(segment)
        elif segment["kind"] == "model" and (current_model := _current_model(segment, calls, eligible)):
            retained.append(current_model)
    current = selected_segments(prepared) + retained
    retained_steps = {segment.get("step") for segment in retained}
    for item in document["calls"]:
        if item["phase"] == "queued" and (not set(item["dependencies"]) <= eligible
                                            or item["context_step"] not in retained_steps):
            item.update(phase="complete", result={"status": "rejected", "reason": "memory_dependency_invalidated"},
                        invalidated=True)
    # Preserve original identities independently of the protocol group.
    # An unknown is never promoted to success or permission to replay it.
    present = {segment.get("operation_id") for segment in current if segment["kind"] == "operation"}
    # An intact guest warning already carries the trusted ID and no-retry
    # instruction. Preserve an independent fact if projection removed either.
    for segment in retained:
        if segment["kind"] != "model":
            continue
        for part in segment["items"]:
            if part.get("type") != "function_call_output":
                continue
            call = calls.get(part["call_id"])
            if (call and call.get("context_step") == segment["step"]
                    and (call.get("result") or {}).get("status") == "unknown"
                    and call["operation_id"] in part["output"] and "do_not_retry" in part["output"]):
                present.add(call["operation_id"])
    for item in document["calls"]:
        if (item["phase"] == "complete" and item.get("reference") is not None
                and item.get("result", {}).get("status") in {"known", "unknown"} and item["operation_id"] not in present):
            status = item["result"]["status"]
            fact = {"type": "original_operation_status", "capability": item["binding"]["capability"],
                    "operation_id": item["operation_id"], "status": status}
            if status == "unknown":
                fact["do_not_retry"] = True
                if item["result"].get("reason") == "guest_command_pending":
                    fact["state"] = "pending"
            current.append({"kind": "operation", "operation_id": item["operation_id"], "dependencies": [],
                            "items": [{"role": "user", "content": canonical(fact)}]})
    if select is not None:
        current = select(current)
    changed = current != segments
    if changed:
        document.setdefault("context_archive", []).append({"segments": deepcopy(segments), "head": previous["head"]})
        document["context_segments"] = current
        document["context"] = flatten(current)
        document["context_usage"] = None
    document["memory"]["manifest"] = prepared["manifest"]
    if document["phase"] == "compaction_ready":
        plan = document["compactions"][-1]
        if digest(document["context"]) != plan["source_hash"]:
            plan["state"] = "invalidated"
            document["phase"] = "ready"
    return changed
