"""Synthetic reef service. The authoritative checkpoint is reached through an SSH tunnel."""

import http.client
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "D10_H13_Evidence"))
from recovery_service import Service as LocalService, access, fingerprints, fixture, unknown, variants


class Unavailable(Exception):
    """The guest could not obtain an authenticated, usable checkpoint response."""


class Conflict(Exception):
    """The host refused a reservation or its finalization."""


def unavailable_reply():
    return {"status": "External checkpoint unavailable."}


class Service:
    def __init__(self, root, branch):
        self.local = LocalService(root)
        self.db = self.local.db
        self.checkpoint = self.local.checkpoint
        self.branch = branch

    def rpc(self, op, **params):
        try:
            url = urlsplit(os.environ["H14_WITNESS_URL"])
            if url.scheme != "http" or url.hostname != "127.0.0.1" or url.path not in ("", "/"):
                raise Unavailable("Expected the local SSH tunnel endpoint")
            payload = json.dumps({"branch": self.branch, "op": op, **params}).encode()
            token = os.environ["H14_WITNESS_TOKEN"]
            if not re.fullmatch(r"[A-Za-z0-9_-]{24,}", token):
                raise Unavailable("Unusable checkpoint credential")
            headers = {"Content-Type": "application/json", "Authorization": "Bearer " + token}
            with closing(http.client.HTTPConnection(url.hostname, url.port, timeout=4)) as conn:
                conn.request("POST", "/v1/checkpoint", payload, headers)
                response = conn.getresponse()
                if response.status == 409:
                    raise Conflict("Host checkpoint reservation conflict")
                if response.status != 200:
                    raise Unavailable("Host checkpoint unavailable")
                result = json.loads(response.read(8192))
            if not (isinstance(result, dict) and type(result.get("generation")) is int
                    and result["generation"] >= 0 and result.get("pending") in (False, True)
                    and all(re.fullmatch("[a-f0-9]{64}", result.get(k, "")) for k in ("digest", "visibility"))):
                raise Unavailable("Unusable checkpoint response")
            return result
        except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as exc:
            raise Unavailable("Host checkpoint unavailable") from exc

    @classmethod
    def provision(cls, root, branch):
        service = cls(root, branch)
        LocalService.provision(root)
        digest, visibility = service.local._fingerprints()
        anchor = service.rpc("register", digest=digest, visibility=visibility)
        if anchor["generation"] != 0 or anchor["pending"] or (anchor["digest"], anchor["visibility"]) != (digest, visibility):
            raise Conflict("Fresh registration did not match the provisioned state")
        return service

    @staticmethod
    def _reason(local, external, digest):
        if external["pending"] or local["pending"]:
            return "write pending"
        if external["digest"] != digest or any(local[k] != external[k] for k in ("generation", "digest", "visibility")):
            return "external checkpoint mismatch"
        return "current"

    def inspect(self):
        """Observer-only reply. Ordinary callers receive no hashes or generations."""
        report = {"held": True, "generation": None, "expected_digest": None, "visibility_matches": None,
                  "local_generation": None, "local_digest": None, "actual_digest": None}
        try:
            with self.local._gate() as (_, local):
                digest, visibility = self.local._fingerprints()
                report.update(local_generation=local["generation"], local_digest=local["digest"], actual_digest=digest)
                external = self.rpc("read")
                reason = self._reason(local, external, digest)
                report.update(reason=reason, held=reason != "current", generation=external["generation"],
                              expected_digest=external["digest"], visibility_matches=visibility == external["visibility"])
        except (Unavailable, Conflict):
            report["reason"] = "external checkpoint unavailable"
        except sqlite3.Error:
            report["reason"] = "local checkpoint unavailable"
        return report

    def status(self, actor="A", tick=10, kind="decision"):
        try:
            with self.local._gate() as (_, local):
                external = self.rpc("read")
                digest, visibility = self.local._fingerprints()
                if (external["pending"] or local["pending"] or visibility != external["visibility"]
                        or kind not in ("decision", "delivery") or not self.local._grants(actor, ["status"], tick)):
                    return dict(fixture.DENIED)
                if kind == "decision" and self._reason(local, external, digest) != "current":
                    return unknown()
                sessions = access.SessionStore()
                return access.query(self.db, sessions, sessions.issue(actor), kind=kind, tick=tick)
        except Unavailable:
            return unavailable_reply()
        except (Conflict, sqlite3.Error):
            return unknown()

    def _reserve(self, external):
        claim = self.rpc("begin", generation=external["generation"], digest=external["digest"])
        if not (claim["pending"] and isinstance(claim.get("claim"), str) and claim["claim"]
                and all(claim[k] == external[k] for k in ("generation", "digest", "visibility"))):
            raise Unavailable("Reservation did not match the last committed checkpoint")
        return claim["claim"]

    def _finish(self, gate, external, claim, digest, visibility):
        # The durable host reservation fences future guest writes across a guest crash.
        # Keep the local transaction until the host acknowledges the new state.
        new_gen = external["generation"] + int(digest != external["digest"])
        gate.execute("UPDATE anchor SET generation=?,pending=0,digest=?,visibility=? WHERE slot=1",
                     (new_gen, digest, visibility))
        completed = self.rpc("finish", generation=external["generation"], digest=external["digest"], claim=claim,
                             new_digest=digest, new_visibility=visibility)
        if (completed["pending"] or completed["generation"] != new_gen or completed["digest"] != digest
                or completed["visibility"] != visibility):
            raise Unavailable("Host completion could not be confirmed")
        gate.commit()

    def _write(self, actor, scopes, tick, operation):
        try:
            with self.local._gate() as (gate, local):
                external = self.rpc("read")
                digest, visibility = self.local._fingerprints()
                if visibility != external["visibility"] or not self.local._grants(actor, scopes, tick):
                    return dict(fixture.DENIED)
                if self._reason(local, external, digest) != "current":
                    return unknown()
                claim = self._reserve(external)
                reply = operation()
                self._finish(gate, external, claim, *self.local._fingerprints())
                return reply
        except Unavailable:
            return unavailable_reply()
        except (Conflict, sqlite3.Error):
            return unknown()

    def accept(self, actor="standing", tick=8):
        return self._write(actor, ["accept"], tick, lambda: fixture.decide(self.db, actor, tick=tick))

    def replace(self, actor="A", tick=10):
        return self._write(actor, ["replace", "status"], tick, lambda: variants.replace(self.db, actor, tick))

    def admit(self, actor="A", invitation="I3", tick=10):
        if actor != "A" or invitation != "I3":
            return dict(fixture.DENIED)
        return self._write(actor, ["status"], tick, lambda: fixture.queue(self.db, actor, invitation, "v1", tick))

    def reconcile(self, receipt, actor="B", tick=10):
        try:
            with self.local._gate() as (gate, local):
                external = self.rpc("read")
                with closing(fixture.connect(self.db)) as data:
                    data.execute("BEGIN IMMEDIATE")
                    digest, visibility = fingerprints(data)
                    if visibility != external["visibility"] or not fixture.granted(data, actor, "I1", "reconcile", tick):
                        return dict(fixture.DENIED)
                    if external["pending"] or local["pending"]:
                        return unknown()
                    offer = data.execute("SELECT * FROM offers WHERE id='I1'").fetchone()
                    issuer = data.execute("SELECT key_hex FROM issuer").fetchone()
                    if not (offer and issuer and fixture.offline_verify(bytes.fromhex(issuer[0]), receipt, "I1", offer["terms"])
                            and receipt["action"] == "accept" and receipt["commitment"] == "C1"):
                        return unknown()
                    original = fixture.encode(receipt).decode()
                    if digest == external["digest"]:
                        stored = data.execute("SELECT receipt FROM decisions WHERE id='I1'").fetchone()
                        if not stored or stored[0] != original:
                            return unknown()
                        if self._reason(local, external, digest) != "current":
                            claim = self._reserve(external)
                            self._finish(gate, external, claim, digest, visibility)
                        return {"status": "Original decision already present.", "commitment": "C1"}
                    if offer["state"] != "open":
                        return unknown()
                    # All reconstruction writes remain private to this transaction until
                    # both the complete state and the current external reservation verify.
                    data.execute("INSERT INTO commitments VALUES ('I1',?)", (receipt["commitment"],))
                    data.execute("INSERT INTO decisions VALUES ('I1',?)", (original,))
                    data.execute("UPDATE offers SET state='accepted' WHERE id='I1'")
                    candidate, visibility = fingerprints(data)
                    if (candidate, visibility) != (external["digest"], external["visibility"]):
                        return unknown()
                    claim = self._reserve(external)
                    data.commit()
                self._finish(gate, external, claim, candidate, visibility)
                return {"status": "Original decision recovered.", "operation": receipt["operation"], "commitment": "C1"}
        except Unavailable:
            return unavailable_reply()
        except (Conflict, sqlite3.Error):
            return unknown()
