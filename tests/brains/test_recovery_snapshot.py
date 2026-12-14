"""Read frozen brain journal metadata without initializing an executor."""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context
from reef.brains import BrainManager
from reef.members import MemberRegistry


class BrainRecoverySnapshotTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-brain-snapshot-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        MemberRegistry.provision(self.root / "members")
        BrainManager.provision(self.root / "brains")
        self.members = MemberRegistry(self.root / "members", authorize=lambda *args: True)
        self.context = Context("operator", "members:" + self.members.config["registry_id"], str(uuid4()))
        created = self.members.execute(self.context, "create", {
            "name": "Fern", "initial_note": "PRIVATE_SEED",
            "storage_bytes": 1048576, "retention_seconds": 3600}, uuid4().hex)
        self.member_id = created.result["member"]["member_id"]
        self.path = self.root / "brains" / "brains.sqlite"
        self.operation_id, self.key = uuid4().hex, "a" * 64
        # An interrupted journal with bodies in every non-exportable column.
        with closing(sqlite3.connect(self.path)) as database:
            database.execute("INSERT INTO bindings VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
                self.member_id, 2, "connection", 3, "b" * 64, '{"private":"SECRET_PROFILE"}',
                "original-session", self.operation_id, "unknown", self.key,
                '{"private":"SECRET_USAGE"}', "SECRET_REASON"))
            database.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                self.key, "operator", self.context.scope, self.operation_id, "submit", "c" * 64,
                self.member_id, 2, "dispatched", "unknown", "original-owner", None,
                "SECRET_PROMPT", "SECRET_ANSWER", '{"private":"SECRET_RESULT"}'))
            database.execute("INSERT INTO events(member_id,generation,operation_key,payload) VALUES (?,?,?,?)",
                (self.member_id, 2, self.key, '{"text":"SECRET_EVENT"}'))
            database.execute("INSERT INTO permissions VALUES (?,?,?,?,?,?)", (
                self.member_id, 2, "original-permission", self.key, '["SECRET_OPTIONS"]', 0))
            database.commit()

    def snapshot(self, context=None, authorize=None):
        return BrainManager.recovery_snapshot(self.root / "brains", context or self.context,
            members=self.members, authorize=authorize or (lambda *args: True))

    def test_unknown_original_metadata_excludes_bodies_without_initialization(self):
        before = hashlib.sha256(self.path.read_bytes()).hexdigest()
        with patch.object(BrainManager, "__init__", side_effect=AssertionError("executor initialized")):
            with self.snapshot() as snapshot:
                self.assertEqual(snapshot["bindings"][0]["generation"], 2)
                self.assertEqual(snapshot["operations"][0]["operation_id"], self.operation_id)
                self.assertEqual(snapshot["operations"][0]["state"], "unknown")
                self.assertEqual(snapshot["permissions"][0]["request_id"], "original-permission")
                self.assertNotIn("SECRET_", json.dumps(snapshot))
                with closing(sqlite3.connect(self.path, timeout=0)) as writer:
                    with self.assertRaises(sqlite3.OperationalError):
                        writer.execute("BEGIN IMMEDIATE")
        self.assertEqual(hashlib.sha256(self.path.read_bytes()).hexdigest(), before)
        with closing(sqlite3.connect(self.path, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")

    def test_rejects_member_and_denied_domain_authority(self):
        context = Context(self.member_id, self.context.scope, self.context.guest_boot)
        with self.assertRaises(PermissionError):
            with self.snapshot(context):
                self.fail("Member acquired a recovery snapshot")
        with self.assertRaises(PermissionError):
            with self.snapshot(authorize=lambda *args: False):
                self.fail("Denied recovery snapshot")

    def test_stream_preserves_sections_and_releases_busy_source(self):
        with closing(sqlite3.connect(self.path, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            with self.assertRaises(sqlite3.OperationalError):
                with self.snapshot():
                    self.fail("Snapshot entered while a writer owned the journal")
        rows = []
        with BrainManager.recovery_snapshot(self.root / "brains", self.context, members=self.members,
                authorize=lambda *args: True, emit=lambda key, row: rows.append((key, row))) as summary:
            self.assertEqual([key for key, _ in rows], ["bindings", "operations", "permissions"])
            self.assertEqual(summary["operations"], 1)
            self.assertEqual(rows[1][1]["operation_id"], self.operation_id)
            self.assertNotIn("SECRET_", json.dumps(rows))
        with closing(sqlite3.connect(self.path, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")

    def test_revocation_after_barrier_acquisition_releases_it(self):
        calls = []
        def authorize(context, capability, action, arguments, operation_id):
            calls.append((capability, action))
            return len(calls) == 1
        with self.assertRaises(PermissionError):
            with self.snapshot(authorize=authorize):
                self.fail("Revoked authority exported metadata")
        self.assertEqual(calls, [("brains", "recovery_snapshot")] * 2)
        with closing(sqlite3.connect(self.path, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")


if __name__ == "__main__":
    unittest.main()
