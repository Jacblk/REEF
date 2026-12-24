"""Keep finished audit payloads out of each rewrite of the active turn."""

import json

from reef._foundation import canonical, digest


def _parts(document):
    # Keep the latest step intact for output reclamation and tool progress.
    # Dispatch identities, phases and observations always stay on the live row.
    steps = document["steps"]
    for position in range(len(steps) - 1):
        step = steps[position]
        if step["phase"] in {"completed", "not_sent"}:
            yield "steps", position, step, ("input_items", "tools", "memory_manifest", "output")
    for position, plan in enumerate(document.get("compactions", ())):
        if plan.get("state") in {"completed", "invalidated"}:
            fields = tuple(k for k in plan if k not in {"state", "context_hash", "audit_hash"})
            yield "compactions", position, plan, fields
    for position, entry in enumerate(document.get("context_archive", ())):
        yield "context_archive", position, entry, ("segments",)


def separate(db, key, document, stored):
    """Write immutable parts in the same transaction as their references."""
    if document.get("transcript_expired") or document.get("settings", {}).get("max_journal_bytes", 0) is not None:
        return
    for section, position, entry, fields in _parts(document):
        if "audit_hash" in entry:
            continue
        compact = stored[section][position]
        payload = {name: compact[name] for name in fields if name in compact}
        if not payload:
            continue
        db.execute("INSERT INTO turn_audit VALUES (?,?,?,?)", (key, section, position, canonical(payload)))
        entry["audit_hash"] = compact["audit_hash"] = digest(payload)
        for name in payload:
            compact.pop(name, None)
            entry.pop(name, None)


def restore(db, key, document):
    """Reassemble a trusted inspection from one read snapshot."""
    for section, position, entry, _ in _parts(document):
        fingerprint = entry.pop("audit_hash", None)
        if fingerprint is None:
            continue
        row = db.execute("SELECT payload FROM turn_audit WHERE turn_key=? AND section=? AND position=?",
                         (key, section, position)).fetchone()
        if row is None or digest(payload := json.loads(row[0])) != fingerprint:
            raise ValueError("Original turn evidence unavailable")
        entry.update(payload)
    # Keep the historical inspection format without storing every accepted
    # summary input again. Failed or interrupted attempts do not advance it.
    for plan in document.get("compactions", ()):
        if "chunks" not in plan and "next_chunk" in plan:
            plan["chunks"] = [step["input_items"] for step in plan["steps"]
                              if step["phase"] == "completed"][:plan["next_chunk"]]


def _project(document, transform):
    """Map protocol items only in trusted journal fields, never inside user JSON."""
    def items(parts):
        return [transform(part) if part.get("type") == "function_call_output" else part for part in parts]

    def record(value):
        result = dict(value)
        for field in ("context", "input_items", "source_context", "retained_context", "pinned_context"):
            if field in value:
                result[field] = items(value[field])
        for field in ("context_segments", "segments", "source_segments"):
            if field in value:
                result[field] = [{**part, "items": items(part["items"])} for part in value[field]]
        if "groups" in value:
            result["groups"] = [items(group) for group in value["groups"]]
        for section in ("steps", "compactions", "context_archive"):
            if section in value:
                result[section] = [record(part) for part in value[section]]
        return result

    return record(document)


def pack_receipts(document, previous):
    """Build a small active row without changing the live protocol objects.

    Completed calls are immutable. Subsequent checkpoints only advance their
    dispatch reports. Finite legacy journals keep their original byte accounting.
    """
    if (not document.get("calls") or document.get("transcript_expired")
            or document.get("settings", {}).get("max_journal_bytes", 0) is not None):
        return document, []
    prior = previous.get("calls", ())
    fresh, references, calls = [], {}, []
    outputs = {}
    for part in document.get("context", ()):
        if part.get("type") == "function_call_output":
            name = part["call_id"]
            # Earlier turns can have used the same protocol ID. Never
            # substitute across such ambiguous history.
            outputs[name] = None if name in outputs else part.get("output")
    for index, call in enumerate(document["calls"]):
        if (call["phase"] != "complete" or not isinstance(call.get("result"), dict)
                or call.get("invalidated") or "receipt_hash" in call):
            calls.append(call)
            continue
        name = call["call_id"]
        old = prior[index] if index < len(prior) else {}
        fingerprint = old.get("receipt_hash")
        if fingerprint is not None:
            if old["operation_id"] != call["operation_id"] or old["call_id"] != name:
                raise ValueError("Tool receipt identity changed")
        else:
            payload = {"operation_id": call["operation_id"], "call_id": name, "result": call["result"]}
            value = outputs.get(name)
            if value is not None and value != canonical(call["result"]):
                payload["presentation"] = value
            fingerprint = digest(payload)
            fresh.append((index, canonical(payload)))
        calls.append({**call, "result": {"status": call["result"]["status"]}, "receipt_hash": fingerprint})
        if outputs.get(name) is not None:
            references[name] = fingerprint

    def compact(part):
        name = part["call_id"]
        if name not in references or part.get("output") != outputs[name]:
            return part
        return {**{field: value for field, value in part.items() if field != "output"},
                "receipt_hash": references[name]}

    stored = _project(document, compact)
    stored["calls"] = calls
    return stored, fresh


def restore_receipts(db, key, document):
    """Verify every referenced receipt in one snapshot before a resume or audit."""
    expected = {index: item for index, item in enumerate(document.get("calls", ())) if "receipt_hash" in item}
    if not expected:
        return
    outputs = {}
    for index, raw in db.execute("SELECT position,payload FROM turn_audit WHERE turn_key=? AND section='receipts'",
                                 (key,)):
        item = expected.pop(index, None)
        payload = json.loads(raw)
        if (item is None or digest(payload) != item["receipt_hash"]
                or payload["operation_id"] != item["operation_id"] or payload["call_id"] != item["call_id"]
                or payload["result"]["status"] != item["result"]["status"]):
            raise ValueError("Original tool receipt differs")
        item["result"] = payload["result"]
        outputs[item.pop("receipt_hash")] = (item["call_id"], payload.get("presentation") or canonical(item["result"]))
    if expected:
        raise ValueError("Original tool receipt unavailable")

    def restore_part(part):
        if "receipt_hash" in part:
            identity = part.pop("receipt_hash")
            if identity not in outputs or outputs[identity][0] != part.get("call_id") or "output" in part:
                raise ValueError("Original tool context differs")
            part["output"] = outputs[identity][1]
        return part

    document.update(_project(document, restore_part))


def expire(db, key):
    # Maintenance can run on a pre-upgrade store before a backend is opened.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='turn_audit'").fetchone():
        db.execute("DELETE FROM turn_audit WHERE turn_key=?", (key,))
