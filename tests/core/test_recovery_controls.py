"""Current recovery authority lives outside the archive and cannot enable dispatch."""

import shutil
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from reef.core import RecoveryControls


class RecoveryControlTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def ledger(self):
        return RecoveryControls(self.root / uuid4().hex, self.root / uuid4().hex)

    def opened(self):
        controls, profile, member = self.ledger(), uuid4().hex, uuid4().hex
        self.assertEqual(controls.establish(profile, uuid4().hex)["status"], "known")
        return controls, profile, member

    def test_revocation_termination_and_generation_advance_override_stale_grants(self):
        controls, profile, member = self.opened()
        reference = {"record_id": uuid4().hex, "revision": uuid4().hex}
        identity = uuid4().hex
        granted = controls.grant(profile, member, "identity", identity)
        self.assertEqual(granted, controls.grant(profile, member, "identity", identity))
        self.assertEqual(controls.revoke(profile, identity)["reason"], "operation_conflict")
        memory = controls.grant(profile, member, "memory", uuid4().hex, reference=reference)
        self.assertEqual(memory["status"], "known", memory)
        self.assertTrue(controls.allows(profile, member, "identity"))
        self.assertTrue(controls.allows(profile, member, "memory", reference))
        withdrawn = controls.withdraw(profile, member, "memory", uuid4().hex, reference=reference)
        self.assertEqual(withdrawn["status"], "known", withdrawn)
        self.assertFalse(controls.allows(profile, member, "memory", reference))
        self.assertTrue(controls.allows(profile, member, "identity"))
        restored = controls.grant(profile, member, "memory", uuid4().hex, reference=reference)
        self.assertTrue(controls.allows(profile, member, "memory", reference))
        self.assertEqual(restored["result"]["dispatch_enabled"], False)
        advanced = controls.advance(profile, uuid4().hex)
        self.assertEqual(advanced["result"]["generation"], granted["result"]["generation"] + 1)
        self.assertFalse(controls.allows(profile, member, "identity"))
        self.assertFalse(controls.allows(profile, member, "memory", reference))
        self.assertEqual(controls.grant(profile, member, "identity", uuid4().hex)["status"], "known")
        self.assertTrue(controls.allows(profile, member, "identity"))
        self.assertEqual(controls.revoke(profile, uuid4().hex)["status"], "known")
        self.assertFalse(controls.allows(profile, member, "identity"))
        self.assertEqual(controls.grant(profile, member, "identity", uuid4().hex)["reason"],
                         "recovery_controls_revoked")
        other, other_profile, other_member = self.opened()
        other.grant(other_profile, other_member, "identity", uuid4().hex)
        self.assertEqual(other.terminate(other_profile, uuid4().hex)["status"], "known")
        self.assertFalse(other.allows(other_profile, other_member, "identity"))
        self.assertEqual(other.advance(other_profile, uuid4().hex)["reason"], "recovery_controls_terminated")

    def _snapshot(self, controls):
        folder = controls.root / "records"
        return ({path.name: path.read_bytes() for path in folder.iterdir()},
                (controls.witness / "acknowledgement.json").read_bytes())

    def _put(self, path, payload):
        path.write_bytes(payload)
        path.chmod(0o600)

    def _restore(self, controls, saved, *, witness=True):
        folder = controls.root / "records"
        for path in folder.iterdir():
            path.unlink()
        for name, payload in saved[0].items():
            self._put(folder / name, payload)
        if witness:
            self._put(controls.witness / "acknowledgement.json", saved[1])

    def test_gaps_and_rollbacks_cannot_revive_a_grant(self):
        controls, profile, member = self.opened()
        granted = controls.grant(profile, member, "identity", uuid4().hex)
        self.assertTrue(controls.allows(profile, member, "identity"))
        self.assertTrue(controls.agrees(granted["result"]["sequence"]))
        saved = self._snapshot(controls)
        revoked = controls.revoke(profile, uuid4().hex)
        retained = (controls.witness / "acknowledgement.json").read_bytes()
        self.assertFalse(controls.allows(profile, member, "identity"))
        self.assertFalse(controls.agrees(granted["result"]["sequence"]))
        self.assertTrue(controls.agrees(revoked["result"]["sequence"]))
        self._restore(controls, saved)
        self.assertFalse(controls.allows(profile, member, "identity"))
        self.assertFalse(controls.agrees(granted["result"]["sequence"]))
        reopened = RecoveryControls(controls.root, controls.witness)
        self.assertTrue(reopened.allows(profile, member, "identity"),
                        "a new process cannot distinguish a jointly restored stale pair")
        self.assertFalse(reopened.status()["durable"])
        self.assertEqual(reopened.execution(profile, 1)["reason"], "old_owner_not_fenced")
        self._restore(reopened, saved, witness=False)
        self._put(reopened.witness / "acknowledgement.json", retained)
        self.assertFalse(reopened.allows(profile, member, "identity"))
        self.assertFalse(RecoveryControls(controls.root, controls.witness).allows(profile, member, "identity"))
        fresh, fresh_profile, fresh_member = self.opened()
        fresh_grant = fresh.grant(fresh_profile, fresh_member, "identity", uuid4().hex)
        (fresh.root / "records" / f"{fresh_grant['result']['sequence']:08d}.json").unlink()
        self.assertFalse(fresh.allows(fresh_profile, fresh_member, "identity"))
        self.assertFalse(fresh.agrees(fresh_grant["result"]["sequence"]))
        self.assertFalse(RecoveryControls(fresh.root, fresh.witness).allows(fresh_profile, fresh_member, "identity"))

    def test_no_generation_receives_execution_authority(self):
        profile = uuid4().hex
        first, second = self.ledger(), self.ledger()
        self.assertEqual(first.establish(profile, uuid4().hex)["status"], "known")
        self.assertEqual(second.establish(profile, uuid4().hex)["status"], "known")
        self.assertEqual(first.advance(profile, uuid4().hex)["status"], "known")
        for controls, generation in ((first, 1), (first, 2), (second, 1)):
            decision = controls.execution(profile, generation)
            self.assertEqual(decision["status"], "rejected")
            self.assertEqual(decision["reason"], "old_owner_not_fenced")
            self.assertFalse(decision["result"]["dispatch_enabled"])
            self.assertFalse(decision["result"]["old_owner_fenced"])
        self.assertFalse(first.status()["durable"])
        self.assertFalse(first.status()["old_owner_fenced"])
        self.assertFalse(first.status()["dispatch_enabled"])

    def test_uncertain_effect_stays_occupied_by_its_original_member(self):
        controls, profile, member = self.opened()
        effect, operation = uuid4().hex, uuid4().hex
        recorded = controls.occupy(profile, member, effect, operation)
        self.assertEqual(recorded, controls.occupy(profile, member, effect, operation))
        self.assertEqual(controls.occupy(profile, uuid4().hex, effect, uuid4().hex)["reason"],
                         "effect_attribution_conflict")
        self.assertEqual(controls.revoke(profile, uuid4().hex)["status"], "known")
        occupation = controls.occupation(effect)
        self.assertEqual(occupation["status"], "known", occupation)
        self.assertEqual(occupation["result"], {
            "profile_id": profile, "member_id": member, "operation_id": operation, "state": "occupied"})
        self.assertEqual(controls.occupation(uuid4().hex)["reason"], "effect_not_recorded")
        self.assertFalse(hasattr(controls, "release"))
