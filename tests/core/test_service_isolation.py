"""Public member status stays usable across local failures and term boundaries."""

from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_runtime as fixtures
from tests.core import test_service_capacity as capacity


class ServiceIsolationTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    _directory = capacity.ServiceCapacityTests._directory

    def test_deadline_changes_only_the_finite_member_and_invalidates_old_pages(self):
        creator = self.core.execute("members", "create", {
            "name": "Finite", "initial_note": "Private deadline note", "storage_bytes": 1048576,
            "retention_seconds": 10 * 86400}, uuid4().hex)
        member = creator["result"]["member"]
        target, deadline = member["member_id"], member["retention_until_ns"]
        other = self.core.create_member("Other", "Private note", uuid4().hex,
                                        connection_id="reef-core")["result"]["member"]["member_id"]
        with CoreService(self.core) as service:
            for delta, state in ((-7 * 86400 * 10**9 - 1, "available"), (-7 * 86400 * 10**9, "expiring"),
                                 (-1, "expiring"), (0, "expired"), (1, "expired")):
                with self.subTest(delta=delta), patch("time.time_ns", return_value=deadline + delta):
                    reply = service.request("snapshot")
                    self.assertEqual(reply["status"], "known", reply["reason"])
                    self.assertNotIn("Private", str(reply))
                    data = reply["result"]
                    rows = {row["member_id"]: row for row in data["members"]}
                    self.assertEqual(data["registered_members"], 2)
                    self.assertEqual(data["expiring_members"], int(state == "expiring"))
                    self.assertEqual(rows[other]["availability"], "available")
                    self.assertIsNone(rows[other]["retention_until_ns"])
                    self.assertIn("connection", rows[other])
                    self.assertEqual(rows[target]["availability"], state)
                    self.assertEqual(rows[target]["retention_until_ns"], deadline)
                    page = service.request("snapshot_page", section="members", item_id=target)["result"]
                    self.assertEqual(page["version"], data["member_version"])
                    self.assertEqual(page["items"][0]["availability"], state)
                    if delta == -1:
                        cursor = service.request("snapshot_page", section="members", limit=1)["result"]["next_cursor"]
                    if delta == 0:
                        self.assertEqual(service.request("snapshot_page", section="members",
                                                         cursor=cursor)["reason"], "snapshot_changed")
                        self.assertEqual(rows[target]["availability_reason"], "retention_expired")
                        self.assertNotIn("connection", rows[target])
                        self.assertEqual(service.request("conversation_open", member_id=target,
                                                         operation_id=uuid4().hex)["status"], "rejected")
                        self.assertEqual(service.request("conversation_open", member_id=other,
                                                         operation_id=uuid4().hex)["status"], "known")
        reopened = self.reopen()
        with (patch("time.time_ns", return_value=deadline + 1),
              patch.object(reopened.members, "clock", return_value=deadline + 1), CoreService(reopened) as service):
            after = service.request("snapshot")
            rows = {row["member_id"]: row for row in after["result"]["members"]}
            self.assertEqual(rows[target]["availability"], "expired")
            self.assertEqual(rows[target]["retention_until_ns"], deadline)
            self.assertEqual(service.request("read", member_id=other)["status"], "known")
            with self.assertRaises(PermissionError):
                reopened.workspace(target, discover=False)
            self.assertEqual(service.request("member_rename", member_id=target, display_name="Late",
                                             operation_id=uuid4().hex)["reason"], "retention_expired")
            self.assertEqual(service.request("member_remove", member_id=target, confirm_member_id=other,
                                             operation_id=uuid4().hex)["reason"], "confirmation_required")
            exit_op = uuid4().hex
            removed = service.request("member_remove", member_id=target, confirm_member_id=target,
                                      operation_id=exit_op)
            self.assertEqual(removed["result"]["identity_state"], "removed", removed)
            self.assertEqual(service.request("member_remove", member_id=target, confirm_member_id=target,
                                             operation_id=exit_op), removed)
            page = service.request("snapshot_page", section="members", item_id=target)
            self.assertEqual(page["result"]["items"][0]["availability"], "removed")
        self.assertEqual(self.model_requests, [])

    def test_mixed_identities_and_failed_member_reads_are_local_and_public(self):
        with CoreService(self.core) as service:
            members = [row["member_id"] for row in self._directory(6)]
            with closing(sqlite3.connect(self.core.members.path)) as db:
                db.executemany("UPDATE members SET identity_state=? WHERE member_id=?",
                               zip(("preparing", "removed", "private bad state"), members))
                db.commit()
            status = service._pauses.status
            brain = self.core.brain

            def paused(member):
                if member == members[3]:
                    raise PermissionError("private recovery detail")
                return status(member)

            def read(member, action, **kwargs):
                self.assertNotIn(member, members[:3])
                if member == members[4]:
                    raise sqlite3.OperationalError("private brain detail")
                return brain(member, action, **kwargs)

            with patch.object(service._pauses, "status", paused), patch.object(self.core, "brain", read):
                for action, args in (("snapshot", {}), ("snapshot_page", {"section": "members"})):
                    reply = service.request(action, **args)
                    self.assertEqual(reply["status"], "known", reply["reason"])
                    self.assertNotIn("private ", str(reply))
                    rows = {row["member_id"]: row for row in reply["result"]["items" if args else "members"]}
                    self.assertEqual([rows[m]["availability"] for m in members],
                                     ["preparing", "removed", "unavailable", "unavailable", "unavailable", "available"])
                    for member in members[:-1]:
                        self.assertTrue(rows[member]["availability_reason"])
                        self.assertTrue(rows[member]["next_step"])
                    self.assertIn("connection", rows[members[-1]])
            with patch.object(self.core, "_current", side_effect=PermissionError("private delegation")):
                self.assertEqual(service.request("snapshot")["reason"], "service_access_unavailable")

    def test_partial_snapshot_keeps_a_warning_and_healthy_rows_within_the_wire_budget(self):
        with CoreService(self.core) as service:
            directory = self._directory(65)
            member = directory[-1]["member_id"]
            with closing(sqlite3.connect(self.core.members.path)) as db:
                db.execute("UPDATE members SET definition=json_set(definition, '$.retention_until_ns', ?) "
                           "WHERE member_id=?", (2_000_000_000_000_000_000, member))
                db.commit()
            with patch("time.time_ns", return_value=2_000_000_000_000_000_000 - 1):
                snap = service.request("snapshot")["result"]
                self.assertEqual(snap["expiring_members"], 1)
                from reef import build_identity
                self.assertEqual(snap["service"]["build"], build_identity())
                self.assertEqual(snap["members"][0]["member_id"], member)
                self.assertEqual(snap["members"][0]["availability"], "expiring")
                self.assertEqual(snap["members"][1]["availability"], "available")
                self.assertEqual(snap["snapshot_truncated"]["members"]["available"], 65)
                self.assertLessEqual(capacity.frame_size(snap), 131072)
                # Stress the actual byte budget in addition to the 32-row directory window.
                snap["accounts"] = [{"account_id": f"{i:032x}", "alias": "\U0001f600" * 80} for i in range(128)]
                snap["totals"]["accounts"] = 128
                self.assertGreater(capacity.frame_size(snap), 131072)
                bounded = CoreService._snapshot_projection(snap)
                self.assertLessEqual(capacity.frame_size(bounded), 131072)
                self.assertIn("accounts", bounded["snapshot_truncated"])
                self.assertEqual(bounded["members"][:2], snap["members"][:2])
                self.assertEqual(bounded["expiring_members"], 1)
