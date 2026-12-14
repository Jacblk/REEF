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

    def bundle(self, captured_at, *, memories=None, operation=None, scope="scope"):
        operation = uuid4().hex if operation is None else operation
        folder = self.root / uuid4().hex
        folder.mkdir(mode=0o700)
        payload = {
            "configuration": {"profile_id": "a" * 32, "scope": scope, "budgets": {}},
            "members": {"members": []},
            "brains": {"bindings": []},
            "habitats": {"allocations": []},
            "memories": {"state": "not_selected", "members": []} if memories is None else memories,
            "core": {"conversations": []},
        }
        encoded = (canonical(payload) + "\n").encode("ascii")
        manifest = {
            "format": FORMAT, "operation_id": operation, "request_hash": "b" * 64,
            "profile_id": "a" * 32, "scope": scope, "captured_at_ns": captured_at,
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
        self.assertEqual(self.backup.status()["disposed_checkpoints"], 1)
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

    def test_legacy_handoff_disposal_and_repository_markers_continue_beyond_4096(self):
        captured = self.now - HOUR
        folder, target, trusted = self.publish(captured)
        for directory in (self.ledger / "handoffs", self.ledger / "disposals", self.repository / "disposals"):
            directory.mkdir(mode=0o700)
        for i in range(4096):
            checkpoint = f"{i:032x}"
            record = {"profile_id": "a" * 32, "captured_at_ns": captured, "bundle_digest": "c" * 64}
            handoff = dict(record, format="reef-custody-handoff-v1", operation_id=f"{i+4096:032x}",
                           checkpoint_id=checkpoint, effect="read_only_handoff")
            disposal = dict(record, format="reef-custody-disposal-v1", operation_id=f"{i+8192:032x}",
                            checkpoint_id=checkpoint, state="complete", reason=None, bytes_reclaimed=91,
                            capacity_freed=True)
            marker = dict(record, format="reef-copy-disposal-v1", operation_id=checkpoint, bytes_reclaimed=91)
            for parent, kind, event in ((self.ledger, "handoffs", handoff), (self.ledger, "disposals", disposal),
                                        (self.repository, "disposals", marker)):
                _private(parent / kind / (event["operation_id"] + ".json"), canonical(event).encode())
        self.now = captured + MAX_AGE_NS
        done = self.custody.handoff(uuid4().hex, checkpoint_id=target, authorize=self.allow("handoff"))
        self.assertEqual(done["status"], "known", done)
        operation = uuid4().hex
        result = self.custody.dispose(operation, checkpoint_id=target, authorize=self.allow("dispose"))
        self.assertEqual(result["status"], "known", result)
        reopened = CustodyDisposal(self.repository, self.profile, self.ledger, seal=seal, unseal=unseal,
                                    clock=lambda: self.now)
        self.assertEqual(reopened.backup.status()["disposed_checkpoints"], 4097)
        self.assertEqual(reopened.dispose(operation, checkpoint_id=target, authorize=None), result)
        self.assertEqual(reopened.dispose(disposal["operation_id"], checkpoint_id=checkpoint,
                                          authorize=None)["result"]["bytes_reclaimed"], 91)
        with self.assertRaisesRegex(ValueError, "ended"):
            reopened.backup.publish(folder, target, expected_digest=trusted)

    def test_publication_after_reclamation_requires_a_different_operation(self):
        captured = self.now - HOUR
        folder, operation, digest_value = self.publish(captured)
        self.now = captured + MAX_AGE_NS
        self.assertEqual(self.custody.handoff(uuid4().hex, checkpoint_id=operation,
                                             authorize=self.allow("handoff"))["status"], "known")
        self.assertEqual(self._dispose(operation)["status"], "known")
        _, extra, _ = self.publish(self.now)
        with self.assertRaisesRegex(ValueError, "ended"):
            self.backup.publish(folder, operation, expected_digest=digest_value)
        self.assertTrue((self.repository / "checkpoints" / extra / "checkpoint.json").is_file())
        self.assertFalse((self.repository / "checkpoints" / operation).exists())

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
        second = self.custody.dispose(uuid4().hex, checkpoint_id=operation, authorize=authorize)
        self.assertEqual(second["reason"], "reclamation_unconfirmed")
        self.assertTrue(checkpoint.is_file())
        self.assertEqual(len(calls), 1)
        self.assertTrue(checkpoint.is_file())
        self.assertEqual(self.backup.verify(operation, expected_digest=digest_value)["bundle_digest"],
                         digest_value)
        self.assertEqual(self.custody.status()["reclamation_unconfirmed"], [operation])
        self.assertEqual(self.custody.status()["reclaimed_bytes"], 0)

    def _dispose(self, operation):
        return self.custody.dispose(uuid4().hex, checkpoint_id=operation, authorize=self.allow("dispose"))

    def rotating(self, authority=lambda *_: True):
        return CustodyDisposal(self.repository, self.profile, self.ledger, seal=seal, unseal=unseal,
                               clock=lambda: self.now, rotation_authorize=authority)

    def rolling_repository(self, authority=lambda *_: True):
        self.now = self.now // HOUR * HOUR + 20
        custody, policy = self.rotating(authority), uuid4().hex
        self.assertEqual(custody.preauthorize_rotation(policy, profile_id="a" * 32)["status"], "known")
        def publish(memories=None, *, scope="scope"):
            self.now += 1
            folder, op, trusted = self.bundle(self.now, memories=memories, scope=scope)
            result = custody.publish(folder, op, expected_digest=trusted, rotation_id=policy)
            self.assertEqual(result["state"], "complete", result)
            return op
        return custody, publish

    def test_only_a_new_point_in_the_same_scope_can_trigger_rotation(self):
        allow = False
        custody, publish = self.rolling_repository(lambda _, action, __: allow or action != "rotate")
        first, second = publish(), publish()
        allow = True
        other = publish(scope="another")
        status = custody.status()
        self.assertEqual(set(status["in_policy"]), {second, other})
        self.assertEqual(status["eligible_for_rotation"], [first])
        self.assertFalse(status["reclaimed"])
        self.assertEqual(self.backup.status()["covered_checkpoints"], 2)
        third = publish()
        status = custody.status()
        self.assertEqual(set(status["in_policy"]), {third, other})
        self.assertEqual(set(status["reclaimed"]), {first, second})

    def test_missing_revoked_or_unavailable_rotation_authority_cannot_end_custody(self):
        grant = uuid4().hex
        for denied in (None, lambda *_: 1, self._raise):
            custody = self.rotating(denied)
            result = custody.preauthorize_rotation(grant, profile_id="a" * 32)
            self.assertEqual(result["reason"], "custody_not_authorized")
            self.assertFalse(custody.status()["deletes_on_rotation"])
        denied_action = "dispose"
        custody, publish = self.rolling_repository(lambda _, action, __: action != denied_action)
        first, second = publish(), publish()
        status = custody.status()
        self.assertEqual(status["rotation_blocked"], {first: "custody_not_authorized"})
        self.assertFalse(status["handed_off"])
        self.assertFalse(status["reclaimed"])
        denied_action = "handoff"
        publish()
        status = custody.status()
        self.assertEqual(set(status["rotation_blocked"]), {first, second})
        self.assertFalse(status["handed_off"])
        self.assertFalse(status["reclaimed"])

    def test_required_source_and_exact_receipts_survive_automatic_rotation(self):
        custody, publish = self.rolling_repository()
        first = publish(_memory())
        second = publish(_memory(source_id=OTHER_SOURCE))
        third = publish(_memory(arguments_hash="8" * 64))
        report = custody.status()
        self.assertEqual(set(report["rotation_blocked"]), {first, second})
        self.assertFalse(report["reclaimed"])
        publish(_memory())
        report = custody.status()
        self.assertEqual(report["reclaimed"], [first])
        self.assertEqual(set(report["rotation_blocked"]), {second, third})

    def test_missing_enrolled_checkpoint_blocks_rotation_until_accounted_for(self):
        custody, publish = self.rolling_repository()
        first = publish()
        folder = self.repository / "checkpoints" / first
        folder.rename(self.root / "displaced")
        second = publish()
        third = publish()
        status = custody.status()
        self.assertEqual(status["rotation"], "unavailable")
        self.assertEqual(status["unaccounted"], [first])
        self.assertFalse(status["reclaimed"])
        (self.root / "displaced").rename(folder)
        self.assertEqual(custody.status()["unaccounted"], [])
        publish()
        self.assertEqual(set(custody.status()["reclaimed"]), {first, second, third})

    def test_unknown_damaged_and_unconfirmed_neighbors_block_rotation_without_hiding_new_publication(self):
        custody, publish = self.rolling_repository()
        first = publish()
        broken = self.repository / "checkpoints" / first / "critical.sealed"
        original = broken.read_bytes()
        broken.write_bytes(b"damaged")
        second = publish()
        report = custody.status()
        self.assertEqual(report["damaged"], [first])
        self.assertEqual(report["in_policy"], [second])
        self.assertFalse(report["reclaimed"])
        self.assertFalse(report["eligible_for_rotation"])
        broken.write_bytes(original)
        partial = self.repository / "checkpoints" / uuid4().hex
        partial.mkdir(mode=0o700)
        third = publish()
        report = custody.status()
        self.assertEqual(report["incomplete"], [partial.name])
        self.assertEqual(report["in_policy"], [third])
        self.assertEqual(set(report["rotation_blocked"]), {first, second})
        self.assertFalse(report["reclaimed"])
        partial.rmdir()
        self.assertEqual(set(custody.status()["eligible_for_rotation"]), {first, second})
        self.assertFalse(custody.status()["reclaimed"], "a status check cannot perform rotation")
        fourth = publish()
        report = custody.status()
        self.assertEqual(report["in_policy"], [fourth])
        self.assertEqual(set(report["reclaimed"]), {first, second, third})

    def test_uncertain_unlink_retains_charge_and_stops_further_rotation_across_restart(self):
        from unittest.mock import patch

        custody, publish = self.rolling_repository()
        first = publish()
        checkpoint = self.repository / "checkpoints" / first
        unlink = Path.unlink
        def interrupt(path, *args, **kwargs):
            if path.parent == checkpoint:
                raise OSError("disk unavailable")
            return unlink(path, *args, **kwargs)
        with patch.object(Path, "unlink", interrupt):
            second = publish()
        status = self.rotating().status()
        self.assertEqual(status["reclamation_unconfirmed"], [first])
        self.assertEqual(status["reclaimed_bytes"], 0)
        self.assertFalse(self.backup.status()["disposed_checkpoints"])
        publish()
        report = custody.status()
        self.assertEqual(report["reclamation_unconfirmed"], [first])
        self.assertEqual(report["rotation"], "unavailable")
        self.assertFalse(report["reclaimed"])
        self.assertTrue(checkpoint.exists())
        self.assertTrue((checkpoint.parent / second).exists())

    def test_preauthorized_rotation_only_enrolls_new_copies_and_runs_after_verified_publication(self):
        self.now = self.now // HOUR * HOUR + 10
        calls = []
        def authority(profile, action, identity):
            calls.append((profile, action, identity))
            return profile == "a" * 32
        custody, grant = self.rotating(authority), uuid4().hex
        prior = self.bundle(self.now - 1)
        granted = custody.preauthorize_rotation(grant, profile_id="a" * 32)
        self.assertEqual(granted["status"], "known", granted)
        def publish(bundle):
            folder, operation, trusted = bundle
            outcome = custody.publish(folder, operation, expected_digest=trusted, rotation_id=grant)
            self.assertEqual(outcome["state"], "complete", outcome)
            return outcome
        publish(prior)
        self.now += 10
        legacy = self.publish(self.now)
        publish(legacy)  # Re-observing the original cannot enroll an existing directory.
        self.now += 10
        candidate = self.bundle(self.now)
        publish(candidate)
        self.assertEqual(self.rotating(authority).preauthorize_rotation(grant, profile_id="a" * 32), granted)
        self.now += 10
        keeper = self.bundle(self.now)
        publish(keeper)
        report = self.rotating(authority).status()
        self.assertEqual(report["in_policy"], [keeper[1]])
        self.assertEqual(report["reclaimed"], [candidate[1]])
        self.assertEqual(report["handed_off"], [candidate[1]])
        self.assertEqual(set(report["retained_outside_policy"]), {prior[1], legacy[1]})
        self.assertEqual({c[2]["operation_id"] for c in calls if c[1] == "dispose"}, {candidate[1]})
        self.assertTrue(all(c[2]["bundle_digest"] == candidate[2] for c in calls if c[1] == "dispose"))
        self.assertEqual(self.backup.verify(keeper[1], expected_digest=keeper[2])["bundle_digest"], keeper[2])
        with self.assertRaisesRegex(ValueError, "ended"):
            publish(candidate)
        self.assertTrue(candidate[0].exists())
        self.assertFalse(report["backup_operational"])

    @staticmethod
    def _raise(*_args):
        raise RuntimeError("authority unavailable")
