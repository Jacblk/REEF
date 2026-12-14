"""Selected ordinary memory export uses explicit authority and a held cut."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from uuid import uuid4

from reef.capabilities import Context
from reef.memories import MemoryStore, OrdinaryMemoryProfile, RevisionKeys, SyntheticMemoryProfile


class MemoryRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-memory-recovery-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "memories"
        self.context = Context("a" * 32, "members:recovery", str(uuid4()))
        self.profile = OrdinaryMemoryProfile(131072, 262144, 4 * 1024 * 1024, 0)
        MemoryStore.provision(self.root, profile=self.profile, scope=self.context.scope)
        self.authorized = True
        self.checked = []

        def authorize(context, capability, action, arguments, operation_id):
            if action == "recovery_export":
                self.checked.append((context, capability, action, arguments, operation_id))
                return self.authorized if context.principal == self.context.principal else False
            return True

        self.store = MemoryStore(self.root, authorize=authorize, source_authority=lambda *args: True)

    def commit(self, *, body, kind="experience", selected=False, reference_id=None, context=None):
        context = context or self.context
        head = self.store.execute(context, "catalog", {}).result["head"]
        source = {"source_id": "conversation:" + "b" * 32 + ":" + uuid4().hex,
                  "revision": "1", "content_sha256": hashlib.sha256(body.encode()).hexdigest()}
        operation = uuid4().hex
        result = self.store.execute(context, "commit", {"expected_head": head,
            "record": {"record_id": reference_id or uuid4().hex, "kind": kind, "body": body,
                       "source": source}, "adopt": selected,
            "initial": "required" if selected else "none"}, operation)
        self.assertEqual("known", result.status, result)
        return result.result["record"], operation, source

    def test_legacy_byte_commitments_survive_upgrade_and_protected_copy(self):
        # Populate a v3 store with a real legacy grant, revision and receipt.
        ref, operation, _ = self.commit(body="Legacy body.", selected=True)
        with closing(sqlite3.connect(self.store.path)) as db:
            config = self.store.config
            config["profile"].update(max_member_records=1, max_records=1, max_member_operations=1, max_operations=1)
            db.execute("UPDATE configuration SET value=?", (json.dumps(config),))
            db.executescript("""
                DROP TABLE memory_usage;
                DROP TABLE memory_terms;
                DROP TABLE growth;
                ALTER TABLE records DROP COLUMN key_bytes;
                PRAGMA user_version=3;
            """)
            db.commit()
        keys = RevisionKeys(self.root.parent / "keys")
        store = MemoryStore(self.root, authorize=lambda *args: True, keys=keys)
        self.assertEqual(store.profile, self.profile)
        self.assertEqual(store.lookup(self.context, operation).status, "known")
        self.assertEqual(store.execute(self.context, "review_forgetting", {"reference": ref}).reason,
                         "memory_key_migration_required")
        second = store.execute(self.context, "commit", {"expected_head": 1, "record": {
            "record_id": ref["record_id"], "kind": "experience", "body": "A newer version."}}, uuid4().hex)
        self.assertEqual(second.status, "known", second)
        with store.migration(self.root.parent / "copy", profile=self.profile) as copied:
            migrated = MemoryStore(copied, authorize=lambda *args: True, keys=keys)
            self.assertNotIn(b"Legacy body.", migrated.path.read_bytes())
            self.assertEqual(migrated.execute(self.context, "read", ref).result["record"]["body"], "Legacy body.")
            self.assertEqual(migrated.execute(self.context, "review_forgetting", {"reference": ref}).status, "known")
            self.assertEqual(migrated.lookup(self.context, operation), store.lookup(self.context, operation))
            with migrated.recovery_snapshot([self.context]) as snapshot:
                self.assertNotIn("Legacy body.", json.dumps(snapshot))
                self.assertEqual(len(snapshot["members"][0]["operations"]), 2)

    def test_selected_projection_excludes_unselected_bodies_and_other_members(self):
        selected, operation, source = self.commit(body="A selected lasting judgment.", selected=True)
        self.commit(body="Unselected secret body must not be exported.")
        self.commit(body="Another member's selected secret.", selected=True,
                    context=Context("f" * 32, self.context.scope, self.context.guest_boot))
        before = self.store.path.read_bytes()
        with self.store.recovery_snapshot([self.context]) as value:
            self.assertEqual(self.context.scope, value["scope"])
            self.assertEqual([self.context.principal], [item["member_id"] for item in value["members"]])
            member = value["members"][0]
            self.assertEqual(2, member["collection"]["head"])
            self.assertEqual([selected], [item["reference"] for item in member["records"]])
            self.assertEqual("A selected lasting judgment.", member["records"][0]["record"]["body"])
            self.assertEqual(source["source_id"], member["sources"][0]["source_id"])
            self.assertIn(operation, [item["operation_id"] for item in member["operations"]])
            self.assertNotIn("Unselected secret", json.dumps(value))
            self.assertNotIn("Another member's selected secret", json.dumps(value))
            self.assertNotIn("body", json.dumps(member["operations"]))
            json.dumps(value, allow_nan=False)
        self.assertEqual(before, self.store.path.read_bytes())
        self.assertTrue(self.checked)
        self.assertTrue(all(item[1:] == ("memories", "recovery_export", {}, None) for item in self.checked))

    def test_stream_keeps_member_selection_and_the_complete_original_receipt_sequence(self):
        ref, first, _ = self.commit(body="Keep this revision", selected=True)
        _, second, _ = self.commit(body="Omit this unselected body")
        rows = []
        with self.store.recovery_snapshot([self.context], emit=lambda kind, row: rows.append((kind, row))) as result:
            self.assertEqual(result["members"], 1)
            self.assertEqual(result["operations"], 2)
        self.assertNotIn("Omit this unselected body", json.dumps(rows))
        self.assertTrue(all(row["member_id"] == self.context.principal for _, row in rows))
        self.assertEqual([r["reference"] for key, r in rows if key == "records"], [ref])
        self.assertEqual([r["operation_id"] for key, r in rows if key == "operations"], [first, second])

    def test_current_and_optional_selection_are_exact_and_withdrawal_excludes_body(self):
        current, _, _ = self.commit(body="Current selected identity.", kind="self_description", selected=True)
        optional, _, source = self.commit(body="An optional selected experience.")
        withdrawn, _, _ = self.commit(body="Withdrawn selected secret.")
        result = self.store.execute(self.context, "commit", {"expected_head": 3,
            "selection": [{"mode": "current", "requirement": "required"},
                {"mode": "exact", "requirement": "optional", **optional},
                {"mode": "exact", "requirement": "optional", **withdrawn}],
            "withdraw": [withdrawn]}, uuid4().hex)
        self.assertEqual("known", result.status, result)
        restricted = self.store.update_source(self.context, source["source_id"], {
            "revision": source["revision"], "content_sha256": source["content_sha256"],
            "current": True, "readable": True, "use_allowed": False, "recipients": []}, expected_epoch=3)
        self.assertEqual("known", restricted.status, restricted)
        with self.store.recovery_snapshot((self.context,)) as value:
            member = value["members"][0]
            records = {item["reference"]["record_id"]: item for item in member["records"]}
            self.assertEqual(current, member["collection"]["current"])
            self.assertEqual(3, len(records))
            self.assertTrue(records[withdrawn["record_id"]]["withdrawn"])
            self.assertNotIn("record", records[withdrawn["record_id"]])
            self.assertNotIn("Withdrawn selected secret", json.dumps(value))
            observation = next(item["observation"] for item in member["sources"] if item["source_id"] == source["source_id"])
            self.assertFalse(observation["use_allowed"])

    def test_export_rechecks_explicit_member_and_scope_authority(self):
        contexts = ([Context(self.context.principal, "members:foreign", self.context.guest_boot)],
                    [Context("f" * 32, self.context.scope, self.context.guest_boot)],
                    [self.context, Context("f" * 32, self.context.scope, self.context.guest_boot)])
        for selected in contexts:
            with self.subTest(contexts=selected), self.assertRaises(PermissionError):
                with self.store.recovery_snapshot(selected):
                    self.fail("Unauthorized projection was exposed")
        self.authorized = 1
        with self.assertRaises(PermissionError):
            with self.store.recovery_snapshot([self.context]):
                self.fail("Truthiness must not grant export authority")

    def test_explicit_export_authority_does_not_change_normal_memory_permissions(self):
        self.commit(body="Selected export-only content.", selected=True)
        store = MemoryStore(self.root, authorize=lambda *args: False)
        with self.assertRaises(PermissionError):
            with store.recovery_snapshot([self.context]):
                self.fail("Ordinary access cannot imply recovery export rights")
        with store.recovery_snapshot([self.context], export_authorize=lambda context:
                                     context == self.context) as value:
            self.assertEqual("Selected export-only content.", value["members"][0]["records"][0]["record"]["body"])
            self.assertEqual("rejected", store.execute(self.context, "catalog", {}).status)
        foreign = Context(self.context.principal, "members:foreign", self.context.guest_boot)
        with self.assertRaises(PermissionError):
            with store.recovery_snapshot([foreign], export_authorize=lambda context: True):
                self.fail("Export hook cannot replace the store's member scope")
        with self.assertRaises(PermissionError):
            with store.recovery_snapshot([self.context], export_authorize=lambda context: 1):
                self.fail("Export authority requires literal True")

    def test_lock_refuses_concurrent_writer_and_is_released_after_exit(self):
        self.commit(body="Selected.", selected=True)
        with closing(sqlite3.connect(self.store.path, isolation_level=None, timeout=0)) as writer:
            with self.store.recovery_snapshot([self.context]):
                with self.assertRaises(sqlite3.OperationalError):
                    writer.execute("BEGIN IMMEDIATE")
            writer.execute("BEGIN IMMEDIATE")
            writer.rollback()

    def test_missing_selected_source_dependency_fails_closed(self):
        self.commit(body="Selected source must remain covered.", selected=True)
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute("DELETE FROM sources")
            db.commit()
        with self.assertRaises(ValueError):
            with self.store.recovery_snapshot([self.context]):
                self.fail("Incomplete source custody must not look restorable")

    def test_unknown_record_dependency_is_not_exported_as_complete(self):
        reference, _, _ = self.commit(body="Selected source dependency.", selected=True)
        with closing(sqlite3.connect(self.store.path)) as db:
            record = json.loads(db.execute("SELECT envelope FROM records").fetchone()[0])
            record["source"]["dependencies"] = [reference]
            db.execute("UPDATE records SET envelope=?", (json.dumps(record),))
            db.commit()
        with self.assertRaises(ValueError):
            with self.store.recovery_snapshot([self.context]):
                self.fail("Unknown dependencies must not be silently discarded")

    def test_missing_selected_revision_fails_closed(self):
        self.commit(body="Selected retained revision.", selected=True)
        with closing(sqlite3.connect(self.store.path)) as db:
            db.execute("DELETE FROM records")
            db.commit()
        with self.assertRaises(ValueError):
            with self.store.recovery_snapshot([self.context]):
                self.fail("Missing selected content must not be silently omitted")

    def test_bytes_outside_configured_capacity_are_refused_not_truncated(self):
        self.commit(body="First selected revision.", selected=True)
        self.commit(body="Second retained revision.")
        with closing(sqlite3.connect(self.store.path)) as db:
            config = json.loads(db.execute("SELECT value FROM configuration").fetchone()[0])
            config["profile"]["max_member_bytes"] = 1024
            db.execute("UPDATE configuration SET value=?", (json.dumps(config),))
            db.commit()
        store = MemoryStore(self.root, authorize=lambda *args: True)
        with self.assertRaises(ValueError):
            with store.recovery_snapshot([self.context]):
                self.fail("An over-capacity store cannot be partially exported")

    def test_existing_writer_refuses_capture_without_waiting_or_mutation(self):
        self.commit(body="Selected.", selected=True)
        with closing(sqlite3.connect(self.store.path, isolation_level=None, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                with self.store.recovery_snapshot([self.context]):
                    self.fail("A busy cut must be retried explicitly as a whole")
            writer.rollback()
        with self.store.recovery_snapshot([self.context]) as value:
            self.assertEqual(1, len(value["members"][0]["records"]))

    def test_lost_authority_at_release_refuses_cut_and_releases_writer_lock(self):
        self.commit(body="Selected.", selected=True)
        with self.assertRaises(PermissionError):
            with self.store.recovery_snapshot([self.context]):
                self.authorized = False
        with closing(sqlite3.connect(self.store.path, isolation_level=None, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            writer.rollback()

    def test_synthetic_profile_is_explicitly_outside_recovery_coverage(self):
        root = self.root.parent / "synthetic"
        MemoryStore.provision(root, profile=SyntheticMemoryProfile(
            time.time_ns() + 60_000_000_000, "test cleanup"), scope=self.context.scope)
        store = MemoryStore(root, authorize=lambda *args: True)
        with self.assertRaises(ValueError):
            with store.recovery_snapshot([self.context]):
                self.fail("Synthetic custody must not silently gain coverage")


if __name__ == "__main__":
    unittest.main()
