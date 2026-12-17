import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

from reef.core._impl.humans import HumanRegistry, admin_human_id


def _op():
    return uuid4().hex


class HumanRegistryTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "core"
        self.root.mkdir(mode=0o700)
        self.now = 1_000_000_000
        self.profile_id = uuid4().hex
        self.registry = HumanRegistry(
            self.root,
            profile_id=self.profile_id,
            principal="installer",
            admin_uid=1000,
            clock=lambda: self.now,
        )

    def tearDown(self):
        self._tmp.cleanup()

    def test_permanent_admin_identity_and_immutability(self):
        expected = admin_human_id(self.profile_id, "installer")
        self.assertEqual(self.registry.admin_id, expected)
        self.assertTrue(self.registry.is_admin(expected))
        self.assertTrue(self.registry.is_active(expected))
        self.assertEqual(self.registry.resolve_uid(1000)["human_id"], expected)
        # Lazy read does not even create humans.sqlite3
        self.assertFalse((self.root / "humans.sqlite3").exists())

        # Admin cannot be removed or leave
        rem = self.registry.remove_human(expected, human_id=expected, member_ids=[], operation_id=_op())
        self.assertEqual(rem["status"], "rejected")
        self.assertEqual(rem["reason"], "admin_cannot_be_removed")

        req = self.registry.request_leave(expected, member_ids=[], operation_id=_op())
        self.assertEqual(req["status"], "rejected")
        self.assertEqual(req["reason"], "admin_cannot_leave")

        conf = self.registry.confirm_leave(
            expected,
            confirmation=self.registry.leave_confirmation(expected, []),
            member_ids=[],
            operation_id=_op(),
        )
        self.assertEqual(conf["status"], "rejected")
        self.assertEqual(conf["reason"], "admin_cannot_leave")

    def test_admin_adds_regular_human_and_uid_resolution(self):
        op_id = _op()
        added = self.registry.add_human(
            self.registry.admin_id, display_name="Alice", linux_uid=1002, operation_id=op_id
        )
        self.assertEqual(added["status"], "known")
        alice = added["result"]["human"]
        self.assertEqual(alice["display_name"], "Alice")
        self.assertEqual(alice["role"], "member")
        self.assertEqual(alice["linux_uid"], 1002)
        self.assertEqual(alice["state"], "active")

        # Idempotent replay
        replay = self.registry.add_human(
            self.registry.admin_id, display_name="Alice", linux_uid=1002, operation_id=op_id
        )
        self.assertEqual(replay, added)

        # Conflict on changed arguments
        conflict = self.registry.add_human(
            self.registry.admin_id, display_name="Bob", linux_uid=1003, operation_id=op_id
        )
        self.assertEqual(conflict["reason"], "operation_conflict")

        # Non-admin cannot add humans
        denied = self.registry.add_human(
            alice["human_id"], display_name="Bob", linux_uid=1003, operation_id=_op()
        )
        self.assertEqual(denied["reason"], "admin_required")

        # Duplicate UID and root UID rejected
        dup = self.registry.add_human(
            self.registry.admin_id, display_name="Bob", linux_uid=1002, operation_id=_op()
        )
        self.assertEqual(dup["reason"], "linux_uid_in_use")
        root_uid = self.registry.add_human(
            self.registry.admin_id, display_name="Root", linux_uid=0, operation_id=_op()
        )
        self.assertEqual(root_uid["reason"], "invalid_linux_uid")

        # UID resolution works
        self.assertEqual(self.registry.resolve_uid(1002)["human_id"], alice["human_id"])
        self.assertIsNone(self.registry.resolve_uid(9999))

        # Scoping of list_humans
        alice_list = self.registry.list_humans(caller_human_id=alice["human_id"])
        self.assertEqual([h["human_id"] for h in alice_list["result"]["humans"]], [alice["human_id"]])
        admin_list = self.registry.list_humans(caller_human_id=self.registry.admin_id)
        self.assertEqual(len(admin_list["result"]["humans"]), 2)

    def test_member_creator_tag_is_immutable(self):
        alice = self.registry.add_human(
            self.registry.admin_id, display_name="Alice", linux_uid=1002, operation_id=_op()
        )["result"]["human"]
        m1 = _op()
        self.registry.record_member_creator(m1, alice["human_id"])
        self.assertEqual(self.registry.member_creator(m1), alice["human_id"])
        self.assertEqual(
            self.registry.member_creator_info(m1),
            {"creator_human_id": alice["human_id"], "creator_label": "Alice"},
        )
        # Re-recording same creator is idempotent; changing creator fails
        self.registry.record_member_creator(m1, alice["human_id"])
        with self.assertRaises(ValueError):
            self.registry.record_member_creator(m1, self.registry.admin_id)

        # Unrecorded legacy member defaults to admin
        legacy = _op()
        self.assertEqual(self.registry.member_creator(legacy), self.registry.admin_id)

    def test_voluntary_leave_requires_exact_confirmation_and_tracks_job(self):
        alice = self.registry.add_human(
            self.registry.admin_id, display_name="Alice", linux_uid=1002, operation_id=_op()
        )["result"]["human"]
        m1, m2 = _op(), _op()
        preview = self.registry.request_leave(alice["human_id"], member_ids=[m1], operation_id=_op())
        self.assertEqual(preview["status"], "known")
        confirmation = preview["result"]["confirmation"]

        # Mismatched member set rejected
        mismatch = self.registry.confirm_leave(
            alice["human_id"], confirmation=confirmation, member_ids=[m1, m2], operation_id=_op()
        )
        self.assertEqual(mismatch["reason"], "leave_confirmation_mismatch")

        # Matching member set transitions to departing and creates durable job
        confirmed = self.registry.confirm_leave(
            alice["human_id"], confirmation=confirmation, member_ids=[m1], operation_id=_op()
        )
        self.assertEqual(confirmed["status"], "known")
        self.assertEqual(confirmed["result"]["state"], "departing")
        self.assertIsNone(self.registry.resolve_uid(1002))
        self.assertEqual(len(self.registry.pending_departures()), 1)

        self.registry.update_departure_phase(alice["human_id"], "purging_members")
        with self.assertRaisesRegex(ValueError, "Unverified"):
            self.registry.complete_departure(alice["human_id"])
        self.registry.update_member_task(alice["human_id"], m1, "purged", stop_status="confirmed")
        done = self.registry.complete_departure(alice["human_id"], details={"human_assets_purged": True})
        self.assertEqual(done["phase"], "completed")
        self.assertEqual(self.registry.get(alice["human_id"])["state"], "departed")
        self.assertIsNone(self.registry.get(alice["human_id"])["linux_uid"])
        self.assertEqual(self.registry.pending_departures(), [])


if __name__ == "__main__":
    unittest.main()
