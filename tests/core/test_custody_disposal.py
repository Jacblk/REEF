"""Rights-aware handoff and reclamation of one retained recovery copy."""

import hashlib
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from reef._foundation import canonical, digest
from reef.core import CustodyDisposal, ExternalBackup
from reef.core._impl.recovery import EXCLUDED, FORMAT, UNCOVERED


HOUR = 3_600_000_000_000
MAX_AGE_NS = 30 * 86400 * 10 ** 9
MEMBER = "c" * 32
RECORD = "d" * 32
REVISION = "e" * 64
SOURCE = "conversation:" + "1" * 32 + ":" + "2" * 32
OTHER_SOURCE = "conversation:" + "3" * 32 + ":" + "4" * 32
RECEIPT = "f" * 32
ARGUMENTS = "9" * 64


def seal(payload):
    if type(payload) is not bytes:
        raise ValueError("A seal accepts bytes")
    return b"\x00sealed\x00" + payload[::-1]


def unseal(payload):
    prefix = b"\x00sealed\x00"
    if type(payload) is not bytes or not payload.startswith(prefix):
        raise ValueError("Unreadable sealed recovery object")
    return payload[len(prefix):][::-1]


def _private(path, value):
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as stream:
        stream.write(value)


def _memory(*, source_id=SOURCE, operation_id=RECEIPT, arguments_hash=ARGUMENTS,
            requirement="required", include_operation=True):
    operations = []
    if include_operation:
        operations.append({"operation_id": operation_id, "arguments_hash": arguments_hash,
                           "operation_state": "completed", "committed_head": 1})
    return {
        "format": "reef-ordinary-memory-recovery-v1", "scope": "scope",
        "coverage": "selected_content_and_original_operation_metadata",
        "members": [{
            "member_id": MEMBER,
            "collection": {"head": 1, "current": None, "selection": [{
                "mode": "exact", "requirement": requirement,
                "record_id": RECORD, "revision": REVISION}]},
            "records": [{
                "reference": {"record_id": RECORD, "revision": REVISION},
                "withdrawn": False,
                "record": {"member_id": MEMBER, "record_id": RECORD, "revision": REVISION,
                           "kind": "experience", "body": "SELECTED LASTING MEMORY",
                           "source": {"source_id": source_id, "revision": "1",
                                      "content_sha256": "ab" * 32}},
            }],
            "sources": [{"source_id": source_id, "observation": {"revision": "1"}}],
            "operations": operations,
        }],
    }


class CustodyDisposalTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.profile = self.root / "profile"
        self.repository = self.root / "repository"
        self.ledger = self.root / "ledger"
        self.profile.mkdir(mode=0o700)
        self.repository.mkdir(mode=0o700)
        self.now = 1_800_000_000_000_000_000
        self.backup = ExternalBackup(self.repository, self.profile, seal=seal, unseal=unseal,
                                     clock=lambda: self.now)
        self.custody = CustodyDisposal(self.repository, self.profile, self.ledger, seal=seal,
                                       unseal=unseal, clock=lambda: self.now)
        _private(self.profile / "member-file.txt", b"member-file-stays")
        _private(self.profile / "guest-disk.img", b"guest-disk-stays")

    def bundle(self, captured_at, *, memories=None, operation=None):
        operation = uuid4().hex if operation is None else operation
        folder = self.root / uuid4().hex
        folder.mkdir(mode=0o700)
        payload = {
            "configuration": {"profile_id": "a" * 32, "scope": "scope", "budgets": {}},
            "members": {"members": []},
            "brains": {"bindings": []},
            "habitats": {"allocations": []},
            "memories": {"state": "not_selected", "members": []} if memories is None else memories,
            "core": {"conversations": []},
        }
        encoded = (canonical(payload) + "\n").encode("ascii")
        manifest = {
            "format": FORMAT, "operation_id": operation, "request_hash": "b" * 64,
            "profile_id": "a" * 32, "scope": "scope", "captured_at_ns": captured_at,
            "authorized_members": [], "payload_bytes": len(encoded),
            "payload_sha256": hashlib.sha256(encoded).hexdigest(),
            "sections": {key: digest(value) for key, value in payload.items()},
            "excluded": list(EXCLUDED), "uncovered": list(UNCOVERED),
        }
        _private(folder / "critical.json", encoded)
        _private(folder / "manifest.json", (canonical(manifest) + "\n").encode("ascii"))
        return folder, operation, digest(manifest)

    def publish(self, captured_at, **kwargs):
        folder, operation, digest_value = self.bundle(captured_at, **kwargs)
        result = self.backup.publish(folder, operation, expected_digest=digest_value)
        self.assertEqual(result["state"], "complete", result)
        return folder, operation, digest_value

    def allow(self, action):
        calls = []

        def authorize(profile_id, requested, identity):
            calls.append((profile_id, requested, dict(identity)))
            return requested == action

        authorize.calls = calls
        return authorize

    def test_handoff_closes_the_read_window_without_deleting_or_renewing_rights(self):
        captured = self.now - HOUR
        folder, operation, digest_value = self.publish(captured)
        checkpoint = self.repository / "checkpoints" / operation / "checkpoint.json"
        early = self.custody.handoff(uuid4().hex, checkpoint_id=operation, authorize=self.allow("handoff"))
        self.assertEqual(early["status"], "rejected")
        self.assertEqual(early["reason"], "read_window_open")
        self.assertEqual(early["result"]["bytes_reclaimed"], 0)
        self.assertFalse(early["result"]["capacity_freed"])
        self.assertFalse(early["result"]["read_rights_renewed"])
        self.assertTrue(checkpoint.is_file())
        self.now = captured + MAX_AGE_NS - 1
        still_open = self.custody.handoff(uuid4().hex, checkpoint_id=operation,
                                          authorize=self.allow("handoff"))
        self.assertEqual(still_open["reason"], "read_window_open")
        self.now = captured + MAX_AGE_NS
        authorize = self.allow("handoff")
        handoff_id = uuid4().hex
        result = self.custody.handoff(handoff_id, checkpoint_id=operation, authorize=authorize)
        self.assertEqual(result["status"], "known")
        self.assertEqual(result["result"]["checkpoint_id"], operation)
        self.assertEqual(result["result"]["bundle_digest"], digest_value)
        self.assertEqual(result["result"]["effect"], "read_only_handoff")
        self.assertFalse(result["result"]["deletes_copy"])
        self.assertFalse(result["result"]["read_rights_renewed"])
        self.assertFalse(result["result"]["capacity_freed"])
        self.assertEqual(result["result"]["bytes_reclaimed"], 0)
        self.assertFalse(result["result"]["dispatch_enabled"])
        self.assertEqual(result["result"]["guest_disks"], "uncovered")
        self.assertEqual(result["result"]["member_files"], "uncovered")
        self.assertEqual(authorize.calls, [("a" * 32, "handoff", {
            "operation_id": operation, "bundle_digest": digest_value, "captured_at_ns": captured})])
        self.assertNotIn(b"SELECTED", str(authorize.calls).encode())
        self.assertEqual(self.custody.handoff(handoff_id, checkpoint_id=operation,
                                              authorize=lambda *args: False), result)
        self.assertTrue(checkpoint.is_file())
        self.assertEqual(self.backup.verify(operation, expected_digest=digest_value)["bundle_digest"],
                         digest_value)
        self.assertEqual(self.custody.handoff(uuid4().hex, checkpoint_id=operation,
                                              authorize=self.allow("handoff"))["reason"],
                         "custody_already_handed_off")
        self.assertTrue((self.profile / "member-file.txt").read_bytes() == b"member-file-stays")
        self.assertTrue((self.profile / "guest-disk.img").read_bytes() == b"guest-disk-stays")
        self.now = captured - 1
        rolled = self.custody.handoff(uuid4().hex, checkpoint_id=operation, authorize=self.allow("handoff"))
        self.assertEqual(rolled["reason"], "custody_clock_rollback")
        self.assertTrue(checkpoint.is_file())

    def test_missing_authority_does_not_consent_or_free_capacity(self):
        captured = self.now - HOUR
        _, operation, _ = self.publish(captured)
        checkpoint = self.repository / "checkpoints" / operation
        self.now = captured + MAX_AGE_NS
        for authorize in (lambda *args: False, lambda *args: None, self._raise):
            refused = self.custody.handoff(uuid4().hex, checkpoint_id=operation, authorize=authorize)
            self.assertEqual(refused["status"], "rejected")
            self.assertEqual(refused["reason"], "custody_not_authorized")
            self.assertEqual(refused["result"]["bytes_reclaimed"], 0)
            self.assertFalse(refused["result"]["capacity_freed"])
            self.assertFalse(refused["result"]["deletes_copy"])
        self.assertTrue((checkpoint / "checkpoint.json").is_file())
        self.assertFalse(any(self.ledger.rglob("*.json")))
        with self.assertRaises(ValueError):
            self.custody.handoff(uuid4().hex, checkpoint_id=operation, authorize=None)
        self.assertTrue((checkpoint / "critical.sealed").is_file())
        self.now = captured + MAX_AGE_NS - 1
        dispose_calls = []

        def dispose_authorize(*args):
            dispose_calls.append(args)
            return True

        early = self.custody.dispose(uuid4().hex, checkpoint_id=operation, authorize=dispose_authorize)
        self.assertEqual(early["reason"], "read_window_open")
        self.assertEqual(early["result"]["bytes_reclaimed"], 0)
        self.assertFalse(early["result"]["capacity_freed"])
        self.assertEqual(dispose_calls, [])
        self.assertTrue((checkpoint / "checkpoint.json").is_file())
        self.now = captured + MAX_AGE_NS
        handed = self.custody.handoff(uuid4().hex, checkpoint_id=operation, authorize=self.allow("handoff"))
        self.assertEqual(handed["status"], "known")
        denied = self.custody.dispose(uuid4().hex, checkpoint_id=operation, authorize=self.allow("handoff"))
        self.assertEqual(denied["reason"], "custody_not_authorized")
        self.assertFalse(denied["result"]["capacity_freed"])
        self.assertTrue((checkpoint / "critical.sealed").is_file())
        with self.assertRaisesRegex(ValueError, "live Core profile"):
            CustodyDisposal(self.repository, self.profile, self.profile / "ledger", seal=seal,
                            unseal=unseal, clock=lambda: self.now)
        with self.assertRaisesRegex(ValueError, "external repository"):
            CustodyDisposal(self.repository, self.profile, self.repository / "ledger", seal=seal,
                            unseal=unseal, clock=lambda: self.now)

    def test_rotation_keeps_each_copy_until_that_copy_window_ends(self):
        day = datetime(2026, 6, 1, tzinfo=timezone.utc)
        day += timedelta(days=(7 - day.weekday()) % 7)
        start = int(day.timestamp()) * 1_000_000_000
        self.now = start + 24 * HOUR + 1_000_000_000
        operations = []
        for index in range(25):
            _, operation, _ = self.publish(start + index * HOUR)
            operations.append(operation)
        status = self.custody.status()
        self.assertFalse(status["deletes_on_rotation"])
        self.assertEqual(status["rotation"], "classified")
        self.assertEqual(len(status["in_policy"]), 24)
        self.assertEqual(status["retained_outside_policy"], [operations[0]])
        self.assertEqual(status["guest_disks"], "uncovered")
        self.assertEqual(status["guest_operation_journals"], "uncovered")
        self.assertEqual(status["member_files"], "uncovered")
        self.assertEqual(status["physical_disposal"], "uncovered")
        self.assertFalse(status["dispatch_enabled"])
        self.assertFalse(status["backup_operational"])
        self.assertFalse(status["durable"])
        oldest = self.repository / "checkpoints" / operations[0] / "checkpoint.json"
        self.assertTrue(oldest.is_file())
        refused = self.custody.handoff(uuid4().hex, checkpoint_id=operations[0],
                                       authorize=self.allow("handoff"))
        self.assertEqual(refused["reason"], "read_window_open")
        self.assertTrue(oldest.is_file())
        covered = self.custody.handoff(uuid4().hex, checkpoint_id=operations[-1],
                                       authorize=self.allow("handoff"))
        self.assertEqual(covered["reason"], "read_window_open")
        self.assertTrue((self.repository / "checkpoints" / operations[-1] / "checkpoint.json").is_file())
        self.now = start + MAX_AGE_NS
        handed = self.custody.handoff(uuid4().hex, checkpoint_id=operations[0],
                                      authorize=self.allow("handoff"))
        self.assertEqual(handed["status"], "known")
        self.assertTrue(oldest.is_file())
        self.assertIn(operations[0], self.custody.status()["handed_off"])
        self.assertNotIn(operations[0], self.custody.status()["in_policy"])
        self.assertIn(operations[-1], self.custody.status()["in_policy"])

    def test_disposal_preserves_memory_dependencies_and_original_receipts(self):
        captured = self.now - 2 * HOUR
        keeper_captured = self.now - HOUR
        memory = _memory()
        _, original, _ = self.publish(captured, memories=memory)
        _, keeper, _ = self.publish(keeper_captured, memories=memory)
        _, other, _ = self.publish(captured, memories=_memory(source_id=OTHER_SOURCE, operation_id="8" * 32,
                                                             arguments_hash="7" * 64))
        self.now = keeper_captured + MAX_AGE_NS
        for operation in (original, keeper, other):
            self.assertEqual(self.custody.handoff(uuid4().hex, checkpoint_id=operation,
                                                  authorize=self.allow("handoff"))["status"], "known")
        blocked = self.custody.dispose(uuid4().hex, checkpoint_id=other, authorize=self.allow("dispose"))
        self.assertEqual(blocked["reason"], "custody_obligation_retained")
        self.assertEqual(blocked["result"]["bytes_reclaimed"], 0)
        self.assertFalse(blocked["result"]["capacity_freed"])
        self.assertTrue((self.repository / "checkpoints" / other / "critical.sealed").is_file())
        reclaimed = self._dispose(original)
        self.assertEqual(reclaimed["status"], "known")
        self.assertTrue(reclaimed["result"]["capacity_freed"])
        self.assertGreater(reclaimed["result"]["bytes_reclaimed"], 0)
        self.assertFalse((self.repository / "checkpoints" / original).exists())
        preserved = unseal((self.repository / "checkpoints" / keeper / "critical.sealed").read_bytes())
        self.assertIn(RECORD.encode(), preserved)
        self.assertIn(SOURCE.encode(), preserved)
        self.assertIn(RECEIPT.encode(), preserved)
        self.assertIn(ARGUMENTS.encode(), preserved)
        second = self.custody.dispose(uuid4().hex, checkpoint_id=keeper, authorize=self.allow("dispose"))
        self.assertEqual(second["reason"], "custody_obligation_retained")
        self.assertFalse(second["result"]["capacity_freed"])
        self.assertTrue((self.repository / "checkpoints" / keeper / "checkpoint.json").is_file())
        self.assertEqual((self.profile / "member-file.txt").read_bytes(), b"member-file-stays")
        self.assertEqual((self.profile / "guest-disk.img").read_bytes(), b"guest-disk-stays")

    def test_unreadable_neighbor_blocks_reclamation_of_an_empty_copy(self):
        captured = self.now - HOUR
        _, target, digest_value = self.publish(captured)
        _, neighbor, _ = self.publish(captured - HOUR)
        sealed = self.repository / "checkpoints" / neighbor / "critical.sealed"
        payload = bytearray(sealed.read_bytes())
        payload[-1] ^= 0x01
        sealed.write_bytes(payload)
        sealed.chmod(0o600)
        self.now = captured + MAX_AGE_NS
        self.assertEqual(self.custody.handoff(uuid4().hex, checkpoint_id=target,
                                              authorize=self.allow("handoff"))["status"], "known")
        refused = self.custody.dispose(uuid4().hex, checkpoint_id=target, authorize=self.allow("dispose"))
        self.assertEqual(refused["reason"], "custody_obligation_unreadable")
        self.assertEqual(refused["result"]["bytes_reclaimed"], 0)
        self.assertFalse(refused["result"]["capacity_freed"])
        self.assertTrue((self.repository / "checkpoints" / target / "checkpoint.json").is_file())
        self.assertEqual(self.backup.verify(target, expected_digest=digest_value)["bundle_digest"], digest_value)

    def test_authorized_reclamation_frees_only_the_named_checkpoint(self):
        captured = self.now - HOUR
        folder, operation, digest_value = self.publish(captured)
        _, other, other_digest = self.publish(captured - HOUR)
        paths = [self.repository / "checkpoints" / operation / name
                 for name in ("manifest.sealed", "critical.sealed", "checkpoint.json")]
        expected_bytes = sum(path.stat().st_size for path in paths)
        self.now = captured + MAX_AGE_NS
        self.assertEqual(self.custody.dispose(uuid4().hex, checkpoint_id=operation,
                                              authorize=self.allow("dispose"))["reason"], "custody_not_ended")
        self.assertTrue(paths[0].is_file())
        handoff_id = uuid4().hex
        self.custody.handoff(handoff_id, checkpoint_id=operation, authorize=self.allow("handoff"))
        dispose_id = uuid4().hex
        result = self.custody.dispose(dispose_id, checkpoint_id=operation, authorize=self.allow("dispose"))
        self.assertEqual(result["status"], "known")
        self.assertEqual(result["result"]["bytes_reclaimed"], expected_bytes)
        self.assertTrue(result["result"]["capacity_freed"])
        self.assertTrue(result["result"]["deletes_copy"])
        self.assertEqual(result["result"]["physical_disposal"], "uncovered")
        self.assertEqual(result["result"]["guest_disks"], "uncovered")
        self.assertEqual(result["result"]["member_files"], "uncovered")
        self.assertFalse(result["result"]["backup_operational"])
        self.assertFalse((self.repository / "checkpoints" / operation).exists())
        self.assertTrue((self.repository / "disposals" / (operation + ".json")).is_file())
        self.assertEqual(self.custody.dispose(dispose_id, checkpoint_id=operation,
                                              authorize=lambda *args: False), result)
        self.assertEqual(self.backup.verify(other, expected_digest=other_digest)["bundle_digest"], other_digest)
        with self.assertRaisesRegex(ValueError, "ended"):
            self.backup.publish(folder, operation, expected_digest=digest_value)
        self.assertEqual((self.profile / "member-file.txt").read_bytes(), b"member-file-stays")
        self.assertEqual((self.profile / "guest-disk.img").read_bytes(), b"guest-disk-stays")
        self.assertEqual(self.custody.status()["reclaimed"], [operation])
        self.assertEqual(self.custody.status()["reclaimed_bytes"], expected_bytes)
        self.assertNotIn(operation, self.custody.status()["retained_outside_policy"])
        self.now = captured - HOUR - 1
        rolled = self.custody.dispose(uuid4().hex, checkpoint_id=other, authorize=self.allow("dispose"))
        self.assertEqual(rolled["reason"], "custody_clock_rollback")
        self.assertTrue((self.repository / "checkpoints" / other / "checkpoint.json").is_file())

    def test_reclamation_frees_a_checkpoint_slot_without_reusing_the_operation(self):
        original_limit = ExternalBackup.MAX_CHECKPOINTS
        ExternalBackup.MAX_CHECKPOINTS = 1
        try:
            backup = ExternalBackup(self.repository, self.profile, seal=seal, unseal=unseal,
                                    clock=lambda: self.now)
            custody = CustodyDisposal(self.repository, self.profile, self.root / "slot-ledger",
                                     seal=seal, unseal=unseal, clock=lambda: self.now)
            captured = self.now - HOUR
            folder, operation, digest_value = self.bundle(captured)
            self.assertEqual(backup.publish(folder, operation, expected_digest=digest_value)["state"], "complete")
            extra_folder, extra_operation, extra_digest = self.bundle(captured)
            with self.assertRaisesRegex(ValueError, "budget"):
                backup.publish(extra_folder, extra_operation, expected_digest=extra_digest)
            self.now = captured + MAX_AGE_NS
            self.assertEqual(custody.handoff(uuid4().hex, checkpoint_id=operation,
                                             authorize=self.allow("handoff"))["status"], "known")
            self.assertEqual(custody.dispose(uuid4().hex, checkpoint_id=operation,
                                             authorize=self.allow("dispose"))["status"], "known")
            self.now = captured + 2 * HOUR
            self.assertEqual(backup.publish(extra_folder, extra_operation, expected_digest=extra_digest)["state"],
                             "complete")
            with self.assertRaisesRegex(ValueError, "ended"):
                backup.publish(folder, operation, expected_digest=digest_value)
            self.assertTrue((self.repository / "checkpoints" / extra_operation / "checkpoint.json").is_file())
            self.assertFalse((self.repository / "checkpoints" / operation).exists())
        finally:
            ExternalBackup.MAX_CHECKPOINTS = original_limit

    def test_interrupted_reclamation_stays_unconfirmed_and_does_not_finish(self):
        captured = self.now - HOUR
        _, operation, digest_value = self.publish(captured)
        checkpoint = self.repository / "checkpoints" / operation / "checkpoint.json"
        self.now = captured + MAX_AGE_NS
        self.custody.handoff(uuid4().hex, checkpoint_id=operation, authorize=self.allow("handoff"))
        _private(self.repository / "disposals", b"not-a-directory")
        calls = []

        def authorize(*args):
            calls.append(args)
            return True

        dispose_id = uuid4().hex
        result = self.custody.dispose(dispose_id, checkpoint_id=operation, authorize=authorize)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "reclamation_unconfirmed")
        self.assertEqual(result["result"]["bytes_reclaimed"], 0)
        self.assertFalse(result["result"]["capacity_freed"])
        self.assertFalse(result["result"]["deletes_copy"])
        self.assertTrue(checkpoint.is_file())
        self.assertEqual(len(calls), 1)
        (self.repository / "disposals").unlink()
        retry = self.custody.dispose(dispose_id, checkpoint_id=operation, authorize=authorize)
        self.assertEqual(retry, result)
        self.assertEqual(len(calls), 1)
        self.assertTrue(checkpoint.is_file())
        self.assertEqual(self.backup.verify(operation, expected_digest=digest_value)["bundle_digest"],
                         digest_value)
        self.assertEqual(self.custody.status()["reclamation_unconfirmed"], [operation])
        self.assertEqual(self.custody.status()["reclaimed_bytes"], 0)

    def _dispose(self, operation):
        return self.custody.dispose(uuid4().hex, checkpoint_id=operation, authorize=self.allow("dispose"))

    @staticmethod
    def _raise(*_args):
        raise RuntimeError("authority unavailable")
