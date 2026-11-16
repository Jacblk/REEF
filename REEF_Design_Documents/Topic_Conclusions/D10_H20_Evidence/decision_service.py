"""Recover I1 from the Windows decision for its original reservation."""

import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

H18 = Path(__file__).resolve().parent.parent / "D10_H18_Evidence"
sys.path.insert(0, str(H18))
from proof_service import OPERATION, Service as PreparedService, fingerprints, fixture, sha, state_tag
from external_service import Conflict, Unavailable, unavailable_reply, unknown


def anchor(record):
    return record["generation"], record["digest"], record["visibility"]


class Service(PreparedService):
    def __init__(self, root, branch):
        super().__init__(root, branch)
        self.recovery_evidence = None

    @staticmethod
    def _claim_args(row):
        return {"generation": row["generation"], "digest": row["base"], "claim": row["claim"]}

    def _bound_decision(self, reply, row):
        """Validate the complete immutable binding before using a terminal result."""
        decision = reply.get("decision")
        expected = {
            "branch": self.branch, "operation": row["op"], "generation": row["generation"],
            "claim_sha256": sha(row["claim"].encode("ascii")), "base": row["base"],
            "base_visibility": row["base_visibility"], "target": row["target"],
            "target_visibility": row["target_visibility"], "receipt_sha": row["receipt_sha"],
        }
        if (not isinstance(decision, dict) or not all(decision.get(k) == v for k, v in expected.items())
                or decision.get("status") not in ("undecided", "committed", "aborted")
                or "receipt" not in decision):
            raise Conflict("Decision does not bind the original reservation")
        if decision["status"] != "committed" and decision["receipt"] is not None:
            raise Conflict("Noncommit decision included an acceptance receipt")
        return decision

    def _resolve_journal(self, outcome):
        with closing(self._journal()) as conn:
            conn.execute("UPDATE attempt SET resolved=?,claim=NULL WHERE slot=1", (outcome,))

    def accept(self, actor="standing", tick=8):
        return self.accept_at_boundaries(None, actor, tick)

    def accept_after_recheck(self, barrier, actor="standing", tick=8):
        return self.accept_interrupted("precommit", barrier, actor, tick)

    def accept_interrupted(self, cut, barrier, actor="standing", tick=8):
        if cut not in (None, "precommit", "postcommit"):
            raise ValueError("Unknown acceptance barrier")
        point = {"precommit": "after-recheck", "postcommit": "postcommit"}.get(cut)
        return self.accept_at_boundaries(lambda at: barrier(at) if at == point else None, actor, tick)

    def accept_at_boundaries(self, barrier=None, actor="standing", tick=8):
        try:
            with self.local._gate() as (gate, local), closing(fixture.connect(self.db)) as data:
                external = self.rpc("read")
                data.execute("BEGIN IMMEDIATE")
                base, visibility = fingerprints(data)
                if visibility != external["visibility"] or not fixture.granted(data, actor, "I1", "accept", tick):
                    return dict(fixture.DENIED)
                if self._reason(local, external, base) != "current":
                    return unknown()
                prior = self._attempt()
                if prior is not None:
                    if not fixture.granted(data, actor, "I1", "status", tick):
                        return dict(fixture.DENIED)
                    return self._resolution_reply(prior["resolved"])
                candidate = self._prepare_acceptance(data, actor, tick)
                if "receipt" not in candidate:
                    return candidate
                target, target_visibility = fingerprints(data)
                receipt = candidate["receipt"]
                receipt_sha = sha(fixture.encode(receipt))
                reservation = self.rpc("begin_accept", generation=external["generation"], digest=base,
                                       target=target, target_visibility=target_visibility, receipt_sha=receipt_sha)
                claim = reservation.get("claim")
                if (not isinstance(claim, str) or not re.fullmatch(r"[0-9a-f]{64}", claim)
                        or not reservation["pending"] or anchor(reservation) != anchor(external)):
                    return unknown()
                with closing(self._journal()) as journal:
                    journal.execute("""INSERT INTO attempt(slot,branch,op,actor,tick,generation,
                        base,base_visibility,target,target_visibility,receipt_sha,claim)
                        VALUES (1,?,'accept-I1',?,?,?,?,?,?,?,?,?)""",
                        (self.branch, actor, tick, external["generation"], base, visibility,
                         target, target_visibility, receipt_sha, claim))
                row = self._attempt()
                if self._bound_decision(reservation, row)["status"] != "undecided":
                    return unknown()
                checked = self.rpc("read")
                if not checked["pending"] or anchor(checked) != anchor(external):
                    return unknown()
                self.cut_observation = {
                    "source": "D10_H20_Evidence/decision_service.py", "validated": True,
                    "transaction_open": data.in_transaction,
                    **{k: checked[k] for k in ("generation", "pending", "digest", "visibility")},
                }
                if barrier:
                    barrier("after-recheck")
                # All acceptance writers obtain the immutable commit decision before
                # publishing their local rows. A sealed abort excludes a late commit.
                confirmed = self.rpc("decide_commit", **self._claim_args(row), receipt=receipt)
                decision = self._bound_decision(confirmed, row)
                if (decision["status"] != "committed" or decision["receipt"] != receipt
                        or not confirmed["pending"] or anchor(confirmed) != anchor(external)):
                    return unknown()
                data.commit()
                if barrier:
                    barrier("postcommit")
                self._finish(gate, external, claim, target, target_visibility)
                self._resolve_journal("committed")
                return candidate
        except Unavailable:
            return unavailable_reply()
        except (Conflict, sqlite3.Error, KeyError, ValueError, TypeError):
            return unknown()

    def _install_or_verify(self, data, row, receipt, present):
        """Restore the external signed bytes exactly and verify the complete target before commit."""
        issuer = data.execute("SELECT key_hex FROM issuer").fetchone()
        if (not issuer or fixture.settings(data)["verifier_available"] != "1"
                or not fixture.offline_verify(bytes.fromhex(issuer[0]), receipt, "I1", "v1")
                or any(receipt.get(k) != v for k, v in OPERATION.items())
                or receipt.get("action") != "accept" or sha(fixture.encode(receipt)) != row["receipt_sha"]):
            return False
        proof, manifest = self._evidence(data)
        if manifest is None or proof["state"] != ("committed" if present else "prepared"):
            return False
        encoded = fixture.encode(receipt).decode()
        if not present:
            changed = data.execute("UPDATE offers SET state='accepted' WHERE id='I1' AND terms='v1' AND state='open'")
            if changed.rowcount != 1:
                return False
            data.execute("INSERT INTO commitments VALUES ('I1',?)", (receipt["commitment"],))
            data.execute("INSERT INTO decisions VALUES ('I1',?)", (encoded,))
            changed = data.execute("UPDATE commit_proof SET marker_tag=? WHERE slot=1 AND marker_tag=?",
                                   (state_tag(manifest, "committed"), proof["marker_tag"]))
            if changed.rowcount != 1:
                return False
        stored = data.execute("""SELECT o.state,c.ref,d.receipt FROM offers o JOIN commitments c ON c.id=o.id
                                 JOIN decisions d ON d.id=o.id WHERE o.id='I1'""").fetchone()
        return (stored is not None and tuple(stored) == ("accepted","C1",encoded)
                and fingerprints(data) == (row["target"], row["target_visibility"]))

    def recover(self, actor="B", tick=10):
        try:
            with self.local._gate() as (gate, local), closing(fixture.connect(self.db)) as data:
                remote = self.rpc("read")
                data.execute("BEGIN IMMEDIATE")
                digest, visibility = fingerprints(data)
                if visibility != remote["visibility"] or not fixture.granted(data, actor, "I1", "reconcile", tick):
                    return dict(fixture.DENIED)
                row = self._attempt()
                if (row is None or (row["branch"], row["op"], row["actor"], row["tick"]) !=
                        (self.branch, OPERATION["operation"], OPERATION["actor"], OPERATION["tick"])):
                    return unknown()
                if row["resolved"]:
                    if self._reason(local, remote, digest) != "current":
                        return unknown()
                    return self._resolution_reply(row["resolved"])
                if not row["claim"]:
                    return unknown()
                base = row["generation"], row["base"], row["base_visibility"]
                target = row["generation"] + 1, row["target"], row["target_visibility"]
                if ((digest, visibility) not in (base[1:], target[1:]) or local["pending"]
                        or anchor(local) not in (base, target) or anchor(remote) not in (base, target)
                        or (remote["pending"] and anchor(remote) != base)):
                    return unknown()
                key = self._claim_args(row)
                observed = self.rpc("decision_read", **key)
                if anchor(observed) != anchor(remote) or observed["pending"] != remote["pending"]:
                    return unknown()
                decision = self._bound_decision(observed, row)
                if decision["status"] == "undecided":
                    if not remote["pending"] or (digest, visibility) != base[1:]:
                        return unknown()
                    sealed = self.rpc("decide_abort", **key)
                    if not sealed["pending"] or anchor(sealed) != base:
                        return unknown()
                    decision = self._bound_decision(sealed, row)
                    if decision["status"] != "aborted":
                        return unknown()
                outcome = decision["status"]
                expected = target if outcome == "committed" else base
                if not remote["pending"] and anchor(remote) != expected:
                    return unknown()
                if outcome == "committed":
                    if not self._install_or_verify(data, row, decision["receipt"], (digest, visibility) == target[1:]):
                        return unknown()
                elif outcome != "aborted" or (digest, visibility) != base[1:]:
                    return unknown()
                data.commit()
                if remote["pending"]:
                    self._finish(gate, remote, row["claim"], expected[1], expected[2])
                else:
                    # The original finish can already be durable after a lost response.
                    gate.execute("UPDATE anchor SET generation=?,digest=?,visibility=?,pending=0 WHERE slot=1", expected)
                    gate.commit()
                self._resolve_journal(outcome)
                self.recovery_evidence = {
                    "branch": self.branch, "operation": row["op"], "decision": outcome,
                    "claim_sha256": decision["claim_sha256"], "base_digest": row["base"],
                    "target_digest": row["target"], "base_generation": row["generation"],
                    "external_receipt_sha256": decision["receipt_sha"] if outcome == "committed" else None,
                    "verified_signed_receipt": outcome == "committed",
                    "reinstalled": outcome == "committed" and (digest, visibility) == base[1:],
                }
                return self._resolution_reply(outcome)
        except Unavailable:
            return unavailable_reply()
        except (Conflict, sqlite3.Error, KeyError, TypeError, ValueError):
            return unknown()
