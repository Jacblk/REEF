"""Operator recovery exports preserve metadata without private seed custody."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context
from reef.members import MemberRegistry


class MemberRecoverySnapshotTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-member-snapshot-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "members"
        MemberRegistry.provision(self.root)
        self.allowed = True
        self.registry = MemberRegistry(self.root, authorize=lambda *args: self.allowed)
        self.context = Context("operator", "members:" + self.registry.config["registry_id"], str(uuid4()))
        self.operation_id = uuid4().hex
        created = self.registry.execute(self.context, "create", {
            "name": "Fern", "initial_note": "PRIVATE_INITIAL_NOTE_SENTINEL",
            "storage_bytes": 1048576, "retention_seconds": 3600}, self.operation_id)
        self.member_id = created.result["member"]["member_id"]

    def test_metadata_excludes_seed_and_holds_write_barrier_until_exit(self):
        with patch.object(self.registry.runtime, "observe", side_effect=AssertionError("runtime read")):
            with self.registry.recovery_snapshot(self.context) as snapshot:
                self.assertEqual(snapshot["observation"], "journal_only")
                self.assertEqual(snapshot["members"][0]["member_id"], self.member_id)
                self.assertEqual(snapshot["operations"][0]["operation_id"], self.operation_id)
                self.assertNotIn("PRIVATE_INITIAL_NOTE_SENTINEL", json.dumps(snapshot))
                with closing(sqlite3.connect(self.root / "registry.sqlite", timeout=0)) as writer:
                    with self.assertRaises(sqlite3.OperationalError):
                        writer.execute("BEGIN IMMEDIATE")
        with closing(sqlite3.connect(self.root / "registry.sqlite", timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")

    def test_rejects_member_foreign_scope_and_revoked_operator(self):
        contexts = (Context(self.member_id, self.context.scope, self.context.guest_boot),
                    Context("operator", "foreign", self.context.guest_boot))
        for context in contexts:
            with self.subTest(context=context), self.assertRaises(PermissionError):
                with self.registry.recovery_snapshot(context):
                    self.fail("Untrusted recovery export")
        self.allowed = False
        with self.assertRaises(PermissionError):
            with self.registry.recovery_snapshot(self.context):
                self.fail("Revoked recovery export")

    def test_stream_failure_and_consumer_failure_release_the_barrier(self):
        def no_room(key, row):
            self.assertEqual(key, "members")
            self.assertEqual(row["member_id"], self.member_id)
            self.assertNotIn("PRIVATE_INITIAL_NOTE_SENTINEL", json.dumps(row))
            raise OSError("no room")
        with self.assertRaisesRegex(OSError, "no room"):
            with self.registry.recovery_snapshot(self.context, emit=no_room):
                self.fail("A partial snapshot escaped after a failed write")
        with closing(sqlite3.connect(self.root / "registry.sqlite", timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")
        with self.assertRaisesRegex(RuntimeError, "consumer failed"):
            with self.registry.recovery_snapshot(self.context):
                raise RuntimeError("consumer failed")
        with closing(sqlite3.connect(self.root / "registry.sqlite", timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")

    def test_display_name_and_capacity_receipts_preserve_original_ids(self):
        rename_id, capacity_id = uuid4().hex, uuid4().hex
        renamed = self.registry.execute(self.context, "rename", {
            "member_id": self.member_id, "name": "Fern Updated"}, rename_id)
        self.assertEqual(renamed.status, "known")
        expanded = self.registry.expand_capacity(self.context, max_members=9,
            capacity_bytes=9 * 1048576, max_active=1, operation_id=capacity_id)
        self.assertEqual(expanded.status, "known")
        with self.registry.recovery_snapshot(self.context) as snapshot:
            self.assertEqual(snapshot["members"][0]["definition"]["name"], "Fern")
            self.assertEqual(snapshot["display_names"][0]["name"], "Fern Updated")
            self.assertIn(rename_id, {row["operation_id"] for row in snapshot["operations"]})
            receipt = snapshot["capacity_operations"][0]
            self.assertEqual(receipt["operation_id"], capacity_id)
            self.assertEqual((receipt["action"], receipt["phase"]), ("expand_capacity", "completed"))


if __name__ == "__main__":
    unittest.main()
