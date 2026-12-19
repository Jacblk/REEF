"""Bounded member-curated working indexes through the public memory store."""

from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from reef.capabilities import Context
from reef.memories import MemoryStore, OrdinaryMemoryProfile, RevisionKeys, SyntheticMemoryProfile


class WorkingIndexTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="reef-working-index-")
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "memory"
        self.context = Context("a" * 32, "members:ordinary", str(uuid4()))
        MemoryStore.provision(self.root, scope=self.context.scope,
            profile=OrdinaryMemoryProfile(2**20, 2**21, 2**24, 0))
        self.store = MemoryStore(self.root, authorize=lambda *args: True,
            source_authority=lambda *args: True, keys=RevisionKeys(self.root.parent / "keys"))
        self.head = 0

    def commit(self, **changes):
        return self.store.execute(self.context, "commit", {"expected_head": self.head, **changes}, uuid4().hex)

    def save(self, **fields):
        record = {"record_id": uuid4().hex, "kind": "working_index",
                  "body": "Keep the failing test in view.", **fields}
        outcome = self.commit(record=record, adopt=True)
        self.assertEqual(outcome.status, "known", outcome)
        self.head += 1
        return outcome.result

    def index(self, **influence):
        return {"influence": {"focus": "Finish the failing test.",
                              "next_step": "Reproduce the assertion.",
                              "dropped_assumptions": ["The fixture already covers startup."],
                              **influence}}

    def test_adopted_working_index_is_readable_and_selected_after_reopen(self):
        pointer = self.commit(record={"record_id": uuid4().hex, "kind": "experience",
                                      "body": "The assertion failed on the first run."})
        self.assertEqual(pointer.status, "known", pointer)
        self.head += 1
        saved = self.save(**self.index(pointers=[pointer.result["record"]]))
        catalog = self.store.execute(self.context, "catalog", {}).result
        self.assertEqual(catalog["selection"], [{"mode": "exact", "requirement": "optional",
                                                 **saved["record"]}])
        read = self.store.execute(self.context, "read", saved["record"])
        self.assertEqual(read.status, "known", read)
        self.assertEqual(read.result["record"]["influence"]["focus"], "Finish the failing test.")
        self.assertEqual(read.result["record"]["influence"]["pointers"], [pointer.result["record"]])
        reopened = MemoryStore(self.root, authorize=lambda *args: True,
            source_authority=lambda *args: True, keys=RevisionKeys(self.root.parent / "keys"))
        again = reopened.execute(self.context, "read", saved["record"])
        self.assertEqual(again.result["record"]["body"], "Keep the failing test in view.")
        self.assertEqual(reopened.execute(self.context, "catalog", {}).result["current"], None)

    def test_later_adoption_replaces_the_previous_working_index_selection(self):
        first = self.save(**self.index())
        second = self.save(record_id=uuid4().hex, **self.index(focus="Review the cue projection."))
        catalog = self.store.execute(self.context, "catalog", {}).result
        self.assertEqual([item["revision"] for item in catalog["selection"]], [second["record"]["revision"]])
        self.assertEqual(self.store.execute(self.context, "read", first["record"]).status, "known")

    def test_working_index_rejects_unbounded_or_unavailable_fields(self):
        missing = self.commit(record={"record_id": uuid4().hex, "kind": "experience",
                                      "body": "A retained observation."})
        self.assertEqual(missing.status, "known", missing)
        self.head += 1
        pointer = missing.result["record"]
        self.assertEqual(self.commit(record={"record_id": uuid4().hex, "kind": "working_index",
            "body": "Note.", "topics": ["work"], **self.index()}).reason, "invalid_arguments")
        self.assertEqual(self.commit(record={"record_id": uuid4().hex, "kind": "working_index",
            "body": "Note.", "influence": {"focus": "x" * 257}}).reason, "invalid_arguments")
        self.assertEqual(self.commit(record={"record_id": uuid4().hex, "kind": "working_index",
            "body": "Note.", "influence": {"focus": "Keep going.",
                "dropped_assumptions": ["a"] * 9}}).reason, "invalid_arguments")
        self.assertEqual(self.commit(record={"record_id": uuid4().hex, "kind": "working_index",
            "body": "Note.", "influence": {"focus": "Keep going.",
                "pointers": [pointer] * 9}}).reason, "invalid_arguments")
        unavailable = {"record_id": "f" * 32, "revision": "e" * 64}
        refused = self.commit(record={"record_id": uuid4().hex, "kind": "working_index",
            "body": "Note.", "influence": {"focus": "Keep going.", "pointers": [unavailable]}},
            adopt=True)
        self.assertEqual(refused.reason, "record_unavailable")
        self.assertEqual(self.store.execute(self.context, "catalog", {}).result["head"], 1)

    def test_sealing_a_pointer_hides_the_dependent_working_index(self):
        pointer = self.commit(record={"record_id": uuid4().hex, "kind": "experience",
                                      "body": "A private observation."})
        self.assertEqual(pointer.status, "known", pointer)
        self.head += 1
        saved = self.save(**self.index(pointers=[pointer.result["record"]]))
        blocked = self.commit(seal=[pointer.result["record"]])
        self.assertEqual(blocked.reason, "selection_decision_required")
        sealed = self.commit(selection=[], seal=[pointer.result["record"]])
        self.assertEqual(sealed.status, "known", sealed)
        self.head += 1
        self.assertEqual(self.store.execute(self.context, "read", saved["record"]).reason, "record_unavailable")

    def test_forgetting_a_working_index_removes_the_revision_and_selection(self):
        saved = self.save(**self.index())
        reviewed = self.store.execute(self.context, "review_forgetting", {"reference": saved["record"]})
        self.assertEqual(reviewed.status, "known", reviewed)
        forgotten = self.store.execute(self.context, "forget", {
            "reference": saved["record"], "confirmation": reviewed.result["confirmation"],
            "accept_irreversible_loss": True, "remove_selection": True}, uuid4().hex)
        self.assertEqual(forgotten.status, "known", forgotten)
        self.assertEqual(self.store.execute(self.context, "read", saved["record"]).reason, "record_unavailable")
        self.assertEqual(self.store.execute(self.context, "catalog", {}).result["selection"], [])

    def test_synthetic_store_rejects_a_working_index(self):
        root = Path(self.root.parent) / "synthetic"
        profile = SyntheticMemoryProfile(expires_ns=2**62, cleanup_owner="fixture")
        MemoryStore.provision(root, scope=self.context.scope, profile=profile)
        store = MemoryStore(root, authorize=lambda *args: True)
        refused = store.execute(self.context, "commit", {"expected_head": 0, "record": {
            "record_id": uuid4().hex, "kind": "working_index", "body": "Note.",
            "source": {"source_id": "synthetic:fixture", "revision": "1",
                       "content_sha256": "a" * 64}}}, uuid4().hex)
        self.assertEqual(refused.reason, "invalid_arguments")
