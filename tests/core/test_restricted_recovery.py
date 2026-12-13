"""Recovery staging never reconstructs an executable Core profile."""

import json
import hashlib
from contextlib import closing
import os
import sqlite3
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import Core, RecoveryControls, RecoveryView, CoreService
from reef.core._impl.chat import store
from tests.core import test_runtime as fixtures


class RestrictedRecoveryTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member

    def export(self, *, members=(), authorize=lambda *args: False):
        destination = self.folder / uuid4().hex
        operation = uuid4().hex
        result = self.core.export_recovery(destination, operation, members=list(members), authorize=authorize)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["state"], "complete", result)
        return destination, operation, result["result"]["bundle_digest"]

    def restored(self, *, members=(), authorize=lambda *args: False, policy=None, clock=time.time_ns):
        bundle, _, digest = self.export(members=members, authorize=authorize)
        target = self.folder / uuid4().hex
        RecoveryView.stage(bundle, target, uuid4().hex, expected_digest=digest)
        return RecoveryView(target, authorize=policy, clock=clock)

    def test_connection_manifest_records_routes_without_secrets(self):
        secret = "reef-test-api-key-value"
        self.core.register_deepseek("paid-route")
        self.core.model_access("paid-route").set_key(secret)
        self.core.set_default_connection("paid-route")
        bundle, _, digest = self.export()
        payload = json.loads((bundle / "critical.json").read_text(encoding="ascii"))
        rows = {item["connection_id"]: item for item in payload["configuration"]["connection_manifest"]}
        self.assertEqual(set(rows), {"reef-core", "paid-route"})
        self.assertEqual(rows["paid-route"], {
            "connection_id": "paid-route", "provider": "DeepSeek", "model": "deepseek-flash",
            "endpoint": "https://api.deepseek.com/responses", "auth_method": "api_credentials"})
        self.assertEqual(rows["reef-core"]["provider"], "OpenAI")
        self.assertEqual(rows["reef-core"]["auth_method"], "oauth")
        self.assertEqual(rows["reef-core"]["endpoint"], "")
        self.assertEqual(payload["configuration"]["default_connection"], "paid-route")
        encoded = (bundle / "critical.json").read_text(encoding="ascii")
        self.assertNotIn(secret, encoded)
        self.assertNotIn("refresh_token", encoded)
        self.assertNotIn("api_key", encoded)
        published = json.loads((bundle / "manifest.json").read_text(encoding="ascii"))
        self.assertIn("oauth_tokens", published["excluded"])
        self.assertIn("provider_secrets", published["excluded"])
        restored = self.folder / "restored-connections"
        RecoveryView.stage(bundle, restored, uuid4().hex, expected_digest=digest)
        self.assertEqual(list(restored.rglob("api-key.json")), [])
        self.assertFalse((restored / "core.json").exists())
        with self.assertRaises((OSError, ValueError, PermissionError)):
            Core(restored, principal=self.principal, host_boot=self.host_boot)

    def test_export_is_scoped_and_staged_without_creating_an_executor(self):
        member = self.member(start=False)
        destination = self.folder / "bundle"
        operation = uuid4().hex
        result = self.core.export_recovery(destination, operation, members=[],
                                           authorize=lambda *args: False)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["state"], "complete")
        encoded = (destination / "critical.json").read_text(encoding="ascii")
        self.assertNotIn("Private member note", encoded)
        restored = self.folder / "restored"
        RecoveryView.stage(destination, restored, uuid4().hex,
                           expected_digest=result["result"]["bundle_digest"])
        view = RecoveryView(restored, authorize=lambda *args: False)
        status = view.status()
        self.assertFalse(status["dispatch_enabled"])
        self.assertFalse(status["backup_operational"])
        self.assertIn("guest_disks", status["uncovered"])
        self.assertEqual(view.member(member)["status"], "rejected")
        self.assertFalse((restored / "core.json").exists())
        with self.assertRaises((OSError, ValueError, PermissionError)):
            Core(restored, principal=self.principal, host_boot=self.host_boot)
        self.assertEqual(self.model_requests, [])
        self.assertEqual(self.driver.launches, [])

    def test_original_capture_retry_never_takes_a_new_checkpoint(self):
        bundle, operation, original_digest = self.export()
        member = self.member(start=False)
        retry = self.core.export_recovery(bundle, operation, members=[], authorize=lambda *args: False)
        self.assertEqual(retry["result"]["bundle_digest"], original_digest)
        self.assertNotIn(member, (bundle / "critical.json").read_text())
        conflict = self.core.export_recovery(self.folder / "another", operation,
                                             members=[], authorize=lambda *args: False)
        self.assertEqual(conflict["reason"], "operation_conflict")
        self.core = self.reopen()
        self.assertEqual(self.core.lookup_recovery(operation), retry)

    def test_chat_parts_outgrow_core_budget_and_preserve_original_owners_without_bodies(self):
        from reef.core._impl import collaboration

        member = self.member(start=False)
        opened, publish = uuid4().hex, uuid4().hex
        chat = self.core.open_private(member, opened)["result"]["conversation_id"]
        conversation = store(self.core)
        self.assertEqual(collaboration.execute(conversation, member, "publish",
            {"decision": "publish"}, publish)["status"], "known")
        original = uuid4().hex
        sent = conversation.send(conversation.human_id, chat, "PRIVATE BODY", original)
        wake = sent["result"]["wake"]["operation_id"]
        for _ in range(38):
            conversation.send(member, chat, "ANOTHER PRIVATE BODY", uuid4().hex)
        # Scale down only the capture and part budgets, leaving full data and
        # verification paths intact. The independent Core projection fits.
        with patch("reef.core._impl.recovery_sources._LIMIT", 24576), \
                patch("reef.core._impl.recovery.CHAT_PART_BYTES", 4096):
            bundle, _, trusted = self.export()
        parts = sorted(bundle.glob("chat-*.json"))
        self.assertGreater(len(parts), 1)
        self.assertTrue(all(0 < part.stat().st_size <= 4096 for part in parts))
        self.assertNotIn(b"PRIVATE BODY", b"".join(path.read_bytes() for path in bundle.iterdir()))
        target = self.folder / "split-restore"
        RecoveryView.stage(bundle, target, uuid4().hex, expected_digest=trusted)
        self.assertEqual(RecoveryView(target).lookup(member, wake)["status"], "rejected")
        view = RecoveryView(target, authorize=lambda *args: True)
        self.assertEqual(view.lookup(member, wake)["result"]["checkpoint_evidence"][0]["evidence"]["state"], "pending")
        self.assertEqual(view.lookup(member, original)["status"], "unknown")
        self.assertEqual(view.lookup(conversation.human_id, original)["status"], "known")
        self.assertEqual(view.lookup(conversation.human_id, wake)["status"], "unknown")
        self.assertEqual(view.lookup(member, opened)["status"], "unknown")
        self.assertEqual(view.lookup(conversation.human_id, opened)["status"], "known")
        self.assertEqual(view.lookup(member, publish)["status"], "known")
        self.assertEqual(view.lookup(conversation.human_id, publish)["status"], "unknown")
        self.assertEqual(self.model_requests, [])
        self.assertEqual(self.driver.launches, [])
        extra = target / "chat-99999999.json"
        extra.write_bytes(parts[0].read_bytes())
        with self.assertRaises(ValueError):
            view.lookup(member, wake)
        extra.unlink()
        (target / parts[-1].name).write_bytes(parts[0].read_bytes())
        with self.assertRaises(ValueError):
            view.lookup(member, wake)
        parts[0].unlink()
        with self.assertRaises((ValueError, OSError)):
            RecoveryView.stage(bundle, self.folder / "missing-part", uuid4().hex, expected_digest=trusted)

    def test_chat_parts_hold_one_cut_then_release_the_writer_before_publication(self):
        from reef.core._impl import recovery_parts

        member, before, later = self.member(start=False), uuid4().hex, uuid4().hex
        chat = self.core.open_private(member, uuid4().hex)["result"]["conversation_id"]
        conversations = store(self.core)
        for op in (before, *(uuid4().hex for _ in range(8))):
            self.assertEqual(conversations.send(member, chat, "In the capture", op)["status"], "known")
        capture = recovery_parts.Capture
        flush, publish = capture.flush, capture.publish
        observed = []

        def check_barrier(spool):
            for path in conversations.path, self.core._resources.path:
                with closing(sqlite3.connect(path, timeout=0)) as competing:
                    with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                        competing.execute("BEGIN IMMEDIATE")
            observed.append(spool.inventory.count)
            flush(spool)

        def intervene(spool, folder, write):
            self.assertEqual(conversations.send(member, chat, "After capture", later)["status"], "known")
            publish(spool, folder, write)

        with patch.object(capture, "flush", check_barrier), patch.object(capture, "publish", intervene), \
                patch("reef.core._impl.recovery.CHAT_PART_BYTES", 2048):
            bundle, _, trusted = self.export()
        self.assertGreater(len(observed), 1)
        self.assertEqual(conversations.lookup(member, later)["status"], "known")
        target = self.folder / "one-cut"
        RecoveryView.stage(bundle, target, uuid4().hex, expected_digest=trusted)
        view = RecoveryView(target, authorize=lambda *args: True)
        self.assertEqual(view.lookup(member, before)["status"], "known")
        self.assertEqual(view.lookup(member, later)["status"], "unknown")
        permissions = iter((True, False))
        view.authorize = lambda *args: next(permissions)
        self.assertEqual(view.lookup(member, before)["status"], "rejected")

    def test_external_checkpoint_includes_every_sealed_chat_part_and_preserves_disposal_rules(self):
        from reef.core import CustodyDisposal, ExternalBackup
        from tests.core.test_external_backup import seal, unseal

        member = self.member(start=False)
        chat = self.core.open_private(member, uuid4().hex)["result"]["conversation_id"]
        for _ in range(7):
            store(self.core).send(member, chat, "Private chatter", uuid4().hex)
        with patch("reef.core._impl.recovery.CHAT_PART_BYTES", 2048):
            bundle, op, digest = self.export()
        repository = self.folder / "independent"
        repository.mkdir(mode=0o700)
        now = time.time_ns()
        backup = ExternalBackup(repository, self.root, seal=seal, unseal=unseal, clock=lambda: now)
        result = backup.publish(bundle, op, expected_digest=digest)
        self.assertEqual(result["state"], "complete", result)
        checkpoint = repository / "checkpoints" / op
        files = sorted(checkpoint.glob("chat-*.sealed"))
        self.assertGreater(len(files), 1)
        self.assertEqual(backup.verify(op, expected_digest=digest)["bundle_digest"], digest)
        record = checkpoint / "checkpoint.json"
        original = record.read_bytes()
        custody = CustodyDisposal(repository, self.root, self.folder / "custody",
                                  seal=seal, unseal=unseal, clock=lambda: now)
        for key, value in (("profile_id", uuid4().hex), ("captured_at_ns", now - 31 * 86400 * 10**9)):
            record.write_text(json.dumps({**json.loads(original), key: value}, sort_keys=True,
                                         separators=(",", ":")) + "\n")
            with self.assertRaises(ValueError):
                backup.verify(op, expected_digest=digest)
            self.assertNotEqual(backup.status()["external_coverage"], "verified")
            self.assertNotEqual(custody.handoff(uuid4().hex, checkpoint_id=op,
                                                authorize=lambda *args: True)["status"], "known")
            record.write_bytes(original)
        last = files[-1].read_bytes()
        files[-1].write_bytes(files[0].read_bytes())
        self.assertEqual(backup.status()["external_coverage"], "damaged")
        files[-1].write_bytes(last)
        now += 31 * 86400 * 10**9
        refused = custody.dispose(uuid4().hex, checkpoint_id=op, authorize=lambda *args: False)
        self.assertNotEqual(refused["status"], "known")
        self.assertTrue(all(part.exists() for part in files))
        handoff = custody.handoff(uuid4().hex, checkpoint_id=op, authorize=lambda *args: True)
        self.assertEqual(handoff["status"], "known", handoff)
        disposed = custody.dispose(uuid4().hex, checkpoint_id=op, authorize=lambda *args: True)
        self.assertEqual(disposed["result"]["state"], "complete", disposed)
        self.assertFalse(checkpoint.exists())
        self.assertTrue(bundle.exists())

    def test_missing_current_controls_and_post_checkpoint_revocation_deny_reads(self):
        member = self.member(start=False)
        permitted = True
        calls = []
        def policy(profile, selected, action, reference):
            calls.append((profile, selected, action, reference))
            return permitted
        view = self.restored(policy=policy)
        self.assertEqual(view.member(member)["status"], "known")
        permitted = False
        self.assertEqual(view.member(member)["status"], "rejected")
        self.assertEqual(view.lookup(member, uuid4().hex)["status"], "rejected")
        view.authorize = lambda *args: 1
        self.assertEqual(view.member(member)["status"], "rejected")
        self.assertEqual(len(calls), 3)

    def test_absence_in_checkpoint_never_authorizes_replacement_execution(self):
        member = self.member(start=False)
        view = self.restored(policy=lambda *args: True)
        result = view.lookup(member, uuid4().hex)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "not_in_checkpoint_not_proof_of_nonexecution")
        self.assertFalse(view.status()["dispatch_enabled"])
        self.assertFalse(hasattr(view, "resume"))

    def test_partial_or_tampered_bundle_cannot_be_staged(self):
        bundle, _, digest = self.export()
        content = bundle / "critical.json"
        content.write_bytes(content.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "changed"):
            RecoveryView.stage(bundle, self.folder / "bad", uuid4().hex, expected_digest=digest)
        self.assertFalse((self.folder / "bad").exists())

    def test_restore_retry_is_original_and_conflicting_digest_is_rejected(self):
        bundle, _, digest = self.export()
        target, operation = self.folder / "restored", uuid4().hex
        first = RecoveryView.stage(bundle, target, operation, expected_digest=digest)
        self.assertEqual(first, RecoveryView.stage(bundle, target, operation, expected_digest=digest))
        with self.assertRaises(ValueError):
            RecoveryView.stage(bundle, target, uuid4().hex, expected_digest=digest)
        with self.assertRaises(ValueError):
            RecoveryView.stage(bundle, self.folder / "wrong", uuid4().hex, expected_digest="0" * 64)
        moved = self.folder / "moved-bundle"
        bundle.rename(moved)
        self.assertEqual(first, RecoveryView.stage(bundle, target, operation, expected_digest=digest))

    def test_expired_snapshot_and_clock_rollback_cannot_renew_read_rights(self):
        member = self.member(start=False)
        view = self.restored(policy=lambda *args: True)
        captured = view.status()["captured_at_ns"]
        view.clock = lambda: captured + 30 * 86400 * 10 ** 9
        self.assertTrue(view.status()["read_window_expired"])
        self.assertEqual(view.member(member)["status"], "rejected")
        view.clock = lambda: captured - 1
        self.assertEqual(view.member(member)["status"], "rejected")

    def test_busy_capture_keeps_original_unknown_and_does_not_publish(self):
        operation, target = uuid4().hex, self.folder / "busy"
        database = sqlite3.connect(self.root / "brains" / "brains.sqlite", isolation_level=None)
        try:
            database.execute("BEGIN IMMEDIATE")
            result = self.core.export_recovery(target, operation, members=[], authorize=lambda *args: False)
        finally:
            database.rollback()
            database.close()
        self.assertEqual(result["result"]["state"], "unknown")
        self.assertFalse(target.exists())
        self.assertEqual(self.core.export_recovery(target, operation, members=[],
                          authorize=lambda *args: False), result)
        self.assertEqual(self.core.lookup_recovery(operation), result)
        self.export()

    def test_explicit_member_export_rights_and_current_read_policy_are_separate(self):
        member = self.member(start=False)
        opened = self.core.open_private(member, uuid4().hex)["result"]
        conversations = store(self.core)
        saved = conversations.send(conversations.human_id, opened["conversation_id"],
                                   "TRANSIENT CHAT MUST NOT SURVIVE", uuid4().hex)
        source = conversations.source(member, saved["result"]["message_id"])["result"]["source_ref"]
        session = self.core.memory_maintenance(member)
        operation = uuid4().hex
        retained = session.execute("memories", {"version": 1, "action": "commit", "operation_id": operation,
            "arguments": {"expected_head": 0, "record": {"record_id": uuid4().hex,
                "kind": "experience", "body": "SELECTED LASTING MEMORY", "topics": ["PRIVATE TOPIC"], "source": source},
                "adopt": True, "initial": "required"}})
        self.assertEqual(retained["status"], "known", retained)
        denied = self.core.export_recovery(self.folder / "denied", uuid4().hex,
                                           members=[member], authorize=lambda *args: False)
        self.assertEqual(denied["status"], "rejected")
        self.assertFalse((self.folder / "denied").exists())
        bundle, _, digest = self.export(members=[member], authorize=lambda selected: selected == member)
        text = (bundle / "critical.json").read_text()
        self.assertNotIn("PRIVATE TOPIC", text)
        self.assertNotIn("SELECTED LASTING MEMORY", text)
        self.assertNotIn(b"SELECTED LASTING MEMORY", self.core.memories.path.read_bytes())
        self.assertNotIn("TRANSIENT CHAT MUST NOT SURVIVE", text)
        target = self.folder / "memory-restore"
        RecoveryView.stage(bundle, target, uuid4().hex, expected_digest=digest)
        view = RecoveryView(target)
        reference = retained["result"]["record"]
        self.assertEqual(view.memory(member, reference)["status"], "rejected")
        view.authorize = lambda *args: True
        self.assertEqual(view.memory(member, reference)["status"], "rejected")
        view = RecoveryView(target, authorize=lambda *args: True, memory_keys=self.core.memory_keys)
        self.assertEqual(view.memory(member, reference)["result"]["body"], "SELECTED LASTING MEMORY")
        self.assertEqual(view.lookup(member, operation)["status"], "known")
        view.authorize = lambda *args: False
        self.assertEqual(view.memory(member, reference)["status"], "rejected")

        scratch = self.folder / "drill"
        scratch.mkdir(mode=0o700)
        controls = RecoveryControls(self.folder / "controls", self.folder / "witness")
        profile = view.status()["profile_id"]
        controls.establish(profile, uuid4().hex)
        identity = controls.grant(profile, member, "identity", uuid4().hex)
        options = dict(scratch=scratch, controls=controls, member_id=member, memory=reference,
                       memory_keys=self.core.memory_keys)
        with self.assertRaises(PermissionError):
            RecoveryView.drill([(bundle, digest)], acknowledged=identity["result"]["sequence"], **options)
        allowed = controls.grant(profile, member, "memory", uuid4().hex, reference=reference)
        report = RecoveryView.drill([(bundle, digest)], acknowledged=allowed["result"]["sequence"], **options)
        self.assertEqual(report["memory_read"], "verified")
        self.assertNotIn("SELECTED LASTING MEMORY", json.dumps(report))
        self.assertNotIn(reference["record_id"], json.dumps(report))
        member_session = self.core.workspace(member, discover=False)
        view.authorize = lambda *args: True
        def change(head, **fields):
            result = member_session.execute("memories", {"version": 1, "action": "commit", "operation_id": uuid4().hex,
                "arguments": {"expected_head": head, **fields}})
            self.assertEqual(result["status"], "known", result)
        change(1, selection=[], seal=[reference])
        self.assertEqual(view.memory(member, reference)["status"], "rejected")
        change(2, unseal=[reference])
        change(3, selection=[{"mode": "exact", "requirement": "required", **reference}])
        self.assertEqual(view.memory(member, reference)["status"], "known")
        review = {"version": 1, "action": "review_forgetting", "arguments": {"reference": reference}}
        impact = member_session.execute("memories", review)
        self.assertEqual(impact["status"], "known", impact)
        self.assertTrue(impact["result"]["selection"])
        confirm = {"version": 1, "action": "forget", "operation_id": uuid4().hex,
            "arguments": {"reference": reference, "confirmation": impact["result"]["confirmation"],
                          "accept_irreversible_loss": True, "remove_selection": True}}
        self.assertEqual(session.execute("memories", confirm)["status"], "rejected")
        self.assertEqual(impact["result"]["dependencies"]["local_exports"], 1)
        self.export(members=[member], authorize=lambda selected: selected == member)
        self.assertEqual(member_session.execute("memories", confirm)["reason"], "forgetting_review_changed")
        updated = member_session.execute("memories", review)["result"]
        self.assertEqual(updated["dependencies"]["local_exports"], 2)
        confirm["arguments"]["confirmation"] = updated["confirmation"]
        confirm["operation_id"] = uuid4().hex
        forgotten = member_session.execute("memories", confirm)
        self.assertEqual(forgotten["status"], "known", forgotten)
        self.assertEqual(member_session.execute("memories", confirm), forgotten)
        view.authorize = lambda *args: True
        self.assertEqual(view.memory(member, reference)["status"], "rejected")
        self.assertEqual(self.reopen().workspace(member, discover=False).execute("memories", {
            "version": 1, "action": "read", "arguments": reference})["status"], "rejected")

    def test_capture_through_existing_service_owner_does_not_start_activity(self):
        self.member(start=False)
        with CoreService(self.core) as service:
            before = service.request("snapshot")
            self.export()
            after = service.request("snapshot")
            self.assertEqual(before["result"]["operations"], after["result"]["operations"])
        self.assertEqual(self.model_requests, [])

    def test_account_binding_original_receipt_is_scoped_to_its_member(self):
        member, other = self.member(start=False), self.member("Moss", start=False)
        from tests.core._resource_fixture import default_account_id
        operation = uuid4().hex
        result = self.core.bind_account(
            member, default_account_id(self.core), self.core.member_account(member)["version"], operation
        )
        self.assertEqual(result["status"], "known", result)
        view = self.restored(policy=lambda *args: True)
        self.assertEqual(view.lookup(member, operation)["status"], "known")
        self.assertEqual(view.lookup(other, operation)["status"], "unknown")

    def test_linked_sqlite_sidecar_is_rejected_before_opening_source(self):
        outside = self.folder / "other-data"
        outside.write_bytes(b"")
        journal = self.root / "brains" / "brains.sqlite-journal"
        os.link(outside, journal)
        try:
            result = self.core.export_recovery(self.folder / "linked", uuid4().hex,
                                               members=[], authorize=lambda *args: False)
            self.assertEqual(result["result"]["state"], "unknown")
            self.assertFalse((self.folder / "linked").exists())
            self.assertTrue(outside.exists())
        finally:
            journal.unlink(missing_ok=True)

    def test_hot_journal_capture_cannot_repair_or_change_source(self):
        from reef._foundation import recovery_read
        path = self.folder / "hot.sqlite"
        with closing(sqlite3.connect(path)) as database:
            database.execute("CREATE TABLE data(value BLOB)")
            database.executemany("INSERT INTO data VALUES (?)", [(b"a" * 4096,)] * 30)
            database.commit()
        path.chmod(0o600)
        crashed = subprocess.run([sys.executable, "-I", "-B", "-c", """
import os, sqlite3, sys
database = sqlite3.connect(sys.argv[1], isolation_level=None)
database.execute('PRAGMA cache_size=1')
database.execute('BEGIN IMMEDIATE')
database.execute('UPDATE data SET value=?', (b'b' * 4096,))
os._exit(75)
""", str(path)], capture_output=True, timeout=10)
        self.assertEqual(crashed.returncode, 75)
        journal = path.with_name(path.name + "-journal")
        self.assertTrue(journal.is_file())
        journal.chmod(0o600)
        before = (hashlib.sha256(path.read_bytes()).hexdigest(), journal.read_bytes())
        with self.assertRaises(sqlite3.Error):
            with recovery_read(path):
                self.fail("Hot recovery source cannot be captured")
        self.assertEqual((hashlib.sha256(path.read_bytes()).hexdigest(), journal.read_bytes()), before)

    def test_cli_staging_and_status_do_not_construct_core(self):
        bundle, _, digest = self.export()
        destination = self.folder / "cli-restore"
        def command(*arguments):
            completed = subprocess.run([sys.executable, "-B", "-m", "reef.core", "--root",
                str(destination), *arguments], capture_output=True, text=True, timeout=10)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            return json.loads(completed.stdout)
        staged = command("recovery-stage", "--bundle", str(bundle), "--digest", digest,
                         "--operation-id", uuid4().hex)
        self.assertFalse(staged["result"]["dispatch_enabled"])
        result = command("recovery-view")
        self.assertEqual(result["result"]["state"], "restricted")

    def test_service_metadata_export_and_status_preserve_separate_coverage(self):
        operation = uuid4().hex
        with CoreService(self.core) as service:
            result = service.request("recovery_export_metadata", destination=str(self.folder / "service-export"),
                                      operation_id=operation)
            self.assertEqual(result["result"]["state"], "complete", result)
            self.assertEqual(result, service.request("recovery_lookup", operation_id=operation))
            status = service.request("recovery_status")["result"]
            self.assertEqual(status["state"], "local_staging_only")
            self.assertEqual(status["local_export"], "local_staging_only")
            self.assertEqual(status["external_coverage"], "not_attached")
            self.assertEqual(status["recovery_readiness"], "not_established")
            self.assertEqual(status["checkpoint_age_target"], "not_claimed")
            self.assertEqual(status["restore_target"], "not_claimed")
            self.assertIn("encrypted_external_repository", status["uncovered"])
            self.assertFalse(status["backup_operational"])
            self.assertIsNone(status["external_checkpoint_age_ns"])
            self.assertEqual(service.request("snapshot")["result"]["recovery"], status)

    def test_chat_staging_respects_host_reserve_on_the_same_device(self):
        from reef.core._impl import recovery

        member = self.member(start=False)
        self.core.open_private(member, uuid4().hex)
        self.export()
        original = self.core.recovery_status()["last_local_capture_ns"]
        operation = uuid4().hex
        with patch.object(recovery.shutil, "disk_usage") as space:
            space.return_value.free = 200 << 20
            reply = self.core.export_recovery(self.folder / "tight", operation, members=[],
                                              authorize=lambda *args: False)
        self.assertEqual(reply["reason"], "recovery_staging_capacity")
        self.assertFalse((self.folder / "tight").exists())
        status = self.core.recovery_status()
        self.assertEqual(status["last_local_capture_ns"], original)
        self.assertEqual(status["export_blocked"], "recovery_staging_capacity")

    def test_export_preflight_warning_is_distinct_from_an_unconfirmed_operation(self):
        from reef.core._impl import recovery
        from tools.reef_desktop import recovery_view

        self.export()
        for cap, expected in ((1, "recovery_receipt_capacity"), (4096, "recovery_staging_capacity")):
            operation = uuid4().hex
            with patch.object(recovery, "MAX_RECEIPTS", cap), patch.object(recovery.shutil, "disk_usage") as disk:
                disk.return_value.free = (1 << 30) if cap == 1 else 0
                result = self.core.export_recovery(self.folder / operation, operation, members=[],
                                                   authorize=lambda *args: False)
            self.assertEqual(result["reason"], expected)
            status = self.core.recovery_status()
            self.assertEqual(status["unconfirmed_exports"], 0)
            self.assertEqual(status["export_blocked"], expected)
            self.assertIn("capacity", recovery_view(status)["summary"])
            self.assertEqual(self.core.lookup_recovery(operation)["status"], "unknown")
        self.export()
        self.assertIsNone(self.core.recovery_status()["export_blocked"])

    def test_incomplete_chat_publication_warns_without_advancing_last_verified_capture(self):
        from reef.core._impl import recovery
        from tools.reef_desktop import recovery_view

        member = self.member(start=False)
        self.core.open_private(member, uuid4().hex)
        previous, _, trusted = self.export()
        captured = self.core.recovery_status()["last_local_capture_ns"]
        current, operation = self.folder / "partial-parts", uuid4().hex
        write = recovery._write

        def truncate(path, data):
            write(path, data[:-1] if path.name.startswith("chat-") else data)

        with patch.object(recovery, "_write", side_effect=truncate):
            result = self.core.export_recovery(current, operation, members=[], authorize=lambda *args: False)
        self.assertEqual(result["result"]["state"], "unknown")
        self.assertFalse((current / "manifest.json").exists())
        self.assertEqual(self.core.lookup_recovery(operation), result)
        status = self.reopen().recovery_status()
        self.assertEqual(status["last_local_capture_ns"], captured)
        self.assertEqual(status["unconfirmed_exports"], 1)
        self.assertIn("unconfirmed", recovery_view(status)["summary"])
        RecoveryView.stage(previous, self.folder / "previous", uuid4().hex, expected_digest=trusted)

    def test_failed_publication_remains_unknown_without_automatic_cleanup_or_replay(self):
        operation, target = uuid4().hex, self.folder / "interrupted"
        from reef.core._impl import recovery
        write = recovery._write
        def fail_manifest(path, value):
            if path.name == "manifest.json":
                raise OSError("Interrupted publication")
            return write(path, value)
        with patch.object(recovery, "_write", side_effect=fail_manifest):
            result = self.core.export_recovery(target, operation, members=[], authorize=lambda *args: False)
        self.assertEqual(result["result"]["state"], "unknown")
        self.assertTrue((target / "critical.json").exists())
        self.assertFalse((target / "manifest.json").exists())
        self.assertEqual(self.core.recovery_status()["state"], "not_configured")
        self.assertEqual(self.core.export_recovery(target, operation, members=[],
                          authorize=lambda *args: False), result)

    def test_archive_reads_follow_external_controls_and_cannot_self_authorize(self):
        member = self.member(start=False)
        view = self.restored(policy=lambda *args: True)
        profile = view.status()["profile_id"]
        with self.assertRaises(ValueError):
            RecoveryView(view.root, controls=RecoveryControls(view.root / "ledger", view.root / "witness"),
                         acknowledged=1)
        controls = RecoveryControls(self.folder / "ledger", self.folder / "witness")
        established = controls.establish(profile, uuid4().hex)
        self.assertEqual(established["status"], "known", established)
        with self.assertRaises(ValueError):
            RecoveryView(view.root, controls=controls)
        withheld = RecoveryView(view.root, authorize=lambda *args: True, controls=controls,
                                acknowledged=established["result"]["sequence"])
        self.assertEqual(withheld.member(member)["status"], "rejected")
        granted = controls.grant(profile, member, "identity", uuid4().hex)
        opened = RecoveryView(view.root, authorize=lambda *args: True, controls=controls,
                              acknowledged=granted["result"]["sequence"])
        self.assertEqual(opened.member(member)["status"], "known")
        self.assertEqual(RecoveryView(view.root, authorize=lambda *args: False, controls=controls,
                                      acknowledged=granted["result"]["sequence"]).member(member)["status"],
                         "rejected")
        revoked = controls.revoke(profile, uuid4().hex)
        self.assertEqual(RecoveryView(view.root, authorize=lambda *args: True, controls=controls,
                                      acknowledged=granted["result"]["sequence"]).member(member)["status"],
                         "rejected")
        current = RecoveryView(view.root, authorize=lambda *args: True, controls=controls,
                               acknowledged=revoked["result"]["sequence"])
        self.assertEqual(current.member(member)["status"], "rejected")
        status = current.status()
        self.assertFalse(status["dispatch_enabled"])
        self.assertFalse(status["old_owner_fenced"])
        self.assertTrue(status["controls_bound"])
        self.assertTrue(status["controls_consistent"])
        self.assertIn("current_independent_controls", status["uncovered"])
        self.assertIn("old_execution_owner_fence", status["uncovered"])
        self.assertFalse(hasattr(current, "resume"))


if __name__ == "__main__":
    unittest.main()
