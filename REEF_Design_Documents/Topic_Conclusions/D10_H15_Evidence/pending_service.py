"""Recover a reserved I1 acceptance across loss of the external checkpoint link."""

import hashlib
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "D10_H14_Evidence"))
from external_service import Conflict, Service as ExternalService, Unavailable, fingerprints, fixture, unknown, unavailable_reply


class Service(ExternalService):
    """One original I1/v1 acceptance. All supported writers serialize on the H13 SQLite gate."""

    def __init__(self, root, branch):
        super().__init__(root, branch)
        self.journal = Path(root) / "attempt.sqlite"

    @classmethod
    def provision(cls, root, branch):
        service = super().provision(root, branch)
        service.journal.touch(mode=0o600, exist_ok=False)
        with closing(service._journal()) as conn:
            conn.execute("""CREATE TABLE attempt(
                slot INTEGER PRIMARY KEY CHECK(slot=1), branch TEXT NOT NULL,
                op TEXT NOT NULL, actor TEXT NOT NULL, tick INTEGER NOT NULL,
                generation INTEGER NOT NULL, base TEXT NOT NULL, base_visibility TEXT NOT NULL,
                target TEXT NOT NULL, target_visibility TEXT NOT NULL, receipt_sha TEXT NOT NULL,
                claim TEXT, rollback_completed INTEGER NOT NULL DEFAULT 0, resolved TEXT
            )""")
        return service

    def _journal(self):
        # Reopen only an existing journal. A missing capability must never be re-created.
        return fixture.connect(self.journal)

    def _attempt(self):
        with closing(self._journal()) as conn:
            return conn.execute("SELECT * FROM attempt WHERE slot=1").fetchone()

    def journal_info(self):
        """Privileged observer projection; the raw reservation capability is never returned."""
        try:
            row = self._attempt()
            if row is None:
                return {"recorded": False}
            return {"recorded": True, "operation": row["op"], "generation": row["generation"],
                    "rollback_completed": bool(row["rollback_completed"]), "resolved": row["resolved"],
                    "reservation_retained": row["claim"] is not None}
        except sqlite3.Error:
            return {"recorded": None, "reason": "attempt journal unavailable"}

    def _reason(self, local, external, digest):
        reason = super()._reason(local, external, digest)
        if reason != "current":
            return reason
        try:
            row = self._attempt()
        except sqlite3.Error:
            return "attempt journal unavailable"
        if row is not None and (row["branch"] != self.branch or row["resolved"] is None):
            return "write pending"
        return "current"

    def status(self, actor="A", tick=10, kind="decision"):
        if kind not in ("decision", "delivery"):
            return dict(fixture.DENIED)
        try:
            with self.local._gate() as (_, local):
                external = self.rpc("read")
                digest, visibility = self.local._fingerprints()
                if visibility != external["visibility"] or not self.local._grants(actor, ["status"], tick):
                    return dict(fixture.DENIED)
                if self._reason(local, external, digest) != "current" and kind == "decision":
                    return unknown()
                from recovery_service import access
                sessions = access.SessionStore()
                return access.query(self.db, sessions, sessions.issue(actor), kind=kind, tick=tick)
        except Unavailable:
            return unavailable_reply()
        except (Conflict, sqlite3.Error):
            return unknown()

    @staticmethod
    def _prepare_acceptance(data, actor, tick):
        """Check H12 prerequisites and stage its three original rows in a single transaction."""
        offer = data.execute("SELECT * FROM offers WHERE id='I1'").fetchone()
        policy = fixture.settings(data)
        if not offer or not fixture.granted(data, actor, "I1", "accept", tick):
            return dict(fixture.DENIED)
        if not all(policy[k] == "1" for k in
                   ("coverage_complete", "writer_settled", "decision_available", "verifier_available")):
            return unknown()
        if offer["state"] != "open" or offer["terms"] != "v1":
            return {"status": "Already decided."}
        if not 0 <= tick < offer["valid_end"]:
            return {"status": "Validity window closed."}
        if policy["resources_ready"] != "1" or policy["prerequisite_permission"] != "1":
            return {"status": "Acceptance prerequisites unavailable."}
        if actor != offer["invitee"] and (
            actor != policy["rule_delegate"] or policy["rule_active"] != "1" or
            (offer["inviter"], offer["invitee"], offer["terms"]) !=
            (policy["rule_inviter"], policy["rule_invitee"], policy["rule_terms"])
        ):
            return dict(fixture.DENIED)
        key = bytes.fromhex(data.execute("SELECT key_hex FROM issuer").fetchone()[0])
        proof = fixture.signed(key, dict(issuer="S", invitation="I1", terms="v1", actor=actor,
                              operation="accept-I1", action="accept", order=1, tick=tick, commitment="C1"))
        data.execute("INSERT INTO commitments VALUES ('I1','C1')")
        data.execute("INSERT INTO decisions VALUES ('I1',?)", (fixture.encode(proof).decode(),))
        data.execute("UPDATE offers SET state='accepted' WHERE id='I1'")
        return {"status": "Accepted on v1.", "receipt": proof}

    def accept(self, actor="standing", tick=8):
        return self.accept_interrupted(None, None, actor, tick)

    def accept_interrupted(self, cut, barrier, actor="standing", tick=8):
        if cut not in (None, "precommit", "postcommit"):
            raise ValueError("Invalid acceptance interruption point")
        try:
            with self.local._gate() as (gate, local), closing(fixture.connect(self.db)) as data:
                external = self.rpc("read")
                data.execute("BEGIN IMMEDIATE")
                base, vis = fingerprints(data)
                if vis != external["visibility"] or not fixture.granted(data, actor, "I1", "accept", tick):
                    return dict(fixture.DENIED)
                if self._reason(local, external, base) != "current":
                    return unknown()
                row = self._attempt()
                if row is not None:
                    if not fixture.granted(data, actor, "I1", "status", tick):
                        return dict(fixture.DENIED)
                    return self._resolution_reply(row["resolved"])
                reply = self._prepare_acceptance(data, actor, tick)
                if "receipt" not in reply:
                    return reply
                target, target_vis = fingerprints(data)
                claim = self._reserve(external)
                proof_sha = hashlib.sha256(fixture.encode(reply["receipt"])).hexdigest()
                with closing(self._journal()) as journal:
                    journal.execute("""INSERT INTO attempt(slot,branch,op,actor,tick,generation,
                        base,base_visibility,target,target_visibility,receipt_sha,claim)
                        VALUES (1,?,'accept-I1',?,?,?,?,?,?,?,?,?)""",
                        (self.branch, actor, tick, external["generation"], base, vis, target, target_vis,
                         proof_sha, claim))
                    if cut == "precommit":
                        barrier(cut)
                    # Ordinary acceptance rechecks its outstanding reservation before
                    # COMMIT. The optional barrier controls scheduling only.
                    try:
                        current = self.rpc("read")
                    except Unavailable:
                        data.rollback()
                        journal.execute("UPDATE attempt SET rollback_completed=1 WHERE slot=1")
                        raise
                    if not (current["pending"] and current["generation"] == external["generation"]
                            and current["digest"] == base and current["visibility"] == vis):
                        data.rollback()
                        journal.execute("UPDATE attempt SET rollback_completed=1 WHERE slot=1")
                        return unknown()
                    data.commit()
                    if cut == "postcommit":
                        barrier(cut)
                    self._finish(gate, external, claim, target, target_vis)
                    journal.execute("UPDATE attempt SET resolved='committed',claim=NULL WHERE slot=1")
                return reply
        except Unavailable:
            return unavailable_reply()
        except (Conflict, sqlite3.Error):
            return unknown()

    @staticmethod
    def _resolution_reply(outcome):
        if outcome == "committed":
            return {"status": "Original acceptance committed.", "operation": "accept-I1", "commitment": "C1"}
        if outcome == "aborted":
            return {"status": "Original acceptance did not commit.", "operation": "accept-I1"}
        return unknown()

    def _classify(self, data, row, digest, visibility):
        offer = data.execute("SELECT state FROM offers WHERE id='I1'").fetchone()
        commitment = data.execute("SELECT ref FROM commitments WHERE id='I1'").fetchone()
        receipt = data.execute("SELECT receipt FROM decisions WHERE id='I1'").fetchone()
        if (digest, visibility) == (row["base"], row["base_visibility"]):
            if row["rollback_completed"] and offer and offer[0] == "open" and receipt is None and commitment is None:
                return "aborted"
        elif (digest, visibility) == (row["target"], row["target_visibility"]):
            if row["rollback_completed"] or not (offer and offer[0] == "accepted" and commitment and commitment[0] == "C1" and receipt):
                return None
            proof = json.loads(receipt[0])
            key = data.execute("SELECT key_hex FROM issuer").fetchone()
            if (key and hashlib.sha256(fixture.encode(proof)).hexdigest() == row["receipt_sha"]
                    and fixture.offline_verify(bytes.fromhex(key[0]), proof, "I1", "v1")
                    and (proof["actor"], proof["tick"], proof["operation"], proof["commitment"])
                        == (row["actor"], row["tick"], row["op"], "C1")):
                return "committed"
        return None

    def recover(self, actor="B", tick=10):
        try:
            # BEGIN IMMEDIATE on the same gate used by the interrupted writer excludes
            # unresolved late commits. The data transaction also pins the observed state.
            with self.local._gate() as (gate, local), closing(fixture.connect(self.db)) as data:
                external = self.rpc("read")
                data.execute("BEGIN IMMEDIATE")
                digest, visibility = fingerprints(data)
                if visibility != external["visibility"] or not fixture.granted(data, actor, "I1", "reconcile", tick):
                    return dict(fixture.DENIED)
                row = self._attempt()
                if row is None or row["branch"] != self.branch or row["op"] != "accept-I1":
                    return unknown()
                if row["resolved"]:
                    if self._reason(local, external, digest) != "current":
                        return unknown()
                    return self._resolution_reply(row["resolved"])
                outcome = self._classify(data, row, digest, visibility)
                if outcome is None:
                    return unknown()
                base = (row["generation"], row["base"], row["base_visibility"])
                final = (row["generation"] + int(outcome == "committed"), digest, visibility)
                remote = (external["generation"], external["digest"], external["visibility"])
                mirror = (local["generation"], local["digest"], local["visibility"])
                if local["pending"] or mirror not in (base, final):
                    return unknown()
                if external["pending"] and remote == base and row["claim"]:
                    self._finish(gate, external, row["claim"], digest, visibility)
                elif not external["pending"] and remote == final:
                    # A previous finish may already be durable despite a lost reply.
                    gate.execute("UPDATE anchor SET generation=?,digest=?,visibility=?,pending=0 WHERE slot=1",final)
                    gate.commit()
                else:
                    return unknown()
                with closing(self._journal()) as journal:
                    journal.execute("UPDATE attempt SET resolved=?,claim=NULL WHERE slot=1", (outcome,))
                return self._resolution_reply(outcome)
        except Unavailable:
            return unavailable_reply()
        except (Conflict, sqlite3.Error, KeyError, TypeError, ValueError):
            return unknown()
