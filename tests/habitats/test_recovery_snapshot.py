"""Habitat recovery covers journal identities, never disks or live guests."""

from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock
from uuid import uuid4

from reef.capabilities import Context
from reef.members import MemberRegistry
from reef.habitats import QemuManager


class HabitatRecoverySnapshotTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-habitat-snapshot-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        MemberRegistry.provision(self.root / "members")
        QemuManager.provision(self.root / "habitats")
        self.members = MemberRegistry(self.root / "members", authorize=lambda *args: True)
        self.context = Context("operator", "members:" + self.members.config["registry_id"], str(uuid4()))
        created = self.members.execute(self.context, "create", {
            "name": "Fern", "initial_note": "SECRET_NOTE",
            "storage_bytes": 1048576, "retention_seconds": 3600}, uuid4().hex)
        self.member_id = created.result["member"]["member_id"]
        self.driver = Mock()
        self.manager = QemuManager(self.root / "habitats", members=self.members,
            authorize=lambda *args: True, image=None, driver=self.driver)
        self.path = self.root / "habitats" / "habitats.sqlite"
        self.operation_id, self.start_id = uuid4().hex, uuid4().hex
        profile = {"kernel": str(self.root / "unread-kernel"), "initrd": str(self.root / "SECRET_IMAGE_PATH"),
            "kernel_sha256": "c" * 64, "initrd_sha256": "d" * 64,
            "memory_mb": 512, "vcpus": 1, "disk_bytes": 128 * 1048576,
            "unknown_future_field": "SECRET_FUTURE_PROFILE"}
        with closing(sqlite3.connect(self.path)) as database:
            database.execute("INSERT INTO allocations VALUES (?,?,?,?,?,?,?)", (
                self.member_id, self.context.scope, "operator", self.manager.configuration,
                json.dumps(profile), "starting", self.start_id))
            database.execute("INSERT INTO instances VALUES (?,?,?,?,?)", (
                self.start_id, self.member_id, None, None, None))
            database.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?)", (
                "e" * 64, "operator", self.context.scope, self.operation_id, "start", self.member_id,
                "f" * 64, self.start_id, "dispatched", '{"private":"SECRET_RESULT"}'))
            database.commit()

    def test_debian_image_and_fixed_port_are_exported_without_reading_template_or_slot(self):
        manager = QemuManager(self.root / "habitats", members=self.members,
            authorize=lambda *args: True, image=self.root / "SECRET_TEMPLATE",
            image_sha256="a" * 64, driver=self.driver)
        profile = {"image_sha256": "b" * 64, "memory_mb": 1024, "vcpus": 1,
                   "disk_bytes": 20 * 1024**3, "host_port_start": 2048,
                   "private_field": "SECRET_FUTURE_PROFILE"}
        with closing(sqlite3.connect(self.path)) as database:
            database.execute("UPDATE allocations SET profile=?", (json.dumps(profile),))
            database.commit()
        with manager.recovery_snapshot(self.context) as snapshot:
            metadata = snapshot["allocations"][0]["profile"]
            self.assertEqual(metadata["host_port_start"], 2048)
            self.assertEqual(metadata["image_sha256"], "b" * 64)
            self.assertEqual(snapshot["configuration"]["image_sha256"], "a" * 64)
            self.assertIn("guest_snapshots", snapshot["uncovered"])
            self.assertNotIn("SECRET_", json.dumps(snapshot))
            self.assertNotIn(str(self.root), json.dumps(snapshot))
            self.assertEqual(self.driver.mock_calls, [])

    def test_a_profile_cannot_export_private_data_inside_a_port_field(self):
        profile = {"image_sha256": "b" * 64, "memory_mb": 1024, "vcpus": 1,
                   "disk_bytes": 20 * 1024**3, "host_port_start": {"path": "SECRET"}}
        with closing(sqlite3.connect(self.path)) as database:
            database.execute("UPDATE allocations SET profile=?", (json.dumps(profile),))
            database.commit()
        with self.assertRaises(ValueError):
            with self.manager.recovery_snapshot(self.context):
                self.fail("Untrusted nested metadata was exported")

    def test_legacy_artifact_metadata_without_disk_or_driver_access(self):
        with self.manager.recovery_snapshot(self.context) as snapshot:
            allocation = snapshot["allocations"][0]
            self.assertEqual(allocation["active_start"], self.start_id)
            self.assertEqual(allocation["profile"]["kernel_sha256"], "c" * 64)
            self.assertEqual(allocation["profile"]["initrd_sha256"], "d" * 64)
            self.assertEqual(snapshot["operations"][0]["operation_id"], self.operation_id)
            self.assertEqual(snapshot["operations"][0]["phase"], "dispatched")
            self.assertIn("guest_disks", snapshot["uncovered"])
            self.assertNotIn("SECRET_", json.dumps(snapshot))
            self.assertNotIn(str(self.root), json.dumps(snapshot))
            self.assertEqual(self.driver.mock_calls, [])
            with closing(sqlite3.connect(self.path, timeout=0)) as writer:
                with self.assertRaises(sqlite3.OperationalError):
                    writer.execute("BEGIN IMMEDIATE")
        with closing(sqlite3.connect(self.path, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")

    def test_rejects_member_and_revoked_domain_authority(self):
        context = Context(self.member_id, self.context.scope, self.context.guest_boot)
        with self.assertRaises(PermissionError):
            with self.manager.recovery_snapshot(context):
                self.fail("Member acquired a recovery snapshot")
        self.manager.authorize = lambda *args: False
        with self.assertRaises(PermissionError):
            with self.manager.recovery_snapshot(self.context):
                self.fail("Denied recovery snapshot")

    def test_stream_and_consumer_failure_release_the_barrier(self):
        rows = []
        with self.manager.recovery_snapshot(self.context, emit=lambda key, row: rows.append((key, row))) as summary:
            self.assertEqual([key for key, _ in rows], ["allocations", "instances", "operations"])
            self.assertEqual(summary["operations"], 1)
            self.assertEqual(rows[-1][1]["operation_id"], self.operation_id)
            self.assertNotIn("SECRET_", json.dumps(rows))
        with closing(sqlite3.connect(self.path, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")
        with self.assertRaisesRegex(RuntimeError, "consumer failed"):
            with self.manager.recovery_snapshot(self.context):
                raise RuntimeError("consumer failed")
        with closing(sqlite3.connect(self.path, timeout=0)) as writer:
            writer.execute("BEGIN IMMEDIATE")


if __name__ == "__main__":
    unittest.main()
