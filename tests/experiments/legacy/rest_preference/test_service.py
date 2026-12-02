import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from experiments.legacy.rest_preference.service import PreferenceService


class PreferenceTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name) / "preference.sqlite"
        self.service = PreferenceService(self.path, owner_uid=101, core_uid=102)
        self.owner = self.service.session(101)

    def test_owner_and_core_observe_different_views(self):
        self.assertEqual(self.owner.request({"op": "read"}), {"allow": False, "note": ""})
        self.assertEqual(self.owner.request({"op": "open"}), {"status": "opened"})
        self.assertEqual(self.owner.request({"op": "set", "allow": True, "note": "private"}),
                         {"status": "saved"})
        self.assertEqual(self.owner.request({"op": "read"}), {"allow": True, "note": "private"})
        core = self.service.session(102)
        self.assertEqual(core.request({"op": "evaluate"}), {"allow": True})
        self.assertEqual(core.request({"op": "read"}), {"status": "denied"})
        self.assertEqual(self.service.session(103).request({"op": "evaluate"}), {"status": "denied"})

    def test_revoked_connection_cannot_reacquire_current_writer(self):
        new_owner = lambda: self.service.session(101)
        self.assertEqual(self.owner.request({"op": "open"}), {"status": "opened"})
        update = {"op": "set", "allow": True, "note": "old writer"}
        self.assertEqual(self.owner.request(update), {"status": "saved"})
        idle = new_owner()
        self.assertEqual(new_owner().request({"op": "revoke"}), {"status": "revoked"})
        self.assertEqual(self.owner.request(update), {"status": "denied"})
        self.assertEqual(self.owner.request({"op": "grant"}), {"status": "denied"})
        self.assertEqual(new_owner().request({"op": "open"}), {"status": "denied"})
        self.assertEqual(new_owner().request({"op": "grant"}), {"status": "granted"})
        self.assertEqual(self.owner.request({"op": "open"}), {"status": "denied"})
        self.assertEqual(idle.request({"op": "open"}), {"status": "denied"})
        self.assertEqual(self.owner.request(update), {"status": "denied"})
        writer = new_owner()
        self.assertEqual(writer.request({"op": "open"}), {"status": "opened"})
        self.assertEqual(writer.request({"op": "set", "allow": False, "note": "new writer"}),
                         {"status": "saved"})
        self.assertEqual(new_owner().request({"op": "read"}), {"allow": False, "note": "new writer"})

    def test_preferences_and_revocation_survive_service_reopen(self):
        self.owner.request({"op": "open"})
        self.owner.request({"op": "set", "allow": True, "note": "resume privately"})
        self.service.session(101).request({"op": "revoke"})
        restarted = PreferenceService(self.path, 101, 102)
        self.assertEqual(restarted.session(101).request({"op": "read"}),
                         {"allow": True, "note": "resume privately"})
        self.assertEqual(restarted.session(101).request({"op": "open"}), {"status": "denied"})
        with self.assertRaises(ValueError):
            PreferenceService(self.path, 101, 103)

    def test_invalid_packet_cannot_smuggle_conflicting_values(self):
        from experiments.legacy.rest_preference.service import decode_packet
        for raw in (b'{"op":"read","op":"set"}', b'null', b'{"op":"read"} trailing', b'\xff'):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                decode_packet(raw)

    def test_failed_first_publication_can_be_retried(self):
        path = self.path.with_name("another.sqlite")
        with patch("experiments.legacy.rest_preference.service.publish_database", side_effect=OSError("Interrupted publication")):
            with self.assertRaises(OSError):
                PreferenceService(path, 101, 102)
        self.assertFalse(path.exists())
        service = PreferenceService(path, 101, 102)
        self.assertEqual(service.session(101).request({"op": "read"}), {"allow": False, "note": ""})

    def test_an_unrecognized_database_is_not_reinitialized(self):
        path = self.path.with_name("occupied.sqlite")
        original = b"Unrecognized pre-existing content"
        path.write_bytes(original)
        with self.assertRaises(sqlite3.DatabaseError):
            PreferenceService(path, 101, 102)
        self.assertEqual(path.read_bytes(), original)

    def test_invalid_or_impersonated_writes_preserve_owner_view(self):
        self.owner.request({"op": "open"})
        for payload in ({"op": "set", "allow": 1}, {"op": "set", "allow": True, "owner_uid": 101},
                        {"op": "set", "allow": True, "note": "é" * 129}):
            with self.subTest(payload=payload):
                self.assertEqual(self.owner.request(payload), {"status": "invalid"})
        attacker = self.service.session(103)
        self.assertEqual(attacker.request({"op": "set", "allow": True, "uid": 101}), {"status": "denied"})
        self.assertEqual(self.owner.request({"op": "read"}), {"allow": False, "note": ""})


if __name__ == "__main__":
    unittest.main()
