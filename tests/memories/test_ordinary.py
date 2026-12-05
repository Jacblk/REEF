"""Ordinary selected-memory custody through the public store interface."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context
from reef.memories import MemoryStore, OrdinaryMemoryProfile


class OrdinaryMemoryTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="reef-ordinary-memory-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "memories"
        self.context = Context("a" * 32, "members:ordinary", str(uuid4()))
        self.profile = OrdinaryMemoryProfile(65536, 262144, 4 * 1024 * 1024, 0)
        self.source = {"source_id": "conversation:" + "b" * 32 + ":" + "c" * 32,
                       "revision": "d" * 64, "content_sha256": "e" * 64}
        self.readable = True

    def open(self, profile=None):
        if not self.root.exists():
            MemoryStore.provision(self.root, profile=profile or self.profile, scope=self.context.scope)
        return MemoryStore(self.root, authorize=lambda *args: True,
            source_authority=lambda context, source: self.readable and context == self.context and source == self.source)

    def commit(self, store, *, context=None, head=0, body="An explicitly retained judgment.", record_id=None):
        return store.execute(context or self.context, "commit", {"expected_head": head,
            "record": {"record_id": record_id or uuid4().hex, "kind": "experience", "body": body,
                       "source": self.source}, "adopt": True, "initial": "optional"}, uuid4().hex)

    def test_retained_selection_survives_reopen_and_source_history_expiry(self):
        store = self.open()
        saved = self.commit(store)
        self.assertEqual(saved.status, "known", saved)
        self.readable = False
        reopened = self.open()
        self.assertEqual(reopened.execute(self.context, "read", saved.result["record"]).result["record"]["body"],
                         "An explicitly retained judgment.")
        self.assertEqual(reopened.execute(self.context, "catalog", {}).result["initial"][0]["revision"],
                         saved.result["record"]["revision"])
        self.assertEqual(self.commit(reopened, head=1).reason, "source_unavailable")

    def test_forged_or_foreign_source_cannot_be_retained(self):
        store = self.open()
        foreign = Context("f" * 32, self.context.scope, self.context.guest_boot)
        self.assertEqual(self.commit(store, context=foreign).reason, "source_unavailable")
        self.source = {**self.source, "source_id": "synthetic:cannot-enable"}
        self.assertEqual(self.commit(store).reason, "invalid_arguments")

    def test_withdrawn_versions_stay_charged_and_failed_growth_preserves_prior_memory(self):
        store = self.open(replace(self.profile, max_member_records=1))
        first = self.commit(store)
        self.assertEqual(first.status, "known", first)
        before = store.capacity(self.context).result
        withdrawal = store.execute(self.context, "commit", {"expected_head": 1,
            "withdraw": [first.result["record"]]}, uuid4().hex)
        self.assertEqual(withdrawal.status, "known", withdrawal)
        self.assertEqual(self.commit(store, head=2).reason, "memory_capacity_exhausted")
        after = store.capacity(self.context).result
        self.assertEqual(after["member_records"], 1)
        self.assertGreater(after["member_used_bytes"], before["member_used_bytes"])

    def test_two_members_cannot_race_past_global_record_capacity(self):
        store = self.open(replace(self.profile, max_member_records=1, max_records=1))
        def write(member):
            own = MemoryStore(self.root, authorize=lambda *args: True, source_authority=lambda *args: True)
            return self.commit(own, context=Context(member * 32, self.context.scope, self.context.guest_boot))
        with ThreadPoolExecutor(max_workers=2) as executor:
            outcomes = list(executor.map(write, ["a", "f"]))
        self.assertEqual(sorted(outcome.status for outcome in outcomes), ["known", "rejected"])
        self.assertEqual(store.capacity(self.context).result["global_records"], 1)

    def test_member_byte_ceiling_does_not_consume_another_members_share(self):
        store = self.open(replace(self.profile, max_member_bytes=6144))
        saved = self.commit(store, body="x" * 1200)
        self.assertEqual(saved.status, "known", saved)
        failed = self.commit(store, head=1, body="y" * 1200)
        self.assertEqual(failed.reason, "memory_capacity_exhausted")
        self.assertLessEqual(store.capacity(self.context).result["member_used_bytes"], 6144)
        self.assertEqual(store.execute(self.context, "read", saved.result["record"]).status, "known")
        other = Context("f" * 32, self.context.scope, self.context.guest_boot)
        other_store = MemoryStore(self.root, authorize=lambda *args: True, source_authority=lambda *args: True)
        self.assertEqual(self.commit(other_store, context=other, body="z" * 1200).status, "known")

    def test_storage_headroom_refusal_leaves_no_record_or_source_grant(self):
        store = self.open()
        with patch("reef.memories._impl.store.shutil.disk_usage") as usage:
            usage.return_value.free = 0
            self.assertEqual(self.commit(store).reason, "memory_storage_headroom_unavailable")
        self.assertEqual(store.capacity(self.context).result["member_used_bytes"], 0)
        self.assertEqual(store.source_snapshot(self.context, [self.source]).result["observations"][0]["reason"],
                         "source_unknown")

    def test_source_revocation_blocks_disclosure_without_releasing_custody(self):
        store = self.open()
        saved = self.commit(store)
        self.assertEqual(saved.status, "known", saved)
        epoch = store.source_snapshot(self.context, [self.source]).result["epoch"]
        result = store.update_source(self.context, self.source["source_id"], {
            "revision": self.source["revision"], "content_sha256": self.source["content_sha256"],
            "current": True, "readable": True, "use_allowed": False, "recipients": []}, expected_epoch=epoch)
        self.assertEqual(result.status, "known", result)
        self.assertEqual(store.execute(self.context, "read", saved.result["record"]).reason, "source_unavailable")
        self.assertEqual(store.capacity(self.context).result["member_records"], 1)

    def test_nested_ordinary_checks_keep_identity_and_cannot_mutate(self):
        store = self.open()
        with store.admission(self.context):
            with store.admission(self.context):
                self.assertEqual(store.execute(self.context, "catalog", {}).status, "known")
            self.assertEqual(self.commit(store).reason, "admission_in_progress")
            foreign = Context("f" * 32, self.context.scope, self.context.guest_boot)
            with self.assertRaises(PermissionError):
                with store.admission(foreign):
                    self.fail("A nested source guard changed its member")

    def test_growth_preserves_bounded_control_space_for_withdrawal_and_source_restriction(self):
        store = self.open(replace(self.profile, max_member_bytes=6144))
        saved = self.commit(store, body="x" * 1200)
        self.assertEqual(saved.status, "known", saved)
        self.assertEqual(self.commit(store, head=1, body="y" * 1200).reason, "memory_capacity_exhausted")
        withdrawn = store.execute(self.context, "commit", {"expected_head": 1,
            "withdraw": [saved.result["record"]], "selection": []}, uuid4().hex)
        self.assertEqual(withdrawn.status, "known", withdrawn)
        restricted = store.update_source(self.context, self.source["source_id"], {
            "revision": self.source["revision"], "content_sha256": self.source["content_sha256"],
            "current": True, "readable": True, "use_allowed": False, "recipients": []}, expected_epoch=1)
        self.assertEqual(restricted.status, "known", restricted)
        accounting = store.capacity(self.context).result
        self.assertEqual(accounting["member_records"], 1)
        self.assertLessEqual(accounting["member_used_bytes"], 6144)
        self.assertGreater(accounting["member_control_reserve_bytes"], 0)


if __name__ == "__main__":
    unittest.main()
