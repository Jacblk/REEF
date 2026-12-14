"""Current recovery authority lives outside the archive and cannot enable dispatch."""

import errno
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from reef._foundation import canonical, digest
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
        flags = os.O_WRONLY | (os.O_TRUNC if path.exists() else os.O_CREAT | os.O_EXCL)
        with os.fdopen(os.open(path, flags, 0o600), "wb") as output:
            output.write(payload)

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
        max((fresh.root / "records").iterdir()).unlink()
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

    def test_low_space_refuses_new_grants_but_allows_withdrawal_and_closure(self):
        controls, profile, member = self.opened()
        original = uuid4().hex
        grant = controls.grant(profile, member, "identity", original)
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=0)):
            refused = controls.grant(profile, member, "memory", uuid4().hex)
            self.assertEqual(refused["reason"], "recovery_control_capacity")
            self.assertEqual(controls.grant(profile, member, "identity", original), grant)
            self.assertEqual(controls.withdraw(profile, member, "identity", uuid4().hex)["status"], "known")
            self.assertFalse(controls.allows(profile, member, "identity"))
            self.assertEqual(controls.revoke(profile, uuid4().hex)["status"], "known")
        reopened = RecoveryControls(controls.root, controls.witness)
        self.assertTrue(reopened.status()["revoked"])
        self.assertFalse(reopened.allows(profile, member, "memory"))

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

    def test_withdrawn_reference_stays_withdrawn_under_a_broader_grant(self):
        controls, profile, member = self.opened()
        first, other = {"revision": "a"}, {"revision": "b"}
        controls.grant(profile, member, "memory", uuid4().hex)
        controls.withdraw(profile, member, "memory", uuid4().hex, reference=first)
        ledger = RecoveryControls(controls.root, controls.witness)
        self.assertFalse(ledger.allows(profile, member, "memory", first))
        self.assertTrue(ledger.allows(profile, member, "memory", other))
        ledger.advance(profile, uuid4().hex)
        ledger.grant(profile, member, "memory", uuid4().hex)
        self.assertFalse(ledger.allows(profile, member, "memory", first))
        self.assertTrue(ledger.allows(profile, member, "memory", other))
        ledger.grant(profile, member, "memory", uuid4().hex, reference=first)
        self.assertTrue(controls.allows(profile, member, "memory", first))

    def test_concurrent_restriction_denies_reads_after_reopening(self):
        from reef.core._impl.ownership import ExecutionOwnership

        controls, profile, member = self.opened()
        controls.grant(profile, member, "identity", uuid4().hex)
        other = RecoveryControls(controls.root, controls.witness)
        with ExecutionOwnership(controls.witness).hold(owner=True):
            rejected = other.revoke(profile, uuid4().hex)
            self.assertEqual(rejected["reason"], "recovery_controls_unconfirmed")
        for ledger in (controls, other, RecoveryControls(controls.root, controls.witness)):
            self.assertFalse(ledger.allows(profile, member, "identity"))
            self.assertFalse(ledger.status()["consistent"])

    def test_interrupted_withdrawal_cannot_leave_a_readable_old_witness(self):
        controls, profile, member = self.opened()
        granted = controls.grant(profile, member, "identity", uuid4().hex)
        acknowledged = granted["result"]["sequence"]
        open_file = os.open

        def full_device(path, flags, *args, **kwargs):
            if flags & os.O_WRONLY and controls.root / "records" in Path(path).parents:
                raise OSError(errno.ENOSPC, "no space")
            return open_file(path, flags, *args, **kwargs)

        operation = uuid4().hex
        with patch("os.open", side_effect=full_device):
            failed = controls.withdraw(profile, member, "identity", operation)
        self.assertEqual(failed["reason"], "recovery_controls_unconfirmed")
        for ledger in (controls, RecoveryControls(controls.root, controls.witness)):
            self.assertFalse(ledger.allows(profile, member, "identity"))
            self.assertFalse(ledger.agrees(acknowledged))
            self.assertFalse(ledger.status()["consistent"])
            self.assertNotEqual(ledger.withdraw(profile, member, "identity", operation)["status"], "known")

    def test_control_history_cannot_fork_at_an_already_observed_height(self):
        controls, profile, member = self.opened()
        point = self._snapshot(controls)
        controls.revoke(profile, uuid4().hex)
        self._restore(controls, point)
        fork = RecoveryControls(controls.root, controls.witness)
        fork.grant(profile, member, "identity", uuid4().hex)
        self.assertTrue(fork.allows(profile, member, "identity"))
        self.assertFalse(controls.allows(profile, member, "identity"))
        fork.advance(profile, uuid4().hex)
        fork.grant(profile, member, "identity", uuid4().hex)
        self.assertFalse(controls.allows(profile, member, "identity"))

    def test_out_of_space_at_writer_admission_cannot_leave_the_old_witness_readable(self):
        controls, profile, member = self.opened()
        controls.grant(profile, member, "identity", uuid4().hex)
        open_file = os.open

        def full_device(path, flags, *args, **kwargs):
            if Path(path) == controls.witness / "execution.lock":
                raise OSError(errno.ENOSPC, "full witness")
            return open_file(path, flags, *args, **kwargs)

        with patch("os.open", side_effect=full_device):
            result = controls.terminate(profile, uuid4().hex)
        self.assertEqual(result["status"], "unknown")
        for ledger in (controls, RecoveryControls(controls.root, controls.witness)):
            self.assertFalse(ledger.allows(profile, member, "identity"))
            self.assertFalse(ledger.status()["consistent"])

    def test_malformed_segment_denies_reads_and_mutations(self):
        controls, profile, member = self.opened()
        controls.grant(profile, member, "identity", uuid4().hex)
        segment = next((controls.root / "records").iterdir())
        self._put(segment, b"{}\n")
        reopened = RecoveryControls(controls.root, controls.witness)
        self.assertFalse(reopened.allows(profile, member, "identity"))
        self.assertEqual(reopened.revoke(profile, uuid4().hex)["reason"], "recovery_controls_invalid")

    def test_full_legacy_chain_can_withdraw_then_close_across_segments(self):
        controls, profile, member = self.ledger(), uuid4().hex, uuid4().hex
        first, effect = uuid4().hex, uuid4().hex
        # Upgrade a private v1 ledger with a grant at the former lifetime limit.
        witness = controls.witness / "acknowledgement.json"
        (controls.root / "records").mkdir(mode=0o700)
        ack = {"format": "reef-recovery-controls-witness-v1", "profile_id": profile,
               "generation": 1, "record_digest": None}
        for sequence in range(1, 4097):
            record = {"format": "reef-recovery-control-v1", "sequence": sequence,
                      "previous": ack["record_digest"], "generation": 1, "profile_id": profile,
                      "effect": "grant", "member_id": member, "operation_id": uuid4().hex,
                      "action": "identity", "reference": None, "effect_id": None}
            if sequence == 1:
                record.update(effect="establish", member_id=None, action=None)
            if sequence == 2:
                record.update(effect="occupy", operation_id=first, effect_id=effect, action=None)
            self._put(controls.root / "records" / f"{sequence:08d}.json", canonical(record).encode())
            ack.update(sequence=sequence, record_digest=digest(record))
        self._put(witness, canonical(ack).encode())
        self.assertTrue(controls.allows(profile, member, "identity"))
        last = record["operation_id"]
        withdrawn = controls.withdraw(profile, member, "identity", uuid4().hex)
        self.assertEqual(withdrawn["status"], "known", withdrawn)
        reopened = RecoveryControls(controls.root, controls.witness)
        self.assertTrue(reopened.agrees(4097))
        self.assertFalse(reopened.allows(profile, member, "identity"))
        self.assertEqual(reopened.grant(profile, member, "identity", last)["result"]["sequence"], 4096)
        self.assertEqual(reopened.revoke(profile, last)["reason"], "operation_conflict")
        self.assertEqual(reopened.occupy(profile, member, effect, first)["result"]["sequence"], 2)
        self.assertEqual(reopened.advance(profile, uuid4().hex)["result"]["generation"], 2)
        self.assertEqual(reopened.terminate(profile, uuid4().hex)["status"], "known")
        final = RecoveryControls(controls.root, controls.witness)
        self.assertTrue(final.status()["terminated"])
        self.assertFalse(final.allows(profile, member, "identity"))
        self.assertEqual(final.occupation(effect)["result"]["operation_id"], first)
