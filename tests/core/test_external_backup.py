"""Offline publication reaches a separate repository without becoming operational."""

import hashlib
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from types import SimpleNamespace
from unittest.mock import patch

from reef._foundation import canonical, digest
from reef.core import ExternalBackup, RecoveryView
from reef.core._impl.recovery import EXCLUDED, FORMAT, UNCOVERED


HOUR = 3_600_000_000_000
DAY = 24 * HOUR
MAX_AGE_NS = 30 * 86400 * 10 ** 9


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


class ExternalBackupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.profile = self.root / "profile"
        self.repository = self.root / "repository"
        self.profile.mkdir(mode=0o700)
        self.repository.mkdir(mode=0o700)
        self.now = 1_800_000_000_000_000_000
        self.backup = ExternalBackup(self.repository, self.profile, seal=seal, unseal=unseal,
                                     clock=lambda: self.now)

    def bundle(self, captured_at, *, secret=False, extra=False, scope="scope", operation=None):
        operation = uuid4().hex if operation is None else operation
        folder = self.root / uuid4().hex
        folder.mkdir(mode=0o700)
        payload = {
            "configuration": {"profile_id": "a" * 32, "scope": scope, "budgets": {}},
            "members": {"members": []},
            "brains": {"bindings": []},
            "habitats": {"allocations": []},
            "memories": {"state": "not_selected", "members": []},
            "core": {"conversations": []},
        }
        if secret:
            payload["core"]["refresh_token"] = "secret-value"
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
        if extra:
            _private(folder / "tokens.json", b"oauth-token-value")
        return folder, operation, digest(manifest)

    def published(self, captured_at=None):
        captured_at = self.now - HOUR if captured_at is None else captured_at
        folder, operation, digest_value = self.bundle(captured_at)
        result = self.backup.publish(folder, operation, expected_digest=digest_value)
        self.assertEqual(result["state"], "complete", result)
        return folder, operation, digest_value, result

    def test_complete_artifacts_arrive_sealed_and_exclude_secret_material(self):
        folder, operation, digest_value, result = self.published()
        original = (folder / "critical.json").read_bytes()
        stored = self.repository / "checkpoints" / operation / "critical.sealed"
        self.assertTrue(stored.is_file())
        self.assertNotEqual(stored.read_bytes(), original)
        self.assertNotIn(original, stored.read_bytes())
        self.assertFalse(any(path.name == "critical.json" for path in self.repository.rglob("*")))
        verified = self.backup.verify(operation, expected_digest=digest_value)
        self.assertEqual(verified["bundle_digest"], digest_value)
        self.assertEqual(verified["excluded"], list(EXCLUDED))
        self.assertFalse(result["backup_operational"])
        self.assertFalse(result["dispatch_enabled"])
        status = self.backup.status(local={"local_export": "local_staging_only"})
        self.assertEqual(status["local_export"], "local_staging_only")
        self.assertEqual(status["external_coverage"], "verified")
        self.assertIs(status["external_backup_required"], False)
        self.assertEqual(status["recovery_readiness"], "not_established")
        self.assertFalse(status["backup_operational"])
        self.assertEqual(status["checkpoint_age_target"], "not_claimed")
        self.assertEqual(status["restore_target"], "not_claimed")
        self.assertEqual(status["repository_durability"], "local_directory_only")
        self.assertIn("encrypted_external_repository", status["uncovered"])
        self.assertEqual(status["covered_operation_id"], operation)
        self.assertGreater(status["external_checkpoint_age_ns"], 0)

    def test_plaintext_seal_secret_fields_and_extra_files_do_not_publish(self):
        captured = self.now - HOUR
        folder, operation, digest_value = self.bundle(captured)
        exposed = ExternalBackup(self.repository, self.profile, seal=lambda payload: payload,
                                 unseal=lambda payload: payload, clock=lambda: self.now)
        with self.assertRaisesRegex(ValueError, "seal"):
            exposed.publish(folder, operation, expected_digest=digest_value)
        self.assertFalse((self.repository / "checkpoints").exists())
        secret_folder, secret_operation, secret_digest = self.bundle(captured, secret=True)
        with self.assertRaisesRegex(ValueError, "excluded secret"):
            self.backup.publish(secret_folder, secret_operation, expected_digest=secret_digest)
        self.assertNotIn(b"secret-value", b"".join(path.read_bytes() for path in self.repository.rglob("*")
                                                    if path.is_file()))
        extra_folder, extra_operation, extra_digest = self.bundle(captured, extra=True)
        with self.assertRaisesRegex(ValueError, "Unexpected recovery bundle member"):
            self.backup.publish(extra_folder, extra_operation, expected_digest=extra_digest)
        self.assertFalse(any(path.name == "tokens.json" for path in self.repository.rglob("*")))
        self.assertNotIn(b"oauth-token-value", b"".join(path.read_bytes() for path in self.repository.rglob("*")
                                                        if path.is_file()))

    def test_interruption_and_retry_do_not_publish_success(self):
        folder, operation, digest_value, _ = self.published()
        checkpoint = self.repository / "checkpoints" / operation / "checkpoint.json"
        checkpoint.unlink()
        retry = self.backup.publish(folder, operation, expected_digest=digest_value)
        self.assertEqual(retry["state"], "unknown")
        self.assertEqual(retry["reason"], "publication_unconfirmed")
        self.assertFalse(checkpoint.exists())
        self.assertEqual(self.backup.status()["external_coverage"], "incomplete")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            self.backup.verify(operation, expected_digest=digest_value)

    def test_corruption_and_missing_dependencies_fail_verification(self):
        folder, operation, digest_value, _ = self.published()
        sealed = self.repository / "checkpoints" / operation / "critical.sealed"
        payload = bytearray(sealed.read_bytes())
        payload[-1] ^= 0x01
        sealed.write_bytes(payload)
        sealed.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "corrupt"):
            self.backup.verify(operation, expected_digest=digest_value)
        self.assertEqual(self.backup.status()["external_coverage"], "damaged")
        sealed.write_bytes(seal((folder / "critical.json").read_bytes()))
        sealed.chmod(0o600)
        sealed.unlink()
        with self.assertRaisesRegex(ValueError, "missing a sealed dependency"):
            self.backup.verify(operation, expected_digest=digest_value)
        changed, changed_operation, changed_digest = self.bundle(self.now - HOUR, scope="changed")
        self.backup.publish(changed, changed_operation, expected_digest=changed_digest)
        record_path = self.repository / "checkpoints" / changed_operation / "checkpoint.json"
        record = record_path.read_text(encoding="ascii")
        critical = self.repository / "checkpoints" / changed_operation / "critical.sealed"
        opened = unseal(critical.read_bytes())
        self.assertIn(b"changed", opened)
        mutated = opened.replace(b"changed", b"tampered", 1)
        sealed_mutated = seal(mutated)
        critical.write_bytes(sealed_mutated)
        critical.chmod(0o600)
        record = record.replace(hashlib.sha256(seal(opened)).hexdigest(),
                                hashlib.sha256(sealed_mutated).hexdigest(), 1)
        record_path.write_bytes(record.encode("ascii"))
        record_path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "changed recovery payload|dependency"):
            self.backup.verify(changed_operation, expected_digest=changed_digest)

    def test_original_v2_chat_layout_can_still_be_staged_looked_up_and_sealed(self):
        import json
        from time import time_ns

        self.now = time_ns()
        folder, operation, _ = self.bundle(self.now - HOUR)
        actor, original = uuid4().hex, uuid4().hex
        row = {"operation_id": original, "actor": actor}
        part = canonical({"operation_id": operation, "index": 0, "records": [["operations", row]]}).encode()
        _private(folder / "chat-00000000.json", part)
        payload = json.loads((folder / "critical.json").read_bytes())
        payload["core"]["conversations"] = {"state": "partitioned", "rows": {"operations": 1}}
        encoded = (canonical(payload) + "\n").encode()
        (folder / "critical.json").write_bytes(encoded)
        manifest = json.loads((folder / "manifest.json").read_bytes())
        inventory = len(part).to_bytes(8, "big") + hashlib.sha256(part).digest()
        manifest.update(format="reef-critical-recovery-v2", payload_bytes=len(encoded),
                        payload_sha256=hashlib.sha256(encoded).hexdigest(),
                        chat_parts={"count": 1, "bytes": len(part), "sha256": hashlib.sha256(inventory).hexdigest()})
        manifest["sections"]["core"] = digest(payload["core"])
        (folder / "manifest.json").write_text(canonical(manifest))
        trusted = digest(manifest)
        destination = self.root / "legacy"
        RecoveryView.stage(folder, destination, uuid4().hex, expected_digest=trusted)
        view = RecoveryView(destination, authorize=lambda *_: True)
        self.assertEqual(view.lookup(actor, original)["status"], "known")
        self.assertEqual(view.lookup(uuid4().hex, original)["status"], "unknown")
        rights = iter((True, False))
        view.authorize = lambda *_: next(rights)
        self.assertEqual(view.member(actor)["status"], "rejected")
        view.authorize = lambda *_: True
        (destination / "chat-00000000.json").unlink()
        with self.assertRaises((OSError, ValueError)):
            view.member(actor)
        with self.assertRaises((OSError, ValueError)):
            view.memory(actor, {"record_id": uuid4().hex, "revision": "c" * 64})
        self.assertEqual(self.backup.publish(folder, operation, expected_digest=trusted)["state"], "complete")
        self.assertEqual(self.backup.verify(operation, expected_digest=trusted)["bundle_digest"], trusted)

    def test_checkpoint_age_follows_capture_not_attempt_publication_or_reverification(self):
        from tools.reef_desktop import recovery_view

        captured = self.now - HOUR
        _, operation, trusted, _ = self.published(captured)
        local = {"local_export": "local_staging_only", "last_local_capture_ns": self.now - 1,
                 "last_attempt_ns": self.now}
        initial = self.backup.status(local=local)
        self.assertFalse(initial["checkpoint_age_alert"])
        self.now += 1
        self.backup.verify(operation, expected_digest=trusted)
        status = self.backup.status(local=local)
        self.assertEqual(status["last_attempt_ns"], captured + HOUR)
        self.assertEqual(status["last_local_capture_ns"], captured + HOUR - 1)
        self.assertEqual(status["last_external_capture_ns"], captured)
        self.assertEqual(status["external_checkpoint_age_ns"], HOUR + 1)
        self.assertTrue(status["checkpoint_age_alert"])
        summary = recovery_view(status)["summary"]
        for label in ("Last attempt", "Local capture", "Verified external capture", "older than one hour"):
            self.assertIn(label, summary)
        self.assertFalse(status["backup_operational"])

    def test_retention_keeps_history_without_deleting_or_claiming_readiness(self):
        day = datetime(2026, 6, 1, tzinfo=timezone.utc)
        day += timedelta(days=(7 - day.weekday()) % 7)
        start = int(day.timestamp()) * 1_000_000_000
        self.now = start + 24 * HOUR + 1_000_000_000
        operations = []
        for index in range(25):
            _, operation, _, _ = self.published(start + index * HOUR)
            operations.append(operation)
        status = self.backup.status(local={"state": "not_configured"})
        self.assertEqual(len(status["covered_operation_ids"]), 24)
        self.assertNotIn(operations[0], status["covered_operation_ids"])
        self.assertEqual(status["covered_operation_id"], operations[-1])
        self.assertEqual(status["retained_outside_coverage"], 1)
        self.assertTrue((self.repository / "checkpoints" / operations[0] / "checkpoint.json").is_file())
        self.assertEqual(status["recovery_readiness"], "not_established")
        self.assertEqual(status["checkpoint_age_target"], "not_claimed")
        lone_repository = self.root / "aged"
        lone_repository.mkdir(mode=0o700)
        aged = ExternalBackup(lone_repository, self.profile, seal=seal, unseal=unseal,
                              clock=lambda: self.now)
        captured = start
        folder, operation, digest_value = self.bundle(captured)
        self.now = captured + DAY
        self.assertEqual(aged.publish(folder, operation, expected_digest=digest_value)["state"], "complete")
        self.now = captured + MAX_AGE_NS
        aged_status = aged.status()
        self.assertEqual(aged_status["external_coverage"], "expired")
        self.assertGreater(aged_status["next_publication_peak_bytes"], 0)
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=1)):
            self.assertTrue(aged.status()["storage_alert"])
        self.assertEqual(aged_status["recovery_readiness"], "not_established")
        self.assertIsNone(aged_status["external_checkpoint_age_ns"])
        self.assertTrue((lone_repository / "checkpoints" / operation / "checkpoint.json").is_file())
        self.assertEqual(aged.verify(operation, expected_digest=digest_value)["bundle_digest"], digest_value)
        stale_folder, stale_operation, stale_digest = self.bundle(captured)
        with self.assertRaisesRegex(ValueError, "30-day"):
            aged.publish(stale_folder, stale_operation, expected_digest=stale_digest)
        self.assertFalse((lone_repository / "checkpoints" / stale_operation).exists())

    def test_location_conflicts_and_clock_rollback(self):
        inside = self.profile / "repository"
        inside.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, "live Core profile"):
            ExternalBackup(inside, self.profile, seal=seal, unseal=unseal)
        child = self.repository / "child-profile"
        child.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, "live Core profile"):
            ExternalBackup(self.repository, child, seal=seal, unseal=unseal)
        shutil.rmtree(child)
        nested = self.root / "nested-profile"
        nested.mkdir(mode=0o700)
        with self.assertRaisesRegex(ValueError, "live Core profile"):
            ExternalBackup(self.root, nested, seal=seal, unseal=unseal)
        folder, operation, digest_value = self.bundle(self.now - HOUR)
        with self.assertRaisesRegex(ValueError, "staged bundle"):
            self.backup.publish(self.repository, operation, expected_digest=digest_value)
        self.now = 1_700_000_000_000_000_000
        with self.assertRaisesRegex(ValueError, "clock"):
            self.backup.publish(folder, operation, expected_digest=digest_value)
        self.assertFalse((self.repository / "checkpoints" / operation).exists())
        self.now = 1_800_000_000_000_000_000
        first = self.backup.publish(folder, operation, expected_digest=digest_value)
        second = self.backup.publish(folder, operation, expected_digest=digest_value)
        self.assertEqual(second, first)
        self.now = 1_700_000_000_000_000_000
        self.assertEqual(self.backup.status()["external_coverage"], "unavailable")
        self.now = 1_800_000_000_000_000_000
        other, _, other_digest = self.bundle(self.now - HOUR, scope="other", operation=operation)
        with self.assertRaisesRegex(ValueError, "conflicts"):
            self.backup.publish(other, operation, expected_digest=other_digest)
        self.assertEqual(self.backup.verify(operation, expected_digest=digest_value)["bundle_digest"],
                         digest_value)

    def test_shared_device_honors_host_reserve_before_first_external_copy(self):
        (self.profile / "conversations").mkdir(mode=0o700)
        folder, operation, expected = self.bundle(self.now)
        custom = ExternalBackup(self.repository, self.profile, seal=seal, unseal=unseal,
                                clock=lambda: self.now, host_reserve_bytes=512 << 20)
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=400 << 20)):
            self.assertFalse(self.backup.status()["storage_alert"])
            self.assertTrue(custom.status()["storage_alert"])
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=64 << 20)):
            self.assertTrue(self.backup.status()["storage_alert"])
            with self.assertRaisesRegex(ValueError, "capacity"):
                self.backup.publish(folder, operation, expected_digest=expected)
        self.assertFalse((self.repository / "checkpoints" / operation).exists())

    def test_incomplete_directories_do_not_use_up_a_publish_count_or_hide_disk_pressure(self):
        _, original, trusted, _ = self.published(self.now - HOUR)
        for index in range(1023):
            (self.repository / "checkpoints" / f"{index:032x}").mkdir(mode=0o700)
        folder, operation, expected = self.bundle(self.now)
        with patch("shutil.disk_usage", return_value=SimpleNamespace(free=1)):
            alert = self.backup.status()
            self.assertTrue(alert["storage_alert"])
            self.assertGreater(alert["repository_storage_bytes"], 0)
            self.assertGreater(alert["next_publication_peak_bytes"], 1)
            with self.assertRaisesRegex(ValueError, "capacity"):
                self.backup.publish(folder, operation, expected_digest=expected)
        self.assertFalse((self.repository / "checkpoints" / operation).exists())
        self.assertEqual(self.backup.publish(folder, operation, expected_digest=expected)["state"], "complete")
        reopened = ExternalBackup(self.repository, self.profile, seal=seal, unseal=unseal, clock=lambda: self.now)
        status = reopened.status()
        self.assertEqual(status["incomplete_checkpoints"], 1023)
        self.assertEqual(status["external_coverage"], "verified")
        self.assertEqual(reopened.verify(original, expected_digest=trusted)["bundle_digest"], trusted)

    def test_equal_buckets_are_stable_and_older_covered_damage_is_visible(self):
        _, older_operation, _, _ = self.published(self.now - 2 * HOUR)
        _, newer_operation, newer_digest, _ = self.published(self.now - HOUR)
        _, early_operation, _, _ = self.published(self.now - 3 * HOUR)
        _, late_operation, _, _ = self.published(self.now - 3 * HOUR)
        status = self.backup.status()
        self.assertEqual(status["external_coverage"], "verified")
        self.assertIn(older_operation, status["covered_operation_ids"])
        self.assertIn(newer_operation, status["covered_operation_ids"])
        self.assertIn(max(early_operation, late_operation), status["covered_operation_ids"])
        self.assertNotIn(min(early_operation, late_operation), status["covered_operation_ids"])
        sealed = self.repository / "checkpoints" / older_operation / "critical.sealed"
        payload = bytearray(sealed.read_bytes())
        payload[-1] ^= 0x01
        sealed.write_bytes(payload)
        sealed.chmod(0o600)
        self.assertEqual(self.backup.status()["external_coverage"], "damaged")
        self.assertEqual(self.backup.verify(newer_operation, expected_digest=newer_digest)["bundle_digest"],
                         newer_digest)

    def test_unexpected_repository_material_is_refused(self):
        _private(self.repository / "oauth.txt", b"provider-secret")
        with self.assertRaisesRegex(ValueError, "unexpected"):
            ExternalBackup(self.repository, self.profile, seal=seal, unseal=unseal)
