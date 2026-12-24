"""Trusted capacity growth preserves member identities and original operations."""

from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import tempfile
import unittest
from uuid import uuid4

from reef.capabilities import Context
from reef.members import LocalRuntime, MemberRegistry


class MemberCapacityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-capacity-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "members"
        MemberRegistry.provision(self.root, max_members=1, max_active=1, capacity_bytes=1048576)
        self.allowed = True
        self.registry = self.open()
        self.context = Context("operator", "members:" + self.registry.config["registry_id"], str(uuid4()))
        self.arguments = {"name": "Member", "initial_note": "Private initial note",
                          "storage_bytes": 1048576, "retention_seconds": 3600}

    def open(self):
        return MemberRegistry(self.root, authorize=lambda *args: self.allowed)

    def create(self, operation_id=None):
        return self.registry.execute(self.context, "create", self.arguments, operation_id or uuid4().hex)

    def grow(self, registry=None, operation_id=None, **limits):
        return (registry or self.registry).expand_capacity(self.context, operation_id=operation_id or uuid4().hex,
            **({"max_members": 2, "capacity_bytes": 2097152, "max_active": 2} | limits))

    def test_growth_admits_one_more_member_through_preexisting_handle_and_preserves_original(self):
        original_id = uuid4().hex
        original = self.create(original_id)
        self.assertEqual(original.status, "known")
        self.assertEqual(self.create().reason, "capacity_unavailable")
        expanded = self.grow(registry=self.open())
        self.assertEqual(expanded.status, "known")
        self.assertEqual(expanded.result["capacity"], {
            "max_members": 2, "capacity_bytes": 2097152, "max_active": 2, "max_retention_seconds": 86400})
        self.assertEqual(self.create().status, "known")
        self.assertEqual(self.create().reason, "capacity_unavailable")
        self.assertEqual(self.registry.lookup(self.context, original_id).result, original.result)
        self.assertEqual(self.registry.inspect_capacity(self.context).result["capacity"], expanded.result["capacity"])

    def test_replay_after_reopen_is_idempotent_and_observes_later_growth(self):
        operation_id = uuid4().hex
        first = self.grow(operation_id=operation_id)
        self.assertEqual(self.grow(registry=self.open(), operation_id=operation_id).result, first.result)
        self.assertEqual(self.grow(operation_id=operation_id, max_members=3).reason, "operation_conflict")
        larger = self.grow(max_members=3, capacity_bytes=3145728, max_active=3)
        replayed = self.grow(registry=self.open(), operation_id=operation_id)
        self.assertEqual(replayed.result, larger.result)
        self.assertEqual(self.open().config["registry_id"], self.registry.config["registry_id"])

    def test_existing_member_and_capacity_operations_cannot_reuse_each_others_identity(self):
        member_operation = uuid4().hex
        member = self.create(member_operation)
        self.assertEqual(self.grow(operation_id=member_operation).reason, "operation_conflict")
        capacity_operation = uuid4().hex
        self.assertEqual(self.grow(operation_id=capacity_operation).status, "known")
        self.assertEqual(self.create(capacity_operation).reason, "operation_conflict")
        activated = self.registry.execute(self.context, "activate", {
            "member_id": member.result["member"]["member_id"]}, capacity_operation)
        self.assertEqual(activated.reason, "operation_conflict")
        self.assertEqual(self.registry.lookup(self.context, member_operation).result, member.result)

    def test_invalid_limits_and_decreases_leave_current_capacity_unchanged(self):
        baseline = self.registry.inspect_capacity(self.context).result
        for limits in ({"max_members": True}, {"max_members": 1001}, {"capacity_bytes": 1048575},
                       {"capacity_bytes": 2**50 + 1}, {"max_active": 3}):
            with self.subTest(limits=limits):
                self.assertEqual(self.grow(**limits).reason, "invalid_capacity_limits")
                self.assertEqual(self.registry.inspect_capacity(self.context).result, baseline)
        grown = self.grow(max_members=3, capacity_bytes=3145728, max_active=3)
        self.assertEqual(self.grow().reason, "capacity_decrease_not_allowed")
        self.assertEqual(self.registry.inspect_capacity(self.context).result["capacity"], grown.result["capacity"])

    def test_operator_authority_scope_and_nonmember_principal_are_required(self):
        member = self.create().result["member"]["member_id"]
        for context in (Context("operator", "other-scope", self.context.guest_boot),
                        Context(member, self.context.scope, self.context.guest_boot)):
            result = self.registry.expand_capacity(context, max_members=2, capacity_bytes=2097152,
                                                   max_active=2, operation_id=uuid4().hex)
            self.assertEqual(result.reason, "not_authorized")
            self.assertEqual(self.registry.inspect_capacity(context).reason, "not_authorized")
        self.allowed = False
        self.assertEqual(self.grow().reason, "not_authorized")
        self.assertEqual(self.registry.inspect_capacity(self.context).reason, "not_authorized")
        self.allowed = True
        self.assertEqual(self.registry.inspect_capacity(self.context).result["capacity"]["max_members"], 1)

    def test_constructor_and_capacity_inspection_do_not_change_the_durable_store(self):
        before = (self.root / "registry.sqlite").read_bytes()
        registry = self.open()
        self.assertEqual(registry.inspect_capacity(self.context).status, "known")
        self.assertEqual((self.root / "registry.sqlite").read_bytes(), before)

    def test_growth_requires_an_explicit_stable_operation_id(self):
        for operation_id in (None, True, "invalid", "g" * 32):
            with self.subTest(operation_id=operation_id):
                result = self.registry.expand_capacity(self.context, max_members=2,
                    capacity_bytes=2097152, max_active=2, operation_id=operation_id)
                self.assertEqual(result.reason, "invalid_operation_id")
        self.assertEqual(self.registry.inspect_capacity(self.context).result["capacity"]["max_members"], 1)

    def test_revocation_before_commit_and_lost_commit_ack_preserve_original_growth(self):
        def revoked(event):
            if event == "capacity_prepared":
                self.allowed = False
        registry = MemberRegistry(self.root, authorize=lambda *args: self.allowed, checkpoint=revoked)
        self.assertEqual(self.grow(registry=registry).reason, "not_authorized")
        self.allowed = True
        self.assertEqual(self.registry.inspect_capacity(self.context).result["capacity"]["max_members"], 1)

        class Interrupted(BaseException):
            pass

        def lost(event):
            if event == "capacity_committed":
                raise Interrupted()
        registry = MemberRegistry(self.root, authorize=lambda *args: True, checkpoint=lost)
        operation_id = uuid4().hex
        with self.assertRaises(Interrupted):
            self.grow(registry=registry, operation_id=operation_id)
        self.assertEqual(self.grow(registry=self.open(), operation_id=operation_id).status, "known")
        self.assertEqual(self.grow(registry=self.open(), operation_id=operation_id, capacity_bytes=3145728).reason,
                         "operation_conflict")

    def test_concurrent_growth_cannot_overwrite_a_larger_committed_limit(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            smaller = pool.submit(self.grow, registry=self.open())
            larger = pool.submit(self.grow, registry=self.open(), max_members=3, capacity_bytes=3145728, max_active=3)
            self.assertIn(smaller.result().status, {"known", "rejected"})
            self.assertEqual(larger.result().status, "known")
        self.assertEqual(self.registry.inspect_capacity(self.context).result["capacity"]["max_members"], 3)

    def test_active_quota_refresh_does_not_reset_an_unknown_original_activation(self):
        local = LocalRuntime(self.root / "private")
        observed = []

        class PendingRuntime:
            prepare = local.prepare
            inspect_prepared = local.inspect_prepared

            def observe(self, member_id, activation_id):
                observed.append(member_id)
                return {"state": "unknown"}

            def start(self, *args, **kwargs):
                pass

        registry = MemberRegistry(self.root, authorize=lambda *args: True, runtime=PendingRuntime())
        first = self.create().result["member"]["member_id"]
        self.grow(max_active=1)
        second = self.create().result["member"]["member_id"]
        original_id, next_id = uuid4().hex, uuid4().hex
        original = registry.execute(self.context, "activate", {"member_id": first}, original_id)
        self.assertEqual(original.result["operation_state"], "unknown")
        observed.clear()
        self.assertEqual(registry.execute(self.context, "activate", {"member_id": second}, next_id).reason,
                         "activity_capacity_unavailable")
        self.assertEqual(observed, [first])
        self.grow(registry=self.open())
        observed.clear()
        self.assertEqual(registry.execute(self.context, "activate", {"member_id": second}, next_id).status, "known")
        # Both activities can fit even if the first is still unresolved.
        self.assertNotIn(first, observed)
        self.assertEqual(registry.lookup(self.context, original_id).result, original.result)


if __name__ == "__main__":
    unittest.main()
