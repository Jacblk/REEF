"""Settled activity history, scoped deletion and original request identity."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from reef.core._impl.resources import CoreResources
from tests.core.test_resources import identity


class ResourceHistoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.ledger = CoreResources(self.root)
        self.ledger.configure({"worker_slots": 8, "reserve_slots": 0,
            "source": "fixture", "observed_at_ns": 1}, identity(900))

    def admit(self, n, *, connection="local"):
        return self.ledger.admit_api_key(identity(n + 100), identity(n), connection_id=connection)

    def effect(self, n, state):
        self.assertEqual(self.admit(n)["status"], "known")
        self.ledger.attach_turn(identity(n), identity(n))
        self.ledger.dispatch(identity(n), identity(500 + n), kind="tool")
        if state:
            self.ledger.settle_dispatch(identity(n), identity(500 + n), state)

    def test_compact_preserves_original_outcome_and_unresolved_effects_across_restart(self):
        self.effect(1, "settled")
        self.ledger.stop(identity(51), identity(1), identity(101))
        self.ledger.finish(identity(1), "ended", "cancelled")
        for n, state in enumerate(("active", "held", "unknown", "ended"), 2):
            self.effect(n, "unknown" if n == 4 else "settled" if n != 5 else None)
            if state != "active":
                self.ledger.finish(identity(n), state, worker_quiescent=True)
        before = self.ledger.snapshot()["occupancy"]
        self.assertEqual(self.ledger.compact()["result"]["compacted"], 1)
        self.ledger = CoreResources(self.root)
        self.assertEqual(self.ledger.snapshot()["occupancy"], before)
        self.assertEqual(self.ledger.dispatches(identity(1)), [])
        for n in range(2, 6):
            self.assertTrue(self.ledger.dispatches(identity(n)))
            self.assertIsNotNone(self.ledger.owner(identity(n + 100)))
        proof = self.ledger.lookup(identity(1))["result"]
        self.assertEqual((proof["state"], proof["reason"], proof["stop_state"]),
                         ("ended", "cancelled", "ended"))
        self.assertNotIn("connection_id", proof)
        self.assertEqual(self.admit(1)["reason"], "original_activity_ended")
        self.assertEqual(self.admit(1, connection="changed")["reason"], "operation_conflict")
        self.assertEqual(self.ledger.stop(identity(51), identity(1), identity(101))["result"]["state"], "ended")
        self.assertIsNone(self.ledger.owner(identity(101)))
        self.assertEqual(self.ledger.compact()["result"]["compacted"], 0)

    def test_old_capacity_latch_is_migrated_once_and_unrecorded_old_wakes_are_retired(self):
        self.effect(1, "settled")
        with closing(sqlite3.connect(self.ledger.path)) as db:
            db.execute("INSERT INTO settings VALUES ('admission_closed', 'true')")
            db.commit()
        self.ledger = CoreResources(self.root)
        self.assertTrue(self.ledger.snapshot()["ledger_storage"]["admission_closed"])
        self.assertEqual(self.ledger.recover_capacity()["status"], "known")
        self.assertFalse(self.ledger.snapshot()["ledger_storage"]["admission_closed"])
        self.assertEqual(self.admit(2)["reason"], "operation_retired")
        self.assertEqual(self.ledger.lookup(identity(1))["result"]["state"], "active")
        operation = self.ledger.fresh_id()
        self.ledger = CoreResources(self.root)
        self.assertEqual(self.ledger.admit_api_key(identity(102), operation,
                         connection_id="local")["status"], "known")

    def test_scoped_purge_is_atomic_and_permanently_retires_only_deleted_evidence(self):
        self.effect(1, "settled")
        self.ledger.finish(identity(1), "held", worker_quiescent=True)
        self.ledger.resume(identity(1), identity(41))
        self.ledger.stop(identity(51), identity(1), identity(101))
        self.ledger.finish(identity(1), "ended")
        self.effect(2, "settled")
        self.ledger.finish(identity(2), "ended")
        self.ledger.compact()
        self.effect(3, "unknown")
        self.ledger.finish(identity(3), "ended")
        ids = [identity(1)]
        self.assertEqual(self.ledger.purge(ids + [identity(3)], profile="test")["status"], "rejected")
        preview = self.ledger.purge(ids, profile="test")
        confirm = preview["result"]["confirmation"]
        self.assertEqual(self.ledger.purge(ids, profile="other", confirmation=confirm)["status"], "rejected")
        self.assertEqual(self.ledger.purge([identity(2)], profile="test", confirmation=confirm)["status"], "rejected")
        self.assertEqual(self.ledger.lookup(identity(1))["result"]["state"], "ended")
        cursor = self.ledger.revision()
        deleted = self.ledger.purge(ids, profile="test", confirmation=confirm)
        self.assertEqual(deleted["result"]["deleted"], 1)
        self.ledger = CoreResources(self.root)
        self.assertEqual(self.ledger.events(0)["reason"], "resource_cursor_expired")
        self.assertEqual(self.ledger.events(cursor)["result"]["events"][-1]["kind"], "resource_history_deleted")
        self.assertEqual(self.ledger.lookup(identity(2))["result"]["state"], "ended")
        self.assertEqual(self.ledger.lookup(identity(3))["result"]["state"], "unknown")
        for command in (1, 41, 51):
            self.assertEqual(self.ledger.lookup(identity(command))["reason"], "operation_retired")
        self.assertEqual(self.admit(1)["reason"], "operation_retired")
        self.assertEqual(self.ledger.resume(identity(3), identity(41))["reason"], "operation_retired")
        self.assertEqual(self.ledger.stop(identity(51), identity(3), identity(103))["reason"], "operation_retired")
        self.assertEqual(self.ledger.owner(identity(103))["stop_state"], "none")
        fresh = self.ledger.fresh_id()
        self.assertEqual(self.ledger.admit_api_key(identity(101), fresh, connection_id="local")["status"], "known")
        self.assertEqual(self.ledger.stop(self.ledger.fresh_id(), identity(3), identity(103))["status"], "known")

    def test_ended_admission_and_resume_cannot_return_an_active_permit_before_rotation(self):
        self.effect(1, "settled")
        self.ledger.finish(identity(1), "held", worker_quiescent=True)
        self.ledger.resume(identity(1), identity(51))
        self.ledger.finish(identity(1), "ended", worker_quiescent=True)
        for stage in ("live", "archived"):
            if stage == "archived":
                self.ledger.compact()
            with self.subTest(stage=stage):
                self.assertEqual(self.admit(1)["reason"], "original_activity_ended")
                self.assertEqual(self.ledger.resume(identity(1), identity(51))["reason"], "original_activity_ended")
                self.assertEqual(self.admit(1, connection="other")["reason"], "operation_conflict")
                self.assertEqual(self.ledger.lookup(identity(1))["result"]["state"], "ended")
                self.assertFalse(any(self.ledger.snapshot()["occupancy"].values()))

    def test_event_rotation_compacts_only_settled_detail(self):
        with patch("reef.core._impl.resources._EVENTS", 3):
            self.effect(1, "settled")
            self.ledger.finish(identity(1), "ended")
            self.effect(2, "unknown")
            self.ledger.finish(identity(2), "ended")
            self.effect(3, "settled")
        self.assertEqual(self.ledger.dispatches(identity(1)), [])
        self.assertEqual(self.ledger.lookup(identity(1))["result"]["state"], "ended")
        self.assertEqual(self.ledger.dispatches(identity(2))[0]["state"], "unknown")
        self.assertEqual(self.ledger.dispatches(identity(3))[0]["state"], "settled")

    def test_migrate_original_schema_beyond_old_page_limit_and_purge_linked_commands(self):
        self.effect(1, "settled")
        self.ledger.stop(identity(11), identity(1), identity(101))
        self.ledger.finish(identity(1), "ended")
        with closing(sqlite3.connect(self.ledger.path)) as db:
            db.executescript("""
                ALTER TABLE receipts RENAME TO current_receipts;
                CREATE TABLE receipts (operation_id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,response TEXT NOT NULL);
                INSERT INTO receipts SELECT operation_id, fingerprint, response FROM current_receipts;
                DROP TABLE current_receipts;
                DROP TABLE joint_plans;
                CREATE TABLE joint_plans (operation_id TEXT PRIMARY KEY,fingerprint TEXT NOT NULL,response TEXT NOT NULL);
                CREATE TABLE legacy_history (data BLOB);
                INSERT INTO legacy_history VALUES (zeroblob(16777216));
            """)
        self.ledger = CoreResources(self.root)
        self.assertGreater(self.ledger.snapshot()["ledger_storage"]["occupied_bytes"], 16 * 1024**2)
        self.effect(2, "settled")
        self.ledger.finish(identity(2), "ended")
        self.ledger.compact()
        self.assertEqual(self.ledger.lookup(identity(11))["result"]["state"], "ended")
        selected = [identity(1)]
        token = self.ledger.purge(selected, profile="test")["result"]["confirmation"]
        self.ledger.purge(selected, profile="test", confirmation=token)
        self.assertEqual(self.ledger.lookup(identity(11))["reason"], "operation_retired")
        self.assertEqual(self.ledger.lookup(identity(2))["result"]["state"], "ended")
