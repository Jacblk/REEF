"""Reclaim completed independent Core turns without advancing any effect."""

import json

from reef._foundation import canonical, digest
from reef.brains._impl import transcripts


def _candidates(db, context, member, successor):
    # Preserve the current turn for events and working context, including the
    # last readable result of a previous generation. A read is never an ACK.
    return db.execute("""
        SELECT o.operation_key, o.operation_id, o.generation
        FROM bindings b JOIN operations newer ON newer.operation_key=b.active_key
        JOIN operations o ON o.member_id=b.member_id AND o.generation=b.generation
        WHERE b.member_id=? AND b.active_key=? AND newer.member_id=b.member_id
          AND newer.generation=b.generation AND newer.action='submit'
          AND newer.state='completed' AND newer.phase='settled'
          AND o.rowid<newer.rowid AND o.caller=? AND o.scope=?
          AND o.action='submit' AND o.state='completed' AND o.phase='settled'
          AND o.prompt IS NOT NULL AND o.result IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM transcript_retention t WHERE t.operation_key=o.operation_key)
          AND NOT EXISTS (SELECT 1 FROM operations c WHERE c.target_key=o.operation_key AND c.phase!='settled')
          AND NOT EXISTS (SELECT 1 FROM permissions p WHERE p.operation_key=o.operation_key AND p.resolved=0)
    """, (member, successor, context.principal, context.scope)).fetchall()


def _independent(document):
    if (not isinstance(document, dict) or document.get("state") != "completed"
            or document.get("phase") != "complete" or document.get("output_reclaimed")
            or document.get("transcript_expired") or document.get("transcript_expires") is not None
            or ("memory" in document and "transcript_expires" not in document)
            or not document.get("steps") or document["steps"][-1].get("phase") != "completed"
            or not transcripts.settled(document)):
        return False
    for item in document["steps"] + document["calls"]:
        if item.get("dispatch_admitted") and item.get("dispatch_reported") != "settled":
            return False
    # A completed model response can still describe an unconfirmed guest effect.
    return all((item.get("result") or {}).get("status") in {"known", "rejected"}
               for item in document["calls"])


def _release(db, context, member, row):
    key = row["operation_key"]
    events = db.execute("SELECT sequence,payload FROM events WHERE operation_key=? ORDER BY sequence",
                        (key,)).fetchall()
    if not events:
        return False
    # The harness names every final chunk with its original turn key, even
    # after an authorized connection repair. Verify the complete association.
    first = json.loads(events[0]["payload"])
    if not isinstance(first, dict) or not isinstance(first.get("item_id"), str):
        return False
    turn = first["item_id"].partition("-")[0]
    saved = db.execute("SELECT identity,document FROM harness.turns WHERE turn_key=? AND state='completed'",
                       (turn,)).fetchone()
    if not saved:
        return False
    identity = json.loads(saved["identity"])
    if (not isinstance(identity, list) or len(identity) != 7 or digest(identity) != turn
            or identity[:4] != [context.principal, context.scope, member, row["generation"]]
            or identity[-1] != row["operation_id"]):
        return False
    document = json.loads(saved["document"])
    if not _independent(document):
        return False
    replacements, pieces = [], []
    for index, event in enumerate(events):
        payload = json.loads(event["payload"])
        if (not isinstance(payload, dict) or payload.get("kind") != "output"
                or payload.get("item_id") != f"{turn}-{index}" or not isinstance(payload.get("text"), str)):
            return False
        pieces.append(payload.pop("text"))
        payload["output_reclaimed"] = True
        replacements.append((canonical(payload), event["sequence"]))
    if "".join(pieces) != document.get("final"):
        return False
    # Drop redundant delivery text and superseded working context only.
    # Keep tool observations and any original compaction audit snapshots.
    document["final"] = ""
    document["output_reclaimed"] = True
    document["context"] = []
    document.pop("context_segments", None)
    if not document.get("compaction_policy"):
        document["steps"][-1].pop("output", None)
    db.execute("UPDATE harness.turns SET document=? WHERE turn_key=?", (canonical(document), turn))
    db.executemany("UPDATE events SET payload=? WHERE sequence=?", replacements)
    db.execute("UPDATE operations SET prompt=NULL,answer=NULL WHERE operation_key=?", (key,))
    return True


def reclaim(root, harness_root, context, member, successor, settled):
    with transcripts.database(root, "brains.sqlite") as db:
        # Never take the resource lock while holding a journal write lock.
        eligible = {row["operation_key"] for row in _candidates(db, context, member, successor)
                    if settled(row["operation_id"])}
        if not eligible:
            return 0
        db.execute("ATTACH DATABASE ? AS harness", (transcripts.private_uri(harness_root, "harness.sqlite"),))
        db.execute("PRAGMA harness.synchronous=FULL")
        db.execute("PRAGMA harness.secure_delete=ON")
        if (db.execute("PRAGMA main.user_version").fetchone()[0] != 1
                or db.execute("PRAGMA harness.user_version").fetchone()[0] not in (2, 3, 4)):
            return 0
        # SQLite's cross-file atomic commit requires rollback journals.
        for name in ("main", "harness"):
            if db.execute(f"PRAGMA {name}.journal_mode").fetchone()[0] not in {"delete", "truncate", "persist"}:
                return 0
        with db:
            db.execute("BEGIN IMMEDIATE")
            return sum(_release(db, context, member, row) for row in _candidates(db, context, member, successor)
                       if row["operation_key"] in eligible)
