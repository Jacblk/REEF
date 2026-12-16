"""Recovery must preserve ambiguous state and disclose confirmed loss exactly once."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from reef.core import Core
from reef.memories import MemoryStore
from tests.core import test_total_state_loss as fixtures


class StateLossRecoveryTests(unittest.TestCase):
    setUp = fixtures.TotalPrivateStateLossTests.setUp
    open_core = fixtures.TotalPrivateStateLossTests.open_core
    birth = fixtures.TotalPrivateStateLossTests.birth
    op = fixtures.TotalPrivateStateLossTests.op
    private_path = fixtures.TotalPrivateStateLossTests.private_path

    def test_locked_private_runtime_preserves_birth_and_has_no_disclosure(self):
        core = self.open_core()
        member = self.birth(core, initial_note="Keep my private note.")
        path = self.private_path(member)
        original = path.read_bytes()
        connect = sqlite3.connect
        with closing(connect(path)) as writer:
            writer.execute("BEGIN EXCLUSIVE")
            with patch("sqlite3.connect", lambda *a, **kw: connect(*a, **{**kw, "timeout": 0})):
                result = core.continue_after_private_state_loss(member, operation_id=self.op())
            writer.rollback()
        self.assertFalse((path.parent / "preserved_corrupt").exists(), result)
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(core.state_loss_disclosures(member)["result"]["disclosures"], [])

    def test_busy_and_future_versions_never_authorize_continuation(self):
        core = self.open_core()
        member = self.birth(core)
        for name, path in (("member_private_memory", core.memories.path),
                           ("member_private_runtime", self.private_path(member))):
            with self.subTest(store=name), closing(sqlite3.connect(path)) as writer:
                version = writer.execute("PRAGMA user_version").fetchone()[0]
                for state in ("busy", "incompatible"):
                    writer.execute("BEGIN EXCLUSIVE" if state == "busy" else "PRAGMA user_version=99")
                    original = path.read_bytes()
                    status = core.inspect_private_state(member)["result"]
                    self.assertEqual(status["stores"][name]["state"], state)
                    self.assertFalse(status["loss_detected"])
                    self.assertFalse(status["continuation_permitted"])
                    op = self.op()
                    self.assertNotEqual(core.continue_after_private_state_loss(member, op)["status"], "known")
                    self.assertFalse((path.parent / "preserved_corrupt").exists())
                    self.assertEqual(original, path.read_bytes())
                    writer.rollback()
                    writer.execute(f"PRAGMA user_version={version}")
                    self.assertEqual(core.continue_after_private_state_loss(member, op)["result"]["state"], "healthy")
        self.assertEqual(self.open_core().state_loss_disclosures(member)["result"]["disclosures"], [])

    def test_first_ordinary_memory_io_failure_is_retryable_without_a_loss(self):
        core = self.open_core()
        member = self.birth(core)
        profile = self.root / "core.json"
        legacy = json.loads(profile.read_text())
        del legacy["ordinary_memory"]
        profile.write_text(json.dumps(legacy), encoding="ascii")
        core.memory_root.rename(self.folder / "unused")
        connect = sqlite3.connect

        def fail_memory(path, *args, **kwargs):
            if "memories.sqlite" in str(path):
                raise OSError("Injected memory device failure")
            return connect(path, *args, **kwargs)

        with patch("sqlite3.connect", fail_memory):
            for _ in range(2):
                degraded = self.open_core()
                self.assertIsNone(degraded.memories)
                self.assertTrue(degraded.profile["ordinary_memory_pending"])
                self.assertFalse(degraded.inspect_private_state(member)["result"]["loss_detected"])
                self.assertNotEqual(degraded.continue_after_private_state_loss(member)["status"], "known")
        for _ in range(2):
            restored = self.open_core()
            self.assertNotIn("ordinary_memory_pending", restored.profile)
            self.assertIsNotNone(restored.memories)
            self.assertEqual(restored.open_private(member, self.op())["status"], "known")
            self.assertEqual(restored.state_loss_disclosures(member)["result"]["disclosures"], [])

    def test_crash_before_disclosure_replays_the_original_affected_set_once(self):
        core = self.open_core()
        member = self.birth(core)
        peer = self.birth(core, display_name="Peer")
        op = self.op()
        self.private_path(member).unlink()
        core.memories.path.write_bytes(b"broken shared memory database")
        with patch.object(core._decisions, "record_state_loss", side_effect=InterruptedError("before commit")):
            with self.assertRaises(InterruptedError):
                core.continue_after_private_state_loss(member, op)
        self.assertTrue(self.private_path(member).exists())
        self.assertTrue(core.memories.path.exists())
        late = self.birth(core, display_name="Later")
        self.now += 1_000_000_000
        for _ in range(3):
            core = self.open_core()
            disclosures = core.state_loss_disclosures(member)["result"]["disclosures"]
            self.assertEqual(len(disclosures), 1)
            self.assertEqual(disclosures[0]["event_id"], op)
            self.assertEqual(len(disclosures[0]["what_lost"]), 2)
            self.assertEqual(disclosures[0]["detected_at_ns"], self.now - 1_000_000_000)
            others = core.state_loss_disclosures(peer)["result"]["disclosures"]
            self.assertEqual(len(others), 1)
            self.assertEqual([loss["store"] for loss in others[0]["what_lost"]], ["member_private_memory"])
            self.assertEqual(core.state_loss_disclosures(late)["result"]["disclosures"], [])
            receipt = core.continue_after_private_state_loss(member, op)
            self.assertTrue(receipt["result"]["newly_detected"])
            self.assertEqual(receipt["result"]["disclosure"], disclosures[0])
            self.assertEqual(core.continue_after_private_state_loss(peer, op)["reason"], "operation_conflict")

    def test_mislabeled_version_four_does_not_open_or_replace_a_version_three_schema(self):
        core = self.open_core()
        member = self.birth(core)
        path = core.memories.path
        with closing(sqlite3.connect(path)) as db:
            db.execute("PRAGMA user_version=4")
        original = path.read_bytes()
        reopened = self.open_core()
        status = reopened.inspect_private_state(member)["result"]
        self.assertEqual(status["stores"]["member_private_memory"]["state"], "incompatible")
        self.assertIsNone(reopened.memories)
        self.assertEqual(original, path.read_bytes())
        self.assertFalse(status["loss_detected"])

    def test_empty_database_with_a_reserved_writer_is_not_abandoned(self):
        core = self.open_core()
        member = self.birth(core)
        path = self.private_path(member)
        path.write_bytes(b"")
        inode = path.stat().st_ino
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            result = core.continue_after_private_state_loss(member, self.op())
            self.assertNotEqual(result["status"], "known")
            self.assertEqual(path.stat().st_ino, inode)
            self.assertEqual(path.read_bytes(), b"")
        self.assertEqual(core.state_loss_disclosures(member)["result"]["disclosures"], [])
        self.assertFalse((path.parent / "preserved_corrupt").exists())

    def test_initial_provision_io_failure_leaves_a_bound_retryable_profile(self):
        self.root = self.folder / "new"
        with patch.object(MemoryStore, "provision", side_effect=OSError("I/O failure")):
            with self.assertRaises(OSError):
                Core.provision(self.root, image=self.image, disk_mb=32, max_members=2, principal=self.principal)
        restored = self.open_core()
        member = self.birth(restored)
        self.assertIsNotNone(restored.memories)
        self.assertNotIn("ordinary_memory_pending", restored.profile)
        self.assertEqual(restored.open_private(member, self.op())["status"], "known")
        self.assertEqual(restored.state_loss_disclosures(member)["result"]["disclosures"], [])

    def test_final_recheck_finds_the_original_and_skips_both_disclosures(self):
        core = self.open_core()
        member = self.birth(core)
        peer = self.birth(core, display_name="Peer")
        paths = [core.memories.path, self.private_path(member)]
        original = [path.stat().st_ino for path in paths]
        for path in paths:
            path.rename(self.folder / path.name)
        reserve = core._decisions.begin_state_loss

        def restore_after_intent(intent):
            result = reserve(intent)
            for path in paths:
                (self.folder / path.name).rename(path)
            return result

        with patch.object(core._decisions, "begin_state_loss", restore_after_intent):
            op = self.op()
            receipt = core.continue_after_private_state_loss(member, op)
        self.assertEqual(receipt["result"]["state"], "healthy")
        self.assertFalse(receipt["result"]["newly_detected"])
        self.assertEqual([path.stat().st_ino for path in paths], original)
        reopened = self.open_core()
        self.assertEqual(reopened.continue_after_private_state_loss(member, op), receipt)
        for target in (member, peer):
            self.assertEqual(reopened.state_loss_disclosures(target)["result"]["disclosures"], [])

    def test_unknown_io_permissions_and_sidecars_are_never_loss(self):
        core = self.open_core()
        member = self.birth(core)
        for name, path in (("member_private_runtime", self.private_path(member)),
                           ("member_private_memory", core.memories.path)):
            with self.subTest(store=name):
                before = path.read_bytes()
                connect = sqlite3.connect

                def unavailable(source, *args, **kwargs):
                    if path.name in str(source):
                        raise sqlite3.OperationalError("simulated disk error")
                    return connect(source, *args, **kwargs)

                with patch("sqlite3.connect", unavailable):
                    inspected = core.inspect_private_state(member)["result"]
                    self.assertEqual(inspected["stores"][name]["state"], "unavailable")
                    self.assertFalse(inspected["loss_detected"])
                    self.assertEqual(core.continue_after_private_state_loss(member)["status"], "rejected")
                if os.name == "posix":
                    path.chmod(0o644)
                    inspected = core.inspect_private_state(member)["result"]
                    self.assertEqual(inspected["stores"][name]["state"], "permission_denied")
                    self.assertEqual(core.continue_after_private_state_loss(member)["status"], "rejected")
                    path.chmod(0o600)
                self.assertEqual(path.read_bytes(), before)
                for suffix in ("-journal", "-wal", "-shm"):
                    sidecar = path.with_name(path.name + suffix)
                    sidecar.touch(mode=0o600)
                    sidecar.write_bytes(b"irreplaceable sidecar")
                    identity = sidecar.stat().st_ino
                    for payload in (b"", b"malformed with a sidecar"):
                        path.write_bytes(payload)
                        self.assertFalse(core.inspect_private_state(member)["result"]["loss_detected"])
                        self.assertEqual(core.continue_after_private_state_loss(member)["status"], "rejected")
                        self.assertEqual(path.read_bytes(), payload)
                        self.assertEqual(sidecar.read_bytes(), b"irreplaceable sidecar")
                        self.assertEqual(sidecar.stat().st_ino, identity)
                    sidecar.unlink()
                path.write_bytes(before)
                self.assertFalse((path.parent / "preserved_corrupt").exists())
        self.assertEqual(core.state_loss_disclosures(member)["result"]["disclosures"], [])

    def test_other_member_binding_and_foreign_scope_are_not_corruption(self):
        core = self.open_core()
        member = self.birth(core)
        peer = self.birth(core, display_name="Peer")
        private = self.private_path(member)
        other = self.private_path(peer).read_bytes()
        private.write_bytes(other)
        path = core.memories.path
        with closing(sqlite3.connect(path)) as db:
            config = json.loads(db.execute("SELECT value FROM configuration").fetchone()[0])
            db.execute("UPDATE configuration SET value=?", (json.dumps({**config, "scope": "foreign"}),))
            db.commit()
        original = path.read_bytes()
        reopened = self.open_core()
        self.assertIsNone(reopened.memories)
        inspected = reopened.inspect_private_state(member)["result"]
        self.assertFalse(inspected["loss_detected"])
        self.assertFalse(inspected["continuation_permitted"])
        self.assertEqual(reopened.continue_after_private_state_loss(member)["status"], "rejected")
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(private.read_bytes(), other)
        self.assertEqual(reopened.state_loss_disclosures(member)["result"]["disclosures"], [])

    def test_process_exit_inside_final_transaction_leaves_no_partial_receipt(self):
        core = self.open_core()
        member = self.birth(core)
        peer = self.birth(core, display_name="Peer")
        op = self.op()
        path = core.memories.path
        path.write_bytes(b"genuinely malformed database")
        child = """
