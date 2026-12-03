"""Source authority through public memory storage and capability interfaces."""

from pathlib import Path
import tempfile
import time
import unittest
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.memories import MemoriesAdapter, MemoryStore, SyntheticMemoryProfile
from tests.memories._legacy import legacy_store


class MemorySourceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-memory-sources-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "memories"
        self.context = Context("a" * 32, "sources:fixture", str(uuid4()))
        MemoryStore.provision(self.root, profile=SyntheticMemoryProfile(
            expires_ns=time.time_ns() + 120_000_000_000, cleanup_owner="test-directory"),
            scope=self.context.scope)
        self.store = MemoryStore(self.root, authorize=lambda *args: True)
        self.session = Session(self.context, [MemoriesAdapter(self.context, self.store)],
                               authorize=lambda *args: True)
        self.source = {"source_id": "synthetic:evidence", "revision": "v1", "content_sha256": "c" * 64}
        self.recipient = {"connection_id": "fixture", "revision": 1, "provider": "Fixture",
                          "model": "fixture-model", "endpoint": "https://fixture.example/model"}
        self.observation = {"revision": "v1", "content_sha256": "c" * 64,
            "current": True, "readable": True, "use_allowed": True, "recipients": [self.recipient]}

    def execute(self, action, arguments, operation_id=None):
        command = {"version": 1, "action": action, "arguments": arguments}
        if operation_id:
            command["operation_id"] = operation_id
        return self.session.execute("memories", command)

    def retain(self):
        return self.execute("commit", {"expected_head": 0, "record": {
            "record_id": "b" * 32, "kind": "self_description", "body": "Retained judgment alpha.",
            "source": self.source}, "adopt": True, "initial": "required"}, uuid4().hex)

    def update(self, epoch, **changes):
        outcome = self.store.update_source(self.context, self.source["source_id"],
            {**self.observation, **changes}, expected_epoch=epoch)
        self.assertEqual(outcome.status, "known", outcome)
        return outcome.result["source_epoch"]

    def test_unknown_source_retains_judgment_but_explicit_observation_controls_use(self):
        original = self.retain()
        self.assertEqual(original["status"], "known", original)
        reference = original["result"]["record"]
        denied = self.execute("read", reference)
        self.assertEqual(denied["reason"], "source_unavailable")
        before = self.execute("catalog", {})["result"]
        self.assertEqual(before["records"], [])
        self.assertFalse(before["resolved_initial"][0]["available"])
        self.assertNotIn("Retained judgment alpha.", str(before))
        updated = self.store.update_source(self.context, self.source["source_id"],
                                           self.observation, expected_epoch=0)
        self.assertEqual(updated.status, "known", updated)
        self.assertEqual(self.execute("read", reference)["result"]["record"]["body"], "Retained judgment alpha.")
        self.assertEqual(self.session.lookup(original["operation"]), original)

    def test_recovery_requires_exact_source_integrity_readability_current_use_and_rights(self):
        original = self.retain()
        reference = original["result"]["record"]
        epoch = self.update(0)
        for change in ({"readable": False}, {"revision": "v2"}, {"content_sha256": "d" * 64},
                       {"current": False}, {"use_allowed": False}):
            with self.subTest(change=change):
                epoch = self.update(epoch, **change)
                self.assertEqual(self.execute("read", reference)["reason"], "source_unavailable")
                catalog = self.execute("catalog", {})["result"]
                self.assertEqual(catalog["current"], reference)
                self.assertEqual(catalog["head"], 1)
                self.assertEqual(catalog["source_epoch"], epoch)
                self.assertEqual(catalog["initial"], [])
                self.assertEqual(self.store.read_retained(self.context, reference).result["record"]["body"],
                                 "Retained judgment alpha.")
                self.assertEqual(self.session.lookup(original["operation"]), original)
                epoch = self.update(epoch)
                self.assertEqual(self.execute("read", reference)["status"], "known")
        reopened = MemoryStore(self.root, authorize=lambda *args: True)
        observed = reopened.source_snapshot(self.context, [self.source], self.recipient)
        self.assertEqual(observed.result, {"epoch": epoch, "complete": True,
            "observations": [{"source": self.source, "eligible": True, "reason": None}]})

    def test_local_readability_does_not_allow_an_unlisted_recipient(self):
        original = self.retain()
        self.update(0, recipients=[])
        self.assertEqual(self.execute("read", original["result"]["record"])["status"], "known")
        denied = self.store.source_snapshot(self.context, [self.source], self.recipient)
        self.assertFalse(denied.result["observations"][0]["eligible"])
        self.assertEqual(denied.result["observations"][0]["reason"], "source_recipient_denied")
        self.update(1)
        for key, value in (("connection_id", "other"), ("revision", 2), ("provider", "Other"),
                           ("model", "other"), ("endpoint", "https://other.example/model")):
            with self.subTest(key=key):
                observed = self.store.source_snapshot(self.context, [self.source], {**self.recipient, key: value})
                self.assertFalse(observed.result["observations"][0]["eligible"])

    def test_catalog_paging_pins_source_epoch_even_when_collection_head_does_not_change(self):
        self.retain()
        self.update(0)
        self.execute("commit", {"expected_head": 1, "record": {
            "record_id": "d" * 32, "kind": "experience", "body": "Second judgment.", "source": self.source}}, uuid4().hex)
        first = self.execute("catalog", {"limit": 1})["result"]
        arguments = {"expected_head": first["head"], "expected_source_epoch": first["source_epoch"],
                     "cursor": first["next_cursor"], "limit": 1}
        self.assertEqual(self.execute("catalog", arguments)["status"], "known")
        self.update(1, readable=False)
        self.update(2)
        self.assertEqual(self.execute("catalog", arguments)["reason"], "stale_source_epoch")
        self.assertEqual(self.execute("catalog", {})["result"]["head"], 2)

    def test_source_checks_are_bounded_and_separately_authorized(self):
        self.update(0)
        incomplete = self.store.source_snapshot(self.context, [self.source] * 33)
        self.assertEqual(incomplete.reason, "source_evaluation_incomplete")
        foreign = Context("d" * 32, self.context.scope, str(uuid4()))
        self.assertFalse(self.store.source_snapshot(foreign, [self.source]).result["observations"][0]["eligible"])
        restricted = MemoryStore(self.root, authorize=lambda *args: False)
        self.assertEqual(restricted.source_snapshot(self.context, [self.source]).reason, "not_authorized")
        self.assertEqual(restricted.update_source(self.context, self.source["source_id"],
            self.observation, expected_epoch=1).reason, "not_authorized")
        with self.assertRaises(PermissionError):
            with restricted.admission(self.context):
                self.fail("Denied admission entered")

    def test_source_capacity_and_stale_epoch_leave_original_observation_intact(self):
        self.update(0)
        stale = self.store.update_source(self.context, self.source["source_id"],
            {**self.observation, "readable": False}, expected_epoch=0)
        self.assertEqual(stale.reason, "stale_source_epoch")
        for index in range(7):
            outcome = self.store.update_source(self.context, "synthetic:extra-%d" % index,
                self.observation, expected_epoch=index + 1)
            self.assertEqual(outcome.status, "known", outcome)
        full = self.store.update_source(self.context, "synthetic:overflow", self.observation, expected_epoch=8)
        self.assertEqual(full.reason, "memory_capacity_exhausted")
        snapshot = self.store.source_snapshot(self.context, [self.source], self.recipient)
        self.assertEqual(snapshot.result["epoch"], 8)
        self.assertTrue(snapshot.result["observations"][0]["eligible"])

    def test_admission_allows_reads_but_rejects_reentrant_source_and_memory_mutation(self):
        original = self.retain()
        self.update(0)
        other = MemoryStore(self.root, authorize=lambda *args: True)
        with self.store.admission(self.context):
            self.assertEqual(self.execute("read", original["result"]["record"])["status"], "known")
            denied = other.update_source(self.context, self.source["source_id"],
                {**self.observation, "readable": False}, expected_epoch=1)
            self.assertEqual(denied.reason, "admission_in_progress")
            withdrawn = self.execute("commit", {"expected_head": 1,
                "withdraw": [original["result"]["record"]]}, uuid4().hex)
            self.assertEqual(withdrawn["reason"], "admission_in_progress")
        self.update(1, readable=False)
        self.assertEqual(self.execute("read", original["result"]["record"])["reason"], "source_unavailable")

    def test_expiry_during_admission_does_not_grant_a_request(self):
        now = [self.store.profile.expires_ns - 1]
        timed = MemoryStore(self.root, authorize=lambda *args: True, clock=lambda: now[0])
        with self.assertRaises(PermissionError):
            with timed.admission(self.context):
                now[0] += 1

    def test_nested_admission_fails_without_waiting_for_its_own_write_lock(self):
        other = MemoryStore(self.root, authorize=lambda *args: True)
        with self.store.admission(self.context):
            with self.assertRaises(PermissionError):
                with other.admission(self.context):
                    self.fail("Nested admission entered")

    def test_source_migration_rolls_back_on_interruption_and_preserves_legacy_receipts(self):
        legacy = self.root.parent / "legacy"
        original = legacy_store(legacy, profile=self.store.profile, context=self.context,
            record={"record_id": "b" * 32, "kind": "self_description", "body": "Retained judgment alpha.",
                    "source": self.source}, operation_id="e" * 32)
        before = (legacy / "memories.sqlite").read_bytes()

        def interrupt(event):
            if event == "memory_source_before_commit":
                raise RuntimeError("Interrupted source observation")

        interrupted = MemoryStore(legacy, authorize=lambda *args: True, checkpoint=interrupt)
        with self.assertRaises(RuntimeError):
            interrupted.update_source(self.context, self.source["source_id"], self.observation, expected_epoch=0)
        self.assertEqual((legacy / "memories.sqlite").read_bytes(), before)
        reopened = MemoryStore(legacy, authorize=lambda *args: True)
        self.assertEqual(reopened.lookup(self.context, "e" * 32).result, original["result"])
        self.assertEqual(reopened.source_snapshot(self.context, []).result["epoch"], 0)
        completed = reopened.update_source(self.context, self.source["source_id"], self.observation, expected_epoch=0)
        self.assertEqual(completed.status, "known", completed)
        self.assertEqual(reopened.lookup(self.context, "e" * 32).result, original["result"])
        read = reopened.execute(self.context, "read", original["result"]["record"])
        self.assertEqual(read.status, "known", read)


if __name__ == "__main__":
    unittest.main()
