"""Lossless Brain receipts. Only the public connection snapshot is shared."""

import json
import shutil

from reef._foundation import canonical, digest
from reef.brains.contracts import TERMINAL


_PREFIX = "receipt/1:"
_FINAL = TERMINAL | {"ready"}
_LEGACY = """phase='settled' AND state IN ('completed','failed','cancelled','ready')
             AND substr(result,1,1)='{'"""


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS receipt_profiles (
        fingerprint TEXT PRIMARY KEY, profile TEXT NOT NULL) WITHOUT ROWID""")
    # These indexes follow pending work and retained context, not lifetime
    # receipt count. In particular rebind only needs to look for live work.
    db.execute("""CREATE INDEX IF NOT EXISTS pending_operations
        ON operations(member_id,generation) WHERE phase!='settled'""")
    db.execute("""CREATE INDEX IF NOT EXISTS pending_controls
        ON operations(target_key,action) WHERE phase!='settled'""")
    db.execute("""CREATE INDEX IF NOT EXISTS retained_history
        ON operations(member_id,generation)
        WHERE action='submit' AND state='completed' AND prompt IS NOT NULL""")
    db.execute("CREATE INDEX IF NOT EXISTS legacy_receipts ON operations(member_id) WHERE " + _LEGACY)


def encode(db, result):
    """Keep unresolved snapshots self-contained. Use the transaction that settles the effect."""
    if result["operation_state"] not in _FINAL:
        return canonical(result)
    brain = result["brain"]
    profile = brain["connection"]
    fingerprint = digest(profile)
    stored = canonical(profile)
    db.execute("INSERT OR IGNORE INTO receipt_profiles VALUES (?,?)", (fingerprint, stored))
    if db.execute("SELECT profile FROM receipt_profiles WHERE fingerprint=?", (fingerprint,)).fetchone()[0] != stored:
        # A damaged shared copy cannot establish old outcomes. Preserve this
        # independently observed result inline without altering the old proof.
        return canonical(result)
    # Operation identity, member, generation and outcome already live on the
    # row. A control's observed brain state can differ from its own outcome.
    fields = {k: brain[k] for k in ("state", "session_id", "turn_id", "usage", "reason") if brain[k] is not None}
    extra = {k: v for k, v in result.items() if k not in ("brain", "operation_state")}
    return _PREFIX + canonical([fingerprint, fields, extra])


def decode(db, operation):
    saved = operation["result"]
    if not saved.startswith(_PREFIX):
        return json.loads(saved)
    fingerprint, fields, extra = json.loads(saved[len(_PREFIX):])
    row = db.execute("SELECT profile FROM receipt_profiles WHERE fingerprint=?", (fingerprint,)).fetchone()
    if row is None or digest(profile := json.loads(row[0])) != fingerprint:
        raise ValueError("Original receipt profile unavailable")
    brain = {"member_id": operation["member_id"], "generation": operation["generation"],
             "connection": profile, "session_id": None, "turn_id": None, "usage": None, "reason": None, **fields}
    return {"brain": brain, "operation_state": operation["state"], **extra}


def purge_profiles(db, member_id):
    """Remove only shared snapshots exclusively referenced by the departing member."""
    owned, others = set(), set()
    for owner, result in db.execute("SELECT member_id, result FROM operations WHERE result LIKE ?",
                                    (_PREFIX + "%",)):
        fingerprint, _, _ = json.loads(result[len(_PREFIX):])
        (owned if owner == member_id else others).add(fingerprint)
    db.executemany("DELETE FROM receipt_profiles WHERE fingerprint=?", ((key,) for key in owned - others))


def compact_legacy(db, member_id, root, headroom):
    """Upgrade a small batch on new work. Never rewrite unresolved requests on open or lookup."""
    rows = db.execute("SELECT operation_key,member_id,generation,state,result FROM operations "
                      "WHERE member_id=? AND " + _LEGACY + " LIMIT 64", (member_id,)).fetchall()
    if not rows:
        return
    try:
        free = shutil.disk_usage(root).free
    except (OSError, AttributeError, NotImplementedError):
        return
    if type(free) is not int or free < headroom:
        return
    for row in rows:
        try:
            original = json.loads(row["result"])
            compact = encode(db, original)
            # Leave unfamiliar snapshots intact, including any extra fields.
            if not compact.startswith(_PREFIX) or decode(db, {**row, "result": compact}) != original:
                continue
        except (KeyError, ValueError, TypeError):
            continue
        db.execute("UPDATE operations SET result=? WHERE operation_key=?", (compact, row["operation_key"]))
