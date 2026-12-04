"""Permanent member tombstones preserve audit history without restoring access."""

from pathlib import Path
import tempfile
import time
import unittest
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.members import LocalRuntime, MemberRegistry, MembersAdapter


class MemberRemovalTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-removal-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "members"
        MemberRegistry.provision(self.root, max_members=2, max_active=2, capacity_bytes=2097152)
        self.allowed, self.now = True, time.time_ns()
        self.runtime = LocalRuntime(self.root / "private")
        self.registry = self.open_registry()
        self.context = Context("operator", "members:" + self.registry.config["registry_id"], str(uuid4()))
        self.session = self.open_session()
        self.arguments = {"name": "Original member", "initial_note": "Retain the original private initialization",
                          "storage_bytes": 1048576, "retention_seconds": 3600}
        self.creation_id = uuid4().hex
        self.created = self.command("create", self.arguments, self.creation_id)
        self.assertEqual(self.created["status"], "known")
        self.member_id = self.created["result"]["member"]["member_id"]

    def open_registry(self, **options):
        return MemberRegistry(self.root, authorize=lambda *args: self.allowed, runtime=self.runtime,
                              clock=lambda: self.now, **options)

    def open_session(self, context=None, registry=None):
        context = context or self.context
        return Session(context, [MembersAdapter(context, registry or self.registry)], authorize=lambda *args: True)

    def command(self, action, arguments=None, operation_id=None, *, session=None):
        value = {"version": 1, "action": action,
                 "arguments": arguments if arguments is not None else {"member_id": self.member_id}}
        if action != "read":
            value["operation_id"] = operation_id or uuid4().hex
        return (session or self.session).execute("members", value)

    def test_removal_preserves_private_identity_and_old_create_cannot_restore_registration(self):
        private = self.root / "private" / self.member_id / "private.sqlite"
        original_bytes = private.read_bytes()
        removed = self.command("remove")
        self.assertEqual(removed["status"], "known", removed)
        self.assertEqual(removed["result"]["member"],
                         {**self.created["result"]["member"], "identity_state": "removed"})
        self.assertTrue(self.session.operation_complete(removed["operation"], removed))
        self.assertEqual(private.read_bytes(), original_bytes)
        fresh = self.open_session(registry=self.open_registry())
        self.assertEqual(fresh.lookup(removed["operation"])["result"], removed["result"])
        replayed = self.command("create", self.arguments, self.creation_id, session=fresh)
        self.assertEqual(replayed["result"]["member"]["identity_state"], "removed")
        self.assertEqual(private.read_bytes(), original_bytes)
        for action, arguments in (("rename", {"member_id": self.member_id, "name": "Cannot restore"}),
                                  ("activate", {"member_id": self.member_id})):
            with self.subTest(action=action):
                self.assertEqual(self.command(action, arguments)["reason"], "member_not_registered")
        self.assertEqual(self.command("read")["result"]["member"]["identity_state"], "removed")

    def test_removal_during_creation_preparation_cannot_be_overwritten_by_registration(self):
        operation = uuid4().hex
        removed = []

        def remove_prepared(event):
            if event == "create_prepared":
                observed = self.registry.lookup(self.context, operation)
                member = observed.result["member"]["member_id"]
                removed.append(self.command("remove", {"member_id": member}))

        session = self.open_session(registry=self.open_registry(checkpoint=remove_prepared))
        result = self.command("create", {**self.arguments, "name": "Removed before commit"}, operation,
                              session=session)
        self.assertEqual(removed[0]["status"], "known")
        self.assertEqual(result["result"]["member"]["identity_state"], "removed")
        self.assertEqual(self.registry.lookup(self.context, operation).result["member"]["identity_state"], "removed")

    def _removal_blocks_activation_at(self, stage):
        local = self.runtime

        class Runtime:
            inspect_prepared = local.inspect_prepared
            starts = 0

            def start(self, *args, authorize, **kwargs):
                if not authorize():
                    raise PermissionError("Member authority unavailable")
                self.starts += 1

            def observe(self, *args):
                return {"state": "completed" if self.starts else "not_started"}

        self.runtime = Runtime()
        self.registry = self.open_registry()
        self.session = self.open_session()
        removed = []

        def remove_before_start(event):
            if event == stage:
                removed.append(self.command("remove"))

        session = self.open_session(registry=self.open_registry(checkpoint=remove_before_start))
        operation = uuid4().hex
        activated = self.command("activate", operation_id=operation, session=session)
        self.assertEqual(removed[0]["status"], "known")
        self.assertEqual(activated["status"], "rejected", activated)
        self.assertEqual(self.runtime.starts, 0)
        self.command("activate", operation_id=operation)
        self.assertEqual(self.runtime.starts, 0)
        self.assertEqual(self.command("read")["result"]["member"]["identity_state"], "removed")

    def test_removal_after_activity_reservation_blocks_original_activation_replay(self):
        self._removal_blocks_activation_at("activate_reserved")

    def test_removal_after_dispatch_intent_blocks_native_start(self):
        self._removal_blocks_activation_at("activate_dispatch_intent")

    def test_foreign_scope_nonowner_and_member_cannot_remove(self):
        for context in (Context("operator", "different-scope", str(uuid4())),
                        Context("other-operator", self.context.scope, str(uuid4())),
                        Context(self.member_id, self.context.scope, str(uuid4()))):
            with self.subTest(context=context):
                self.assertEqual(self.command("remove", session=self.open_session(context))["status"], "rejected")
        self.allowed = False
        self.assertEqual(self.command("remove")["reason"], "not_authorized")
        self.allowed = True
        self.assertEqual(self.command("read")["result"]["member"]["identity_state"], "registered")

    def test_revocation_before_commit_leaves_identity_and_original_operation_unchanged(self):
        def revoked(event):
            if event == "remove_prepared":
                self.allowed = False

        operation = uuid4().hex
        session = self.open_session(registry=self.open_registry(checkpoint=revoked))
        self.assertEqual(self.command("remove", operation_id=operation, session=session)["reason"], "not_authorized")
        self.allowed = True
        self.assertEqual(self.command("read")["result"]["member"]["identity_state"], "registered")
        self.assertEqual(self.registry.lookup(self.context, operation).reason, "operation_not_found")

    def test_lost_removal_ack_recovers_same_tombstone_and_retains_earlier_rename(self):
        renamed = self.command("rename", {"member_id": self.member_id, "name": "Retained display name"})

        class Interrupted(BaseException):
            pass

        def interrupted(event):
            if event == "remove_committed":
                raise Interrupted()

        operation = uuid4().hex
        session = self.open_session(registry=self.open_registry(checkpoint=interrupted))
        with self.assertRaises(Interrupted):
            self.command("remove", operation_id=operation, session=session)
        fresh = self.open_session(registry=self.open_registry())
        replayed = self.command("remove", operation_id=operation, session=fresh)
        self.assertEqual(replayed["status"], "known")
        self.assertEqual(replayed["result"]["member"]["identity_state"], "removed")
        self.assertTrue(fresh.operation_complete(replayed["operation"], fresh.lookup(replayed["operation"])))
        old_rename = self.command("rename", {"member_id": self.member_id, "name": "Retained display name"},
                                  renamed["operation"]["operation_id"], session=fresh)
        self.assertEqual(old_rename["result"]["member"], replayed["result"]["member"])
        self.assertEqual(old_rename["result"]["member"]["name"], "Retained display name")

    def test_remove_conflicts_with_other_original_operations_in_both_directions(self):
        rename = self.command("rename", {"member_id": self.member_id, "name": "Before removal"})
        limits = {"max_members": 2, "max_active": 2, "capacity_bytes": 2097152}
        capacity_id = uuid4().hex
        self.assertEqual(self.registry.expand_capacity(self.context, operation_id=capacity_id, **limits).status, "known")
        for operation in (self.creation_id, rename["operation"]["operation_id"], capacity_id):
            with self.subTest(operation=operation):
                self.assertEqual(self.command("remove", operation_id=operation)["reason"], "operation_conflict")
        second = self.command("create", {**self.arguments, "name": "Another identity"})["result"]["member"]["member_id"]
        operation = uuid4().hex
        self.assertEqual(self.command("remove", operation_id=operation)["status"], "known")
        self.assertEqual(self.command("remove", {"member_id": second}, operation)["reason"], "operation_conflict")
        for action, arguments in (("create", self.arguments), ("activate", {"member_id": self.member_id}),
                                  ("rename", {"member_id": self.member_id, "name": "Cannot reuse"})):
            with self.subTest(action=action):
                self.assertEqual(self.command(action, arguments, operation)["reason"], "operation_conflict")
        self.assertEqual(self.registry.expand_capacity(self.context, operation_id=operation, **limits).reason,
                         "operation_conflict")
        self.assertEqual(self.command("read", {"member_id": second})["result"]["member"]["identity_state"], "registered")

    def test_expiration_does_not_prevent_removal_or_release_historical_reservations(self):
        capacity = self.registry.inspect_capacity(self.context).result
        self.now = self.created["result"]["member"]["retention_until_ns"]
        removed = self.command("remove")
        self.assertEqual(removed["status"], "known")
        second = self.command("create", {**self.arguments, "name": "Remaining capacity"})
        self.assertEqual(second["status"], "known")
        third = self.command("create", {**self.arguments, "name": "Cannot reuse tombstone storage"})
        self.assertEqual(third["reason"], "capacity_unavailable")
        self.assertEqual(self.registry.inspect_capacity(self.context).result, capacity)
        self.assertEqual(self.command("remove", operation_id=removed["operation"]["operation_id"])["result"],
                         removed["result"])


if __name__ == "__main__":
    unittest.main()
