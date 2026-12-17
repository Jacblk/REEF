"""A deadline closes new use without proving release of protected memory."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import unittest

from reef.capabilities import Context
from reef.memories import MemoryStore, OrdinaryMemoryProfile, RevisionKeys
from tests.memories import test_ordinary as fixtures


class StorageLeaseTests(unittest.TestCase):
    def setUp(self):
        fixtures.OrdinaryMemoryTests.setUp(self)
        self.profile = OrdinaryMemoryProfile(16384, 131072, 2**24, 0)
        self.now = 10**17
        self.keys = RevisionKeys(self.root.parent / "keys")
        MemoryStore.provision(self.root, profile=self.profile, scope=self.context.scope)
        self.store = self.reopen(self.root)

    def reopen(self, root):
        return MemoryStore(root, authorize=lambda *_: True, keys=self.keys,
                           member_slots=lambda: 2, clock=lambda: self.now)

    def commit(self, head, *, operation=None, **fields):
        return self.store.execute(self.context, "commit", {"expected_head": head, **fields}, operation or uuid4().hex)

    def ask(self, *, head=0, operation=None, size=16384):
        return self.commit(head, operation=operation, storage_lease={
            "action": "request", "bytes": size, "expires_at_ns": self.now + 1000, "purpose": "project"})

    def view(self):
        return self.store.capacity(self.context).result

    def test_retry_renewal_and_verified_release_survive_reopen_and_migration(self):
        op = uuid4().hex
        free = self.view()["uncommitted_pool_bytes"]
        first = self.ask(operation=op)
        self.assertEqual(first.status, "known", first)
        self.assertEqual(first.result["storage_lease"]["grant_id"], op)
        self.assertEqual(self.ask(operation=op).result, first.result)
        self.assertEqual(self.view()["uncommitted_pool_bytes"], free - 16384)
        self.assertEqual(self.view()["member_ceiling_bytes"], 32768)
        self.assertEqual(self.ask(head=1).status, "rejected")
        self.now += 1000
        self.store = self.reopen(self.root)
        self.assertEqual(self.view()["member_ceiling_bytes"], 16384)
        self.assertEqual(self.view()["storage_lease"]["state"], "expired")
        self.assertEqual(self.view()["uncommitted_pool_bytes"], free - 16384)
        renew = {"grant_id": op, "action": "renew", "expires_at_ns": self.now + 100}
        renewed = self.commit(1, storage_lease=renew)
        self.assertEqual(renewed.status, "known", renewed)
        self.assertEqual(self.view()["storage_lease"]["renewed_ns"], self.now)
        self.assertEqual(self.view()["member_ceiling_bytes"], 32768)
        self.assertEqual(self.commit(2, storage_lease={**renew, "grant_id": uuid4().hex}).status, "rejected")
        self.assertEqual(self.commit(2, storage_lease=renew).status, "rejected")
        with self.store.migration(self.root.parent / "larger", profile=self.profile) as destination:
            target = self.reopen(destination)
            self.assertEqual(target.capacity(self.context).result["storage_lease"], self.view()["storage_lease"])
        self.store = target
        release = {"grant_id": op, "action": "release"}
        released = self.commit(2, storage_lease=release)
        self.assertEqual(released.status, "known", released)
        self.assertEqual(self.view()["uncommitted_pool_bytes"], free)
        self.assertIsNone(self.view()["storage_lease"])
        self.assertEqual(self.commit(3, storage_lease=renew).status, "rejected")
        self.assertEqual(self.store.lookup(self.context, op).result, first.result)

    def test_recovery_preserves_the_outstanding_obligation_and_purge_releases_it(self):
        operation = uuid4().hex
        free = self.view()["uncommitted_pool_bytes"]
        self.assertEqual(self.ask(operation=operation).status, "known")
        self.now += 1001
        self.assertTrue(MemoryStore.inspect_store(self.root, profile=self.profile, scope=self.context.scope)["healthy"])
        with self.store.recovery_snapshot([self.context]) as snapshot:
            member = snapshot["members"][0]
            self.assertEqual(member["storage"]["extra_bytes"], 16384)
            self.assertEqual(member["storage"]["lease"]["operation_id"], operation)
            self.assertEqual(member["storage"]["lease"]["expires_at_ns"], self.now - 1)
        rows = []
        with self.store.recovery_snapshot([self.context], emit=lambda section, row: rows.append((section, row))):
            pass
        self.assertEqual(next(row for section, row in rows if section == "members")["storage"], member["storage"])
        self.assertEqual(self.store.purge_member(self.context, self.context.principal).status, "rejected")
        owner = Context("core", self.context.scope, str(uuid4()))
        self.assertEqual(self.store.purge_member(owner, self.context.principal).status, "known")
        self.assertIsNone(self.view()["storage_lease"])
        self.assertEqual(self.view()["uncommitted_pool_bytes"], free)

    def test_expired_used_space_stays_readable_and_reserved_until_return_or_conversion(self):
        op = uuid4().hex
        self.assertEqual(self.ask(operation=op, size=32768).status, "known")
        references = []
        for i in range(4):
            save = self.commit(i + 1, record={"record_id": uuid4().hex, "body": "X" * 2200, "kind": "experience"})
            self.assertEqual(save.status, "known", save)
            references.append(save.result["record"])
        free = self.view()["uncommitted_pool_bytes"]
        self.now += 1100
        self.assertGreater(self.view()["member_used_bytes"], 16384)
        self.assertEqual(self.view()["growth_available_bytes"], 0)
        self.assertEqual(self.commit(5, selection=[]).reason, "memory_capacity_exhausted")
        self.assertEqual(self.commit(5, storage_lease={"action": "release", "grant_id": op}).status, "rejected")
        self.assertEqual(self.view()["uncommitted_pool_bytes"], free)
        for ref in references:
            self.assertEqual(self.store.execute(self.context, "read", ref).result["record"]["body"], "X" * 2200)
        converted = self.commit(5, storage_lease={"action": "convert", "grant_id": op})
        self.assertEqual(converted.status, "known", converted)
        self.assertIsNone(self.view()["storage_lease"])
        self.assertEqual(self.view()["member_ceiling_bytes"], 49152)
        self.assertEqual(self.view()["uncommitted_pool_bytes"], free)

    def test_concurrent_requests_and_expiry_at_commit(self):
        self.store.checkpoint = lambda point: setattr(self, "now", self.now + 1000) if point == "memory_before_commit" else None
        self.assertEqual(self.ask().status, "rejected")
        self.assertEqual(self.view()["member_used_bytes"], 0)
        self.store = self.reopen(self.root)
        with ThreadPoolExecutor(2) as pool:
            statuses = list(pool.map(lambda _: self.ask().status, range(2)))
        self.assertEqual(sorted(statuses), ["known", "rejected"])
        self.assertEqual(self.view()["member_ceiling_bytes"], 32768)
