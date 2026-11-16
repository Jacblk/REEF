"""Recovery proof for one reserved accept-I1 in an intact SQLite lineage."""

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

H16 = Path(__file__).resolve().parent.parent / "D10_H16_Evidence"
sys.path.insert(0, str(H16))
from boundary_service import Service as ObservedService
from external_service import Conflict, LocalService, fingerprints, fixture, unknown


OPERATION = {"operation": "accept-I1", "invitation": "I1", "terms": "v1", "actor": "standing",
             "tick": 8, "commitment": "C1"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def state_tag(manifest, state):
    binding = {key: value for key, value in manifest.items() if key != "opening"}
    message = fixture.encode({"type": "H18 acceptance state", "binding": binding, "state": state})
    return hmac.new(bytes.fromhex(manifest["opening"]), message, hashlib.sha256).hexdigest()


class Service(ObservedService):
    def __init__(self, root, branch):
        super().__init__(root, branch)
        self.proof_path = Path(root) / "original-acceptance.manifest"

    @classmethod
    def provision(cls, root, branch):
        """Include the prepared marker in the first checkpoint registered by this branch."""
        service = cls(root, branch)
        LocalService.provision(root)
        manifest = {**OPERATION, "version": 1, "branch": branch, "lineage": secrets.token_hex(16),
                    "opening": secrets.token_hex(32)}
        payload = fixture.encode(manifest)
        with open(service.proof_path, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as target:
            target.write(payload)
            target.flush()
            os.fsync(target.fileno())
        with closing(fixture.connect(service.db)) as data:
            data.execute("BEGIN IMMEDIATE")
            data.execute("""CREATE TABLE commit_proof(
                slot INTEGER PRIMARY KEY CHECK(slot=1), branch TEXT NOT NULL, lineage TEXT NOT NULL,
                operation TEXT NOT NULL, manifest_sha256 TEXT NOT NULL, marker_tag TEXT NOT NULL
            )""")
            data.execute("INSERT INTO commit_proof VALUES (1,?,?,?,?,?)",
                         (branch, manifest["lineage"], manifest["operation"], sha(payload), state_tag(manifest, "prepared")))
            digest, visibility = fingerprints(data)
            data.commit()
        # The attempt table is the H15 on-disk format used by the inherited writer and resolver.
        service.journal.touch(mode=0o600, exist_ok=False)
        with closing(service._journal()) as journal:
            journal.execute("""CREATE TABLE attempt(
                slot INTEGER PRIMARY KEY CHECK(slot=1), branch TEXT NOT NULL,
                op TEXT NOT NULL, actor TEXT NOT NULL, tick INTEGER NOT NULL,
                generation INTEGER NOT NULL, base TEXT NOT NULL, base_visibility TEXT NOT NULL,
                target TEXT NOT NULL, target_visibility TEXT NOT NULL, receipt_sha TEXT NOT NULL,
                claim TEXT, rollback_completed INTEGER NOT NULL DEFAULT 0, resolved TEXT
            )""")
        with service.local._gate() as (gate, _):
            gate.execute("UPDATE anchor SET digest=?,visibility=? WHERE slot=1", (digest, visibility))
            gate.commit()
        anchor = service.rpc("register", digest=digest, visibility=visibility)
        if anchor["generation"] != 0 or anchor["pending"] or (anchor["digest"], anchor["visibility"]) != (digest, visibility):
            raise Conflict("Initial checkpoint did not match the prepared operation")
        return service

    def _evidence(self, data):
        """Return a public observation and the verified private opening, if available."""
        row = data.execute("SELECT branch,lineage,operation,manifest_sha256,marker_tag FROM commit_proof WHERE slot=1").fetchone()
        public = {"present": False, "authenticated": False, "state": None}
        if row is None:
            return public, None
        public.update(dict(row))
        try:
            with self.proof_path.open("rb") as stream:
                raw = stream.read(4097)
            public["present"] = True
            if len(raw) > 4096 or not hmac.compare_digest(sha(raw), row["manifest_sha256"]):
                return public, None
            manifest = json.loads(raw)
            opening = manifest.get("opening") if isinstance(manifest, dict) else None
            if not isinstance(opening, str) or not re.fullmatch(r"[0-9a-f]{64}", opening):
                return public, None
            if (row["branch"] != self.branch or row["operation"] != OPERATION["operation"]
                    or not re.fullmatch(r"[0-9a-f]{32}", row["lineage"])
                    or manifest != {**OPERATION, "branch": self.branch, "version": 1,
                                    "lineage": row["lineage"], "opening": opening}):
                return public, None
            for state in ("prepared", "committed"):
                if hmac.compare_digest(row["marker_tag"], state_tag(manifest, state)):
                    public.update(authenticated=True, state=state)
                    return public, manifest
        except (OSError, TypeError, ValueError):
            pass
        return public, None

    def proof_info(self):
        """Privileged observer view. Recovery uses its own locked database connection."""
        with closing(fixture.connect(self.db, readonly=True)) as data:
            public, _ = self._evidence(data)
            return public

    def _prepare_acceptance(self, data, actor, tick):
        # H15 calls this after BEGIN IMMEDIATE and commits it with the original receipt and C1.
        evidence, manifest = self._evidence(data)
        if (manifest is None or evidence["state"] != "prepared"
                or (actor, tick) != (manifest["actor"], manifest["tick"])):
            return unknown()
        reply = super()._prepare_acceptance(data, actor, tick)
        if "receipt" in reply:
            changed = data.execute("UPDATE commit_proof SET marker_tag=? WHERE slot=1 AND marker_tag=?",
                                   (state_tag(manifest, "committed"), evidence["marker_tag"]))
            if changed.rowcount != 1:
                raise sqlite3.IntegrityError("Operation marker changed during acceptance")
        return reply

    def _classify(self, data, row, digest, visibility):
        # Preserve the H15 signed-commit and explicitly completed rollback proofs.
        inherited = super()._classify(data, row, digest, visibility)
        if inherited is not None:
            return inherited
        if ((digest, visibility) != (row["base"], row["base_visibility"])
                or (row["branch"], row["op"], row["actor"], row["tick"]) !=
                (self.branch, OPERATION["operation"], OPERATION["actor"], OPERATION["tick"])):
            return None
        evidence, _ = self._evidence(data)
        if not evidence["authenticated"] or evidence["state"] != "prepared":
            return None
        offer = data.execute("SELECT state,terms FROM offers WHERE id='I1'").fetchone()
        if (offer is None or tuple(offer) != ("open", "v1")
                or data.execute("SELECT 1 FROM commitments WHERE id='I1'").fetchone()
                or data.execute("SELECT 1 FROM decisions WHERE id='I1'").fetchone()):
            return None
        # Rebuild the recorded target under the same transaction, then discard it.
        # The journal must bind this prepared marker to the exact original receipt and target.
        data.execute("SAVEPOINT verify_target")
        try:
            expected = self._prepare_acceptance(data, row["actor"], row["tick"])
            valid = ("receipt" in expected and sha(fixture.encode(expected["receipt"])) == row["receipt_sha"]
                     and fingerprints(data) == (row["target"], row["target_visibility"]))
        finally:
            data.execute("ROLLBACK TO verify_target")
            data.execute("RELEASE verify_target")
        return "aborted" if valid else None
