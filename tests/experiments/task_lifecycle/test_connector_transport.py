"""Real-process controls for the opt-in active-guest reconnect transport."""

from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import time
import unittest
from uuid import uuid4

from experiments.task_lifecycle.connector_bridge import start_local_bridge
from experiments.task_lifecycle.connector_transport import ConnectorPair
from experiments.task_lifecycle.task_recovery import live_boot


@unittest.skipUnless(os.environ.get("REEF_INDEX_BUSYBOX") or shutil.which("bash") or shutil.which("sh"),
                     "An existing shell is required")
class ActiveGuestTransportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.binding = {"run_id": uuid4().hex, "task_id": uuid4().hex, "guest_boot": str(uuid4()),
                        "scope": "connector-transport-control", "source_sha256": "67" * 32,
                        "reef_boot": live_boot() or str(uuid4()), "visit": 1}
        self.bridge, transport = start_local_bridge(self.root, self.binding)
        self.addCleanup(self.bridge.close)
        self.pair = ConnectorPair(self.root, deadline_ns=time.time_ns() + 30 * 10**9)
        self.addCleanup(self.pair.close)
        self.pair.start(transport, self.binding)
        self.wire, request = self.pair.next_request()
        self.assertEqual(request, {"method": "describe"})

    def test_same_live_shell_proves_cursor_before_single_reply(self):
        self.pair.hold_answer(self.wire, [])
        self.pair.replace()
        correlation, outcome = self.pair.next_request()
        self.assertIsNone(correlation)
        self.assertEqual(outcome["reason"], "capability_discovery_incomplete")
        self.assertTrue(self.pair.finish()["poweroff"])
        self.assertEqual(self.bridge.wait_release()["returncode"], 0)
        frames = (self.root / "guest-serial.raw").read_text(encoding="ascii").splitlines()
        self.assertEqual(sum(line.startswith("G4 READY ") for line in frames), 1)
        self.assertEqual(sum(line.startswith("G4 RESUME ") for line in frames), 1)
        self.assertEqual(sum(line.startswith("G4 RECEIVED ") for line in frames), 1)
        processes = [json.loads(line) for line in (self.root / "connector-processes.jsonl").read_bytes().splitlines()]
        self.assertEqual([p["kind"] for p in processes], ["start", "kill", "start", "exit"])
        self.assertNotEqual((processes[0]["pid"], processes[0]["process_start"]),
                            (processes[2]["pid"], processes[2]["process_start"]))

    def test_changed_original_response_prevents_replay(self):
        self.pair.hold_answer(self.wire, [])
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as db:
            db.execute("UPDATE requests SET response='[1]'")
            db.commit()
        with self.assertRaisesRegex(ValueError, "Original response binding differs"):
            self.pair.replace()
        self.assertNotIn(b"RES ", (self.root / "connector-input.raw").read_bytes())

    def test_sending_marker_prevents_replay_of_unacknowledged_response(self):
        self.pair.hold_answer(self.wire, [])
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as db:
            db.execute("UPDATE requests SET stage='sending',sent_generation=1")
            db.commit()
        with self.assertRaisesRegex(ValueError, "response position is unresolved"):
            self.pair.replace()
        self.assertNotIn(b"RES ", (self.root / "connector-input.raw").read_bytes())

    def test_ordinary_answer_recovers_after_external_loss_without_a_hold_marker(self):
        checked = []
        def check_current():
            checked.append(self.pair.generation)
            if self.pair.generation == 1:
                self.pair.process.kill()
                self.pair.process.wait(5)
            return True

        self.pair.answer(self.wire, [], before_delivery=check_current)
        self.assertEqual(checked, [1, 2])
        self.assertIsNone(self.pair.next_request()[0])
        self.pair.finish()
        self.assertEqual(self.bridge.wait_release()["returncode"], 0)
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM events WHERE kind='held'").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT accepted_generation,sent_generation FROM requests").fetchall(),
                             [(1, 2)])
        processes = [json.loads(line) for line in (self.root / "connector-processes.jsonl").read_bytes().splitlines()]
        self.assertEqual([p["kind"] for p in processes], ["start", "loss", "start", "exit"])

    def test_revocation_after_live_challenge_withholds_original_response(self):
        self.pair.hold_answer(self.wire, [])
        def revoke():
            raw = (self.root / "guest-serial.raw").read_bytes()
            self.assertIn(b"G4 RESUME ", raw)
            self.assertNotIn(b"G4 RECEIVED ", raw)
            return False

        with self.assertRaisesRegex(ValueError, "delivery authority"):
            self.pair.replace(before_delivery=revoke)
        with closing(sqlite3.connect(self.root / "connector.sqlite")) as db:
            self.assertEqual(db.execute("SELECT stage,sent_generation FROM requests").fetchone(), ("answered", None))
        self.assertNotIn(b"RES ", (self.root / "connector-input.raw").read_bytes())

    def test_live_connector_blocks_competing_takeover(self):
        self.pair.hold_answer(self.wire, [])
        competing = ConnectorPair(self.root, deadline_ns=self.pair.deadline_ns)
        with self.assertRaises(FileExistsError):
            competing.start(self.pair.transport, self.pair.binding)
        with self.assertRaisesRegex(ValueError, "still active"):
            self.pair.recover_lost()
        self.assertIsNone(self.pair.process.poll())

    def test_stale_ready_cannot_replace_changed_guest_binding(self):
        self.pair.hold_answer(self.wire, [])
        (self.root / "connector-ready.json").write_text(json.dumps({"pid": self.pair.process.pid}))
        self.pair.binding["guest_boot"] = str(uuid4())
        with self.assertRaisesRegex(ValueError, "binding changed"):
            self.pair.replace()
        self.assertNotIn(b"RESUME ", (self.root / "connector-input.raw").read_bytes())

    def test_original_deadline_cannot_be_extended_on_takeover(self):
        self.pair.hold_answer(self.wire, [])
        self.pair.deadline_ns += 10**9
        with self.assertRaisesRegex(ValueError, "binding changed"):
            self.pair.replace()
        self.assertNotIn(b"RES ", (self.root / "connector-input.raw").read_bytes())

    def test_expired_original_deadline_stops_takeover(self):
        from unittest.mock import patch

        self.pair.hold_answer(self.wire, [])
        with patch("experiments.task_lifecycle.connector_transport.time.time_ns",
                   return_value=self.pair.deadline_ns):
            with self.assertRaisesRegex(TimeoutError, "deadline expired"):
                self.pair.replace()
        self.assertEqual(self.pair.generation, 1)
        self.assertNotIn(b"RESUME ", (self.root / "connector-input.raw").read_bytes())
