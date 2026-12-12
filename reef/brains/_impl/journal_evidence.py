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


def separate(db, key, document):
    """Write immutable parts in the same transaction as their references."""
    if document.get("transcript_expired") or document.get("settings", {}).get("max_journal_bytes", 0) is not None:
        return
    for section, position, entry, fields in _parts(document):
        if "audit_hash" in entry:
            continue
        payload = {name: entry[name] for name in fields if name in entry}
        if not payload:
            continue
        db.execute("INSERT INTO turn_audit VALUES (?,?,?,?)", (key, section, position, canonical(payload)))
        entry["audit_hash"] = digest(payload)
        for name in payload:
            del entry[name]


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


def expire(db, key):
    # Maintenance can run on a pre-upgrade store before a backend is opened.
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='turn_audit'").fetchone():
        db.execute("DELETE FROM turn_audit WHERE turn_key=?", (key,))
