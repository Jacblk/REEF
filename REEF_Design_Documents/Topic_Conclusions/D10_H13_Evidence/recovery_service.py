"""One synthetic service for H13. The separate checkpoint survives a service-store restore."""

import hashlib
import json
import sqlite3
import sys
from contextlib import closing, contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "D10_H12_Evidence"))
import access
import fixture
import variants


def unknown():
    return {"status": "Outcome unknown."}


def fingerprints(conn):
    """H12's whole-store digest, plus the facts needed to authorize reads during a hold."""
    content = {}
    for name, in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
        table = '"' + name.replace('"', '""') + '"'
        content[name] = [tuple(r) for r in conn.execute("SELECT * FROM " + table + " ORDER BY rowid")]
    visibility = {k: content[k] for k in ("grants", "settings", "issuer", "queue_entries")}
    # Offer state is under repair. Its parties, original terms and all three deadlines
    # must still match before a party can inspect or present evidence.
    visibility["offer_bindings"] = [
        tuple(r) for r in conn.execute(
            "SELECT id,terms,inviter,invitee,valid_end,lookup_end,custody_end FROM offers ORDER BY id"
        )
    ]
    return tuple(hashlib.sha256(fixture.encode(x)).hexdigest() for x in (content, visibility))


class Service:
    def __init__(self, root):
        self.root = Path(root)
        self.db = self.root / "service" / "service.sqlite"
        self.checkpoint = self.root / "witness" / "checkpoint.sqlite"

    @classmethod
    def provision(cls, root):
        """Bootstrap once. Opening an existing installation only uses __init__."""
        service = cls(root)
        service.checkpoint.parent.mkdir(parents=True, exist_ok=False)
        fixture.new_fixture(service.db.parent)
        variants.init_replacement(service.db)
        with closing(fixture.connect(service.db)) as data:
            data.execute("INSERT INTO grants VALUES ('B','I1','reconcile',40,1)")
            data.execute("BEGIN")
            digest, visibility = fingerprints(data)
        with closing(sqlite3.connect(service.checkpoint)) as witness:
            witness.execute("PRAGMA synchronous=FULL")
            witness.execute("CREATE TABLE anchor (slot INTEGER PRIMARY KEY CHECK (slot=1), "
                            "generation INTEGER NOT NULL, pending INTEGER NOT NULL, "
                            "digest TEXT NOT NULL, visibility TEXT NOT NULL)")
            witness.execute("INSERT INTO anchor VALUES(1, 0, 0, ?, ?)", (digest, visibility))
            witness.commit()
        return service

    @contextmanager
    def _gate(self):
        # mode=rw prevents accidentally trusting a freshly created checkpoint on restart.
        url = self.checkpoint.resolve().as_uri() + "?mode=rw"
        with closing(sqlite3.connect(url, uri=True, isolation_level=None, timeout=15)) as gate:
            gate.row_factory = sqlite3.Row
            gate.execute("PRAGMA synchronous=FULL")
            gate.execute("BEGIN IMMEDIATE")
            row = gate.execute("SELECT generation,pending,digest,visibility FROM anchor WHERE slot=1").fetchone()
            if row is None:
                raise sqlite3.DatabaseError("Checkpoint row missing")
            yield gate, row

    def _fingerprints(self):
        with closing(fixture.connect(self.db, readonly=True)) as conn:
            conn.execute("BEGIN")
            return fingerprints(conn)

    @staticmethod
    def _reason(anchor, actual):
        if anchor["pending"]:
            return "write pending"
        if anchor["digest"] != actual:
            return "checkpoint mismatch"
        return "current"

    def inspect(self):
        """Observer-only. No held flag is written to the restored service store."""
        try:
            with self._gate() as (_, anchor):
                actual, visibility = self._fingerprints()
                reason = self._reason(anchor, actual)
                return {"held": reason != "current", "reason": reason,
                        "generation": anchor["generation"], "expected_digest": anchor["digest"],
                        "actual_digest": actual, "visibility_matches": visibility == anchor["visibility"]}
        except sqlite3.Error:
            return {"held": True, "reason": "checkpoint unavailable",
                    "expected_digest": None, "actual_digest": None, "generation": None}

    def _grants(self, actor, scopes, tick):
        with closing(fixture.connect(self.db, readonly=True)) as data:
            return all(fixture.granted(data, actor, "I1", scope, tick) for scope in scopes)

    def status(self, actor="A", tick=10, kind="decision"):
        if kind not in ("decision", "delivery"):
            return dict(fixture.DENIED)
        try:
            with self._gate() as (_, anchor):
                actual, visibility = self._fingerprints()
                if (anchor["pending"] or visibility != anchor["visibility"]
                        or not self._grants(actor, ["status"], tick)):
                    return dict(fixture.DENIED)
                if kind == "decision" and self._reason(anchor, actual) != "current":
                    return unknown()
                sessions = access.SessionStore()
                return access.query(self.db, sessions, sessions.issue(actor), kind=kind, tick=tick)
        except sqlite3.Error:
            return dict(fixture.DENIED)

    def _write(self, actor, scopes, tick, operation):
        """Persist pending before H12's commit. An interrupted writer fences later calls."""
        try:
            with self._gate() as (gate, anchor):
                actual, visibility = self._fingerprints()
                if visibility != anchor["visibility"] or not self._grants(actor, scopes, tick):
                    return dict(fixture.DENIED)
                if self._reason(anchor, actual) != "current":
                    return unknown()
                gate.execute("UPDATE anchor SET pending=1 WHERE slot=1")
                gate.commit()
                # Other processes now see pending. Only this call can finalize its
                # generation. A process lost between these two commits leaves a hold.
                reply = operation()
                gate.execute("BEGIN IMMEDIATE")
                new_digest, new_visibility = self._fingerprints()
                updated = gate.execute(
                    "UPDATE anchor SET pending=0,generation=generation+?,digest=?,visibility=? "
                    "WHERE slot=1 AND generation=? AND pending=1 AND digest=?",
                    (int(actual != new_digest), new_digest, new_visibility,
                     anchor["generation"], anchor["digest"]),
                )
                if updated.rowcount != 1:
                    return unknown()
                gate.commit()
                return reply
        except sqlite3.Error:
            return unknown()

    def accept(self, actor="standing", tick=8):
        return self._write(actor, ["accept"], tick, lambda: fixture.decide(self.db, actor, tick=tick))

    def replace(self, actor="A", tick=10):
        return self._write(actor, ["status", "replace"], tick, lambda: variants.replace(self.db, actor, tick))

    def admit(self, actor="A", invitation="I3", tick=10):
        # This probe exposes A's one additional ordinary invitation under its
        # existing contact settings; the actual admission still checks H12 policy.
        if actor != "A" or invitation != "I3":
            return dict(fixture.DENIED)
        return self._write(actor, ["status"], tick, lambda: fixture.queue(self.db, actor, invitation, "v1", tick))

    def reconcile(self, receipt, actor="B", tick=10):
        """Restore a missing original only when the complete candidate matches the durable witness."""
        try:
            with self._gate() as (_, anchor), closing(fixture.connect(self.db)) as data:
                data.execute("BEGIN IMMEDIATE")
                actual, visibility = fingerprints(data)
                if visibility != anchor["visibility"] or not fixture.granted(data, actor, "I1", "reconcile", tick):
                    return dict(fixture.DENIED)
                if anchor["pending"]:
                    return unknown()
                offer = data.execute("SELECT * FROM offers WHERE id='I1'").fetchone()
                key = data.execute("SELECT key_hex FROM issuer").fetchone()
                if not offer or not key or not isinstance(receipt, dict):
                    return unknown()
                if not (fixture.offline_verify(bytes.fromhex(key[0]), receipt, "I1", offer["terms"])
                        and receipt["action"] == "accept" and receipt["commitment"] == "C1"):
                    return unknown()
                original = fixture.encode(receipt).decode()
                if actual == anchor["digest"]:
                    stored = data.execute("SELECT receipt FROM decisions WHERE id='I1'").fetchone()
                    if stored and stored[0] == original:
                        return {"status": "Original decision already present.", "commitment": "C1"}
                    return unknown()
                if offer["state"] != "open":
                    return unknown()
                data.execute("INSERT INTO commitments VALUES ('I1',?)", (receipt["commitment"],))
                data.execute("INSERT INTO decisions VALUES ('I1',?)", (original,))
                data.execute("UPDATE offers SET state='accepted' WHERE id='I1'")
                if fingerprints(data)[0] != anchor["digest"]:
                    return unknown()  # close rolls back the uncommitted candidate
                data.commit()
                return {"status": "Original decision recovered.", "operation": receipt["operation"],
                        "commitment": receipt["commitment"]}
        except sqlite3.Error:
            return unknown()
