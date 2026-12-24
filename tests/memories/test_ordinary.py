"""Ordinary selected-memory custody through the public store interface."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context
from reef.memories import MemoryStore, OrdinaryMemoryProfile, RevisionKeys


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

    def test_new_profiles_must_have_usable_logical_physical_and_filesystem_space(self):
        with self.assertRaises(ValueError):
            replace(self.profile, max_physical_bytes=65536)
        with self.assertRaises(ValueError):
            replace(self.profile, max_member_bytes=1024)
        legacy = OrdinaryMemoryProfile.from_config({"max_member_bytes": 1024, "max_bytes": 1024,
                                                     "reserve_bytes": 0, "max_physical_bytes": 65536})
        self.assertEqual(legacy.max_physical_bytes, 65536)
        with self.assertRaisesRegex(ValueError, "memory_physical_capacity_exhausted"):
            self.open(replace(self.profile, max_physical_bytes=131072))
        self.assertFalse(self.root.exists())
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 65536
            with self.assertRaisesRegex(ValueError, "memory_storage_headroom_unavailable"):
                self.open()
        self.assertFalse(self.root.exists())
        store = self.open(replace(self.profile, max_member_bytes=2048, max_physical_bytes=147456))
        store.keys = RevisionKeys(self.root.parent / "keys")
        result = store.execute(self.context, "commit", {"expected_head": 0, "record": {
            "record_id": uuid4().hex, "kind": "experience", "body": "x"}}, uuid4().hex)
        self.assertEqual(result.status, "known", result)
        report = self.open().capacity(self.context).result
        self.assertEqual(report["physical_control_reserve_bytes"], 147456 // 8)
        self.assertEqual(report["migration_required_free_bytes"], 2 * 147456)
        self.assertEqual(report["rollback_journal_bytes"], report["physical_bytes"])
        self.assertIn("physical_growth_available_bytes", report)
        self.assertIn("filesystem_growth_available_bytes", report)
        self.assertEqual(report["growth_available_bytes"], min(
            report[name + "_growth_available_bytes"] for name in ("physical", "filesystem", "member", "global")))

    def test_unavailable_migration_headroom_leaves_source_and_destination_untouched(self):
        store = self.protected()
        original = self.commit(store)
        target = self.root.parent / "expanded"
        required = store.capacity(self.context).result["migration_required_free_bytes"]
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = required - 1
            with self.assertRaisesRegex(ValueError, "Insufficient room"):
                with store.migration(target, profile=self.profile):
                    self.fail("Unverified destination exposed")
        self.assertFalse(target.exists())
        self.assertEqual(store.execute(self.context, "read", original.result["record"]).status, "known")

    def test_revision_129_survives_reopen_and_selected_recovery(self):
        store = self.open(replace(self.profile, max_member_bytes=1048576, max_bytes=2097152))
        identity = uuid4().hex
        for index in range(129):
            saved = self.commit(store, head=index, record_id=identity, body=f"Revision {index + 1}")
            self.assertEqual(saved.status, "known", (index + 1, saved))
        reopened = self.open()
        self.assertEqual(reopened.capacity(self.context).result["member_records"], 129)
        with reopened.recovery_snapshot([self.context]) as snapshot:
            member = snapshot["members"][0]
            self.assertEqual(len(member["operations"]), 129)
            self.assertEqual(member["records"][0]["reference"], saved.result["record"])

    def protected(self):
        store = self.open()
        store.keys = RevisionKeys(self.root.parent / "keys")
        return store

    def test_departure_removes_only_its_own_keys_after_an_interrupted_memory_commit(self):
        store = self.protected()
        other = Context("b" * 32, self.context.scope, str(uuid4()))
        peer = store.execute(other, "commit", {"expected_head": 0, "record": {
            "record_id": uuid4().hex, "kind": "experience", "body": "My retained memory."}}, uuid4().hex)
        self.assertEqual(peer.status, "known", peer)
        preserved = set(store.keys.directory.iterdir())
        persist = store.keys.persist

        def interrupted(pending):
            persist(pending)
            raise OSError("Crash before SQLite commit")

        with patch.object(store.keys, "persist", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "Crash"):
                self.commit(store)
        reopened = self.protected()
        self.assertEqual(reopened.capacity(self.context).result["member_records"], 0)
        self.assertEqual(len(list(reopened.keys.directory.iterdir())), len(preserved) + 1)
        host = Context("d" * 32, self.context.scope, str(uuid4()))
        for _ in range(2):
            self.assertEqual(reopened.purge_member(host, self.context.principal).status, "known")
            self.assertEqual(set(reopened.keys.directory.iterdir()), preserved)
            self.assertEqual(reopened.execute(other, "read", peer.result["record"]).status, "known")

    def test_purge_recognizes_a_legacy_record_and_leaves_unattributed_files_alone(self):
        store = self.protected()
        old_prepare = RevisionKeys.prepare
        with patch.object(store.keys, "prepare", side_effect=lambda record, **_: old_prepare(record)):
            retained = self.commit(store)
        self.assertEqual(retained.status, "known", retained)
        self.assertEqual(self.protected().execute(self.context, "read", retained.result["record"]).status, "known")
        original, = store.keys.directory.iterdir()
        # No active envelope or durable receipt attributes this legacy name.
        unmatched = store.keys.directory / ("f" * 64)
        store.keys.persist({unmatched.name: bytes(64)})
        host = Context("d" * 32, self.context.scope, str(uuid4()))
        self.assertEqual(self.protected().purge_member(host, self.context.principal).status, "known")
        self.assertFalse(original.exists())
        self.assertEqual(list(store.keys.directory.iterdir()), [unmatched])

    def test_tampered_pad_blocks_exact_read_and_group_retention(self):
        store = self.protected()
        record = {"record_id": uuid4().hex, "kind": "experience", "body": "Safe", "event_id": uuid4().hex}
        saved = store.execute(self.context, "commit", {"expected_head": 0, "record": record}, uuid4().hex)
        path, = store.keys.directory.iterdir()
        key = bytearray(path.read_bytes())
        key[-2] ^= 1
        path.write_bytes(key)
        result = store.execute(self.context, "read", saved.result["record"])
        self.assertEqual(result.status, "rejected")
        other = {**record, "record_id": uuid4().hex}
        group = store.execute(self.context, "commit", {"expected_head": 1, "records": [other, record]}, uuid4().hex)
        self.assertEqual(group.status, "rejected")
        self.assertEqual(store.capacity(self.context).result["member_records"], 1)

    def test_forgetting_recovers_same_operation_after_key_removal_interruption(self):
        store = self.protected()
        ref = self.commit(store).result["record"]
        review = store.execute(self.context, "review_forgetting", {"reference": ref}).result
        args = {"reference": ref, "confirmation": review["confirmation"], "accept_irreversible_loss": True,
                "remove_selection": True}
        op = uuid4().hex
        def interrupt(point):
            if point == "memory_key_removed":
                raise RuntimeError("simulated interruption")
        store.checkpoint = interrupt
        with self.assertRaises(RuntimeError):
            store.execute(self.context, "forget", args, op)
        store = self.protected()
        self.assertEqual(store.execute(self.context, "read", ref).status, "rejected")
        self.assertEqual(store.lookup(self.context, op).status, "unknown")
        resumed = store.execute(self.context, "forget", args, op)
        self.assertEqual(resumed.status, "known", resumed)
        self.assertEqual(self.protected().lookup(self.context, op), resumed)
        with store.recovery_snapshot([self.context]) as snapshot:
            self.assertEqual(snapshot["members"][0]["records"], [])

    def test_empty_selections_cannot_exhaust_withdrawal_reserve(self):
        store = self.open(replace(self.profile, max_member_bytes=16384))
        ref = self.commit(store).result["record"]
        for head in range(1, 60):
            result = store.execute(self.context, "commit", {"expected_head": head, "selection": []}, uuid4().hex)
            if result.status != "known":
                break
        self.assertEqual(result.reason, "memory_capacity_exhausted")
        withdrawn = store.execute(self.context, "commit", {"expected_head": head, "withdraw": [ref]}, uuid4().hex)
        self.assertEqual(withdrawn.status, "known", withdrawn)

    def test_changed_use_requires_a_fresh_member_review(self):
        store = self.protected()
        ref = self.commit(store).result["record"]
        review = store.execute(self.context, "review_forgetting", {"reference": ref}).result
        args = {"reference": ref, "confirmation": review["confirmation"], "accept_irreversible_loss": True,
                "remove_selection": False}
        self.assertEqual(store.execute(self.context, "forget", args, uuid4().hex).reason, "selection_decision_required")
        self.assertEqual(store.execute(self.context, "commit", {"expected_head": 1, "selection": []},
                                       uuid4().hex).status, "known")
        self.assertEqual(store.execute(self.context, "forget", args, uuid4().hex).reason, "forgetting_review_changed")
        self.assertEqual(store.execute(self.context, "read", ref).status, "known")

    def test_separate_key_disk_requires_headroom(self):
        store = self.protected()
        with patch("reef.memories._impl.store.shutil.disk_usage") as usage:
            usage.side_effect = lambda path: type("Disk", (), {"free": 10 ** 8 if path == self.root else 0})
            self.assertEqual(self.commit(store).reason, "memory_storage_headroom_unavailable")
        self.assertEqual(store.capacity(self.context).result["member_records"], 0)

    def test_many_matching_topics_do_not_reopen_the_same_protected_body_at_page_edges(self):
        self.profile = replace(self.profile, max_member_bytes=131072)
        store = self.protected()
        topics = [f"topic-{i}" for i in range(9)]
        for index in range(10):
            result = store.execute(self.context, "commit", {"expected_head": index, "record": {
                "record_id": uuid4().hex, "kind": "experience", "body": "x", "topics": topics}}, uuid4().hex)
            self.assertEqual(result.status, "known", result)
        with patch.object(store.keys, "read", wraps=store.keys.read) as opened:
            recalled = store.execute(self.context, "recall", {"topics": topics, "limit": 2})
            self.assertEqual(recalled.result["minimum_events"], 10)
            self.assertEqual(opened.call_count, 10)

    def test_recall_counts_eligible_events_across_pages(self):
        store = self.open(replace(self.profile, max_member_bytes=1048576, max_bytes=2097152))
        for index in range(131):
            result = store.execute(self.context, "commit", {"expected_head": index,
                "record": {"record_id": uuid4().hex, "kind": "experience", "body": "Shared a song.",
                           "topics": ["song"]}}, uuid4().hex)
            self.assertEqual(result.status, "known")
        recalled = store.execute(self.context, "recall", {"topic": "song", "limit": 2}).result
        self.assertEqual(recalled["minimum_events"], 131)
        self.assertEqual(len(recalled["records"]), 2)
        self.assertFalse(recalled["complete"])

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
        store = self.open(replace(self.profile, max_member_bytes=4816))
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

    def test_two_members_cannot_race_past_global_byte_capacity(self):
        store = self.open(replace(self.profile, max_member_bytes=5000, max_bytes=5000))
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

    def test_growth_estimate_needs_history_and_respects_control_space(self):
        store = self.open()
        now = 1_000_000_000
        store.clock = lambda: now
        self.assertEqual(self.commit(store).status, "known")
        first = store.capacity(self.context).result
        self.assertIsNone(first["member_estimated_seconds_remaining"])
        now += 86400 * 10 ** 9
        store = self.open()
        store.clock = lambda: now
        self.assertEqual(self.commit(store, head=1).status, "known")
        view = store.capacity(self.context).result
        self.assertEqual(view["member_growth_bytes_per_day"], view["member_used_bytes"] - first["member_used_bytes"])
        self.assertGreater(view["member_estimated_seconds_remaining"], 0)
        self.assertEqual(view["member_remaining_bytes"], 65536 - view["member_used_bytes"])
        self.assertEqual(view["member_growth_available_bytes"], view["member_remaining_bytes"] - 8192)
        self.assertLessEqual(view["growth_available_bytes"], view["member_growth_available_bytes"])
        self.assertGreater(view["global_estimated_seconds_remaining"], view["member_estimated_seconds_remaining"])

    def test_emergency_saves_use_only_the_members_reserved_space_once(self):
        store = self.open(replace(self.profile, max_member_bytes=7200))
        reserved = store.execute(self.context, "commit", {"expected_head": 0,
            "emergency_bytes": 4600}, uuid4().hex)
        self.assertEqual(reserved.status, "known", reserved)
        self.assertEqual(self.commit(store, head=1).reason, "memory_capacity_exhausted")
        args = {"expected_head": 1, "record": {"record_id": uuid4().hex, "kind": "experience",
                "body": "This matters."}, "use_emergency": True}
        operation = uuid4().hex
        saved = store.execute(self.context, "commit", args, operation)
        self.assertEqual(saved.status, "known", saved)
        remaining = self.open().capacity(self.context).result["member_emergency_bytes"]
        self.assertLess(remaining, 4600)
        self.assertEqual(self.open().execute(self.context, "commit", args, operation), saved)
        self.assertEqual(store.capacity(self.context).result["global_emergency_bytes"], remaining)

    def test_atomic_experience_preserves_distinct_feelings_and_rejects_partial_saves(self):
        store = self.open(replace(self.profile, max_member_bytes=8192))
        event_id = uuid4().hex
        pieces = [{"record_id": uuid4().hex, "kind": kind, "body": body, "event_id": event_id}
                  for kind, body in [("experience", "I received a song."), ("feeling", "Joy."),
                                     ("judgment", "I might like composing.")]]
        args = {"expected_head": 0, "records": pieces}
        failed = store.execute(self.context, "commit", {**args, "records":
            [{**item, "body": "x" * 2800} for item in pieces]}, uuid4().hex)
        self.assertEqual(failed.reason, "memory_capacity_exhausted")
        self.assertEqual(store.capacity(self.context).result["member_used_bytes"], 0)
        saved = store.execute(self.context, "commit", args, uuid4().hex)
        self.assertEqual(saved.status, "known", saved)
        reopened = self.open()
        for ref, piece in zip(saved.result["records"], pieces, strict=True):
            record = reopened.execute(self.context, "read", ref).result["record"]
            self.assertEqual(record["event_id"], event_id)
            self.assertEqual(record["kind"], piece["kind"])
            self.assertEqual(record["body"], piece["body"])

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