import os, sys
from reef.core import Core
root, principal, boot, member, op = sys.argv[1:]
core = Core(root, principal=principal, host_boot=boot, model_access_factory=lambda *a, **kw: object())
def interrupt(*args, **kwargs):
    os._exit(73)
core._decisions._bump_revision = interrupt
core.continue_after_private_state_loss(member, op)
"""
        result = subprocess.run([sys.executable, "-B", "-c", child, str(self.root), self.principal,
                                 self.host_boot, member, op], timeout=15)
        self.assertEqual(result.returncode, 73)
        self.assertEqual(core.state_loss_disclosures(member)["result"]["disclosures"], [])
        self.assertTrue(core.inspect_private_state(peer)["result"]["recovery_pending"])
        inode = path.stat().st_ino
        for _ in range(2):
            reopened = self.open_core()
            self.assertEqual(path.stat().st_ino, inode)
            for target in (member, peer):
                self.assertEqual(len(reopened.state_loss_disclosures(target)["result"]["disclosures"]), 1)
            with closing(sqlite3.connect(self.root / "decisions" / "lifecycle.sqlite3")) as db:
                events = db.execute("SELECT member_id FROM lifecycle_events "
                                    "WHERE kind='private_state_loss_continued'").fetchall()
                self.assertCountEqual(events, [(member,), (peer,)])
            self.assertEqual(reopened.continue_after_private_state_loss(member, op)
                             ["result"]["disclosure"]["event_id"], op)

    def test_interrupted_preservation_keeps_the_original_bytes_and_event(self):
        core = self.open_core()
        member = self.birth(core)
        op = self.op()
        path = self.private_path(member)
        original = b"broken private database"
        path.write_bytes(original)
        saved = path.parent / "preserved_corrupt" / op / path.name
        fsync = os.fsync

        def interrupt(fd):
            if saved.exists() and not path.exists():
                raise InterruptedError("interrupted after preservation")
            fsync(fd)

        with patch("os.fsync", interrupt), self.assertRaises(InterruptedError):
            core.continue_after_private_state_loss(member, op)
        self.assertEqual(saved.read_bytes(), original)
        self.assertFalse(path.exists())
        self.assertEqual(core.state_loss_disclosures(member)["result"]["disclosures"], [])
        for _ in range(2):
            core = self.open_core()
            receipt = core.continue_after_private_state_loss(member, op)["result"]
            self.assertEqual(len(receipt["disclosures"]), 1)
            self.assertEqual(receipt["disclosure"]["what_lost"][0]["condition"], "corrupt")
            self.assertEqual(receipt["disclosure"]["event_id"], op)
            self.assertEqual(saved.read_bytes(), original)
            self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
            self.assertEqual(saved.parent.stat().st_mode & 0o777, 0o700)

    def test_replay_never_quarantines_an_unrelated_file_or_follows_a_new_binding(self):
        core = self.open_core()
        member = self.birth(core)
        op = self.op()
        path = core.memories.path
        path.write_bytes(b"first corrupt database")
        with patch.object(MemoryStore, "reinitialize_after_loss", side_effect=OSError("stage unavailable")):
            with self.assertRaises(OSError):
                core.continue_after_private_state_loss(member, op)
        saved = self.folder / "first.sqlite"
        path.rename(saved)
        path.touch(mode=0o600)
        path.write_bytes(b"different corrupt database")
        foreign = path.read_bytes()
        with self.assertLogs("reef.core._impl.runtime", level="WARNING"):
            deferred = self.open_core()
        self.assertEqual(path.read_bytes(), foreign)
        self.assertTrue(deferred.inspect_private_state(member)["result"]["recovery_pending"])
        self.assertEqual(deferred.state_loss_disclosures(member)["result"]["disclosures"], [])
        path.rename(self.folder / "foreign.sqlite")
        saved.rename(path)
        repaired = self.open_core()
        event, = repaired.state_loss_disclosures(member)["result"]["disclosures"]
        self.assertEqual(event["event_id"], op)
        self.assertEqual((path.parent / "preserved_corrupt" / op / path.name).read_bytes(),
                         b"first corrupt database")

    def test_live_memory_records_survive_lock_and_reopen(self):
        core = self.open_core()
        member = self.birth(core)
        session = core.workspace(member, discover=False)
        committed = session.execute("memories", {"version": 1, "action": "commit", "operation_id": self.op(),
            "arguments": {"expected_head": 0, "record": {
                "record_id": self.op(), "kind": "experience", "body": "Persist this memory."},
                "adopt": True, "initial": "required"}})
        self.assertEqual(committed["status"], "known", committed)
        path = core.memories.path
        inode, original = path.stat().st_ino, path.read_bytes()
        with closing(sqlite3.connect(path)) as writer:
            self.assertEqual(writer.execute("PRAGMA user_version").fetchone()[0], 4)
            writer.execute("BEGIN EXCLUSIVE")
            degraded = self.open_core()
            self.assertIsNone(degraded.memories)
            self.assertEqual(degraded.resource_snapshot(member)["lasting_memory"]["state"], "unavailable")
            core.workspace(member, discover=False)
            writer.rollback()
        for instance in (core, degraded, self.open_core()):
            session = instance.workspace(member, discover=False)
            records = session.execute("memories", {"version": 1, "action": "catalog", "arguments": {}})
            self.assertEqual(records["result"]["records"], [committed["result"]["record"]])
            self.assertEqual(instance.state_loss_disclosures(member)["result"]["disclosures"], [])
        self.assertEqual((path.stat().st_ino, path.read_bytes()), (inode, original))

    def test_release_then_runtime_only_repair_restores_the_memory_context(self):
        core = self.open_core()
        member = self.birth(core)
        with closing(sqlite3.connect(core.memories.path)) as writer:
            writer.execute("BEGIN EXCLUSIVE")
            reopened = self.open_core()
            self.assertIsNone(reopened.memories)
        self.private_path(member).unlink()
        session = reopened.workspace(member, discover=False)
        catalog = session.execute("memories", {"version": 1, "action": "catalog", "arguments": {}})
        self.assertEqual(catalog["status"], "known", catalog)
        event, = reopened.state_loss_disclosures(member)["result"]["disclosures"]
        self.assertEqual(event["continued_from"]["reinitialized_stores"], ["member_private_runtime"])

    def test_live_diagnostics_do_not_clear_logs_beside_empty_files(self):
        from reef.members import LocalRuntime

        core = self.open_core()
        member = self.birth(core)
        for path in (self.private_path(member), core.memories.path):
            path.write_bytes(b"")
            journal = path.with_name(path.name + "-journal")
            journal.touch(mode=0o600)
            journal.write_bytes(b"private data in recovery journal")
            if path.name == "private.sqlite":
                runtime = LocalRuntime(self.root / "members" / "private")
                self.assertEqual(runtime.observe(member, self.op())["state"], "unknown")
            else:
                self.assertEqual(core.resource_snapshot(member)["lasting_memory"]["state"], "unavailable")
            self.assertEqual(journal.read_bytes(), b"private data in recovery journal")
            self.assertEqual(path.read_bytes(), b"")

    def test_missing_stat_cannot_overwrite_a_live_store_at_publication(self):
        core = self.open_core()
        member = self.birth(core)
        path = core.memories.path
        original = path.read_bytes()
        inode = path.stat().st_ino
        lstat = Path.lstat

        def false_absence(candidate):
            if candidate == path:
                raise FileNotFoundError(path)
            return lstat(candidate)

        op = self.op()
        with patch.object(Path, "lstat", false_absence), self.assertRaises(FileExistsError):
            core.continue_after_private_state_loss(member, op)
        self.assertEqual((path.stat().st_ino, path.read_bytes()), (inode, original))
        reopened = self.open_core()
        receipt = reopened.continue_after_private_state_loss(member, op)
        self.assertEqual(receipt["result"]["state"], "healthy")
        self.assertEqual(receipt["result"]["disclosures"], [])

    def test_original_pending_empty_file_is_preserved_but_unrelated_files_block_setup(self):
        core = self.open_core()
        member = self.birth(core)
        bootstrap = self.root / "core.json"
        value = json.loads(bootstrap.read_text())
        value["ordinary_memory_pending"] = True
        bootstrap.write_text(json.dumps(value), encoding="ascii")
        path = core.memories.path
        path.write_bytes(b"")
        inode = path.stat().st_ino
        unexpected = path.parent / "unrelated"
        unexpected.touch(mode=0o600)
        deferred = self.open_core()
        self.assertIsNone(deferred.memories)
        self.assertEqual(path.stat().st_ino, inode)
        self.assertFalse(deferred.inspect_private_state(member)["result"]["loss_detected"])
        unexpected.unlink()
        ready = self.open_core()
        self.assertIsNotNone(ready.memories)
        self.assertNotIn("ordinary_memory_pending", ready.profile)
        saved, = self.root.glob(".incomplete-*/memories.sqlite")
        self.assertEqual(saved.stat().st_ino, inode)
        self.assertEqual(ready.state_loss_disclosures(member)["result"]["disclosures"], [])

    def test_deferred_event_rechecks_seal_and_removed_peers_before_commit(self):
        core = self.open_core()
        member = self.birth(core)
        sealed = self.birth(core, display_name="Sealed")
        removed = self.birth(core, display_name="Removed")
        session = core.workspace(sealed, discover=False)
        op = self.op()
        core.memories.path.unlink()
        with patch.object(core._decisions, "record_state_loss", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                core.continue_after_private_state_loss(member, op)
        catalog = {"version": 1, "action": "catalog", "arguments": {}}
        self.assertNotEqual(session.execute("memories", catalog)["status"], "known")
        stage_a = self.op()
        actor = {"kind": "human"}
        core.execute_decision("termination_stage_a", stage_a, actor=actor, member_id=sealed, intent="terminate")
        core.execute_decision("termination_stage_b", self.op(), actor=actor, member_id=sealed,
                              intent="terminate", stage_a_id=stage_a)
        self.assertEqual(core.decision_status(sealed)["result"]["termination"]["stage"], "sealed")
        outcome = core.members.execute(core.context, "remove", {"member_id": removed}, self.op())
        self.assertEqual(outcome.status, "known")
        reopened = self.open_core()
        for target in (sealed, removed):
            self.assertEqual(reopened.state_loss_disclosures(target)["result"]["disclosures"], [])
        self.assertNotEqual(session.execute("memories", catalog)["status"], "known")
        event, = reopened.state_loss_disclosures(member)["result"]["disclosures"]
        self.assertEqual(event["event_id"], op)

    def test_long_loss_history_replays_the_original_receipt_prefix(self):
        core = self.open_core()
        member = self.birth(core)
        path = self.private_path(member)
        for number in range(46):
            path.unlink()
            op = self.op()
            result = core.continue_after_private_state_loss(member, op)
            self.assertEqual(len(result["result"]["disclosures"]), number + 1)
            if number == 44:
                original = op, result
        op, result = original
        self.assertGreater(len(json.dumps(result)), 32768)
        self.assertEqual(self.open_core().continue_after_private_state_loss(member, op), result)

    def test_incomplete_stage_never_displaces_the_original(self):
        core = self.open_core()
        member = self.birth(core)
        op = self.op()
        path = core.memories.path
        path.write_bytes(b"original unreadable bytes")
        inspect = MemoryStore.inspect_store

        def incomplete(root, **options):
            if Path(root).name.startswith(".continuing-"):
                return {"healthy": False}
            return inspect(root, **options)

        with patch.object(MemoryStore, "inspect_store", side_effect=incomplete):
            with self.assertRaises(OSError):
                core.continue_after_private_state_loss(member, op)
        self.assertEqual(path.read_bytes(), b"original unreadable bytes")
        self.assertFalse((path.parent / "preserved_corrupt").exists())
        pending = core.state_loss_disclosures(member)["result"]
        self.assertEqual(pending["disclosures"], [])
        self.assertFalse(pending["is_fresh_birth"])
        event, = self.open_core().state_loss_disclosures(member)["result"]["disclosures"]
        self.assertEqual(event["event_id"], op)
