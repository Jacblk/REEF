"""Persistence and original-operation evidence through public memory interfaces."""

from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import time
import unittest
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.memories import MemoriesAdapter, MemoryStore, SyntheticMemoryProfile


class MemoryStoreTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-memory-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "memories"
        self.context = Context("a" * 32, "members:fixture", str(uuid4()))
        self.profile = SyntheticMemoryProfile(expires_ns=time.time_ns() + 60_000_000_000,
            cleanup_owner="test-temporary-directory")
        MemoryStore.provision(self.root, profile=self.profile, scope=self.context.scope)
        self.authorize = lambda *args: True
        self.record = {"record_id": "b" * 32, "kind": "self_description",
            "body": "I prefer checking a small worked example before generalizing.",
            "source": {"source_id": "synthetic:worked-example", "revision": "v1",
                       "content_sha256": "c" * 64}}

    def session(self, *, context=None, **options):
        context = context or self.context
        store = MemoryStore(self.root, authorize=self.authorize, **options)
        return Session(context, [MemoriesAdapter(context, store)], authorize=self.authorize)

    @staticmethod
    def execute(session, action, arguments, operation_id=None):
        command = {"version": 1, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id
        return session.execute("memories", command)

    def commit(self, session, *, head=0, adopt=True, initial="required", operation_id=None, record=None):
        return self.execute(session, "commit", {"expected_head": head,
            "record": self.record if record is None else record,
            "adopt": adopt, "initial": initial}, operation_id or uuid4().hex)

    def test_adopted_record_and_selection_survive_reopen_with_original_receipt(self):
        session = self.session()
        committed = self.commit(session)
        self.assertEqual(committed["status"], "known", committed)
        receipt = committed["result"]
        self.assertEqual(receipt["committed_head"], 1)
        self.assertEqual(receipt["current"], receipt["record"])
        self.assertEqual(receipt["initial"], [{**receipt["record"], "requirement": "required"}])
        self.assertNotIn("body", str(receipt))
        reopened = self.session()
        catalog = self.execute(reopened, "catalog", {})
        self.assertEqual(catalog["result"], {"head": 1, "records": [receipt["record"]],
            "current": receipt["record"], "initial": receipt["initial"]})
        observed = self.execute(reopened, "read", receipt["record"])
        self.assertEqual(observed["result"]["record"]["body"], self.record["body"])
        self.assertEqual(observed["result"]["record"]["source"], self.record["source"])
        self.assertEqual(observed["result"]["record"]["member_id"], self.context.principal)
        self.assertEqual(reopened.lookup(committed["operation"]), committed)
        self.assertTrue(reopened.operation_complete(committed["operation"], committed))

    def test_draft_requires_a_separate_explicit_adoption(self):
        session = self.session()
        saved = self.commit(session, adopt=False, initial="none")
        self.assertEqual(saved["status"], "known", saved)
        catalog = self.execute(self.session(), "catalog", {})["result"]
        self.assertIsNone(catalog["current"])
        self.assertEqual(catalog["initial"], [])
        self.assertEqual(catalog["records"], [saved["result"]["record"]])
        adopted = self.commit(self.session(), head=1)
        self.assertEqual(adopted["status"], "known", adopted)
        self.assertEqual(adopted["result"]["record"], saved["result"]["record"])
        self.assertEqual(adopted["result"]["committed_head"], 2)
        self.assertEqual(session.lookup(saved["operation"]), saved)
        self.assertEqual(self.execute(session, "catalog", {})["result"]["head"], 2)

    def test_lost_reply_resolves_original_operation_once_after_reopen(self):
        events = []
        def checkpoint(event):
            events.append(event)
            if event == "memory_committed":
                raise TimeoutError("Synthetic lost commit reply")
        operation_id = uuid4().hex
        unknown = self.commit(self.session(checkpoint=checkpoint), operation_id=operation_id)
        self.assertEqual(unknown["status"], "unknown")
        self.assertEqual(events, ["memory_before_commit", "memory_committed"])
        reopened = self.session()
        recovered = reopened.lookup(unknown["operation"])
        self.assertEqual(recovered["status"], "known", recovered)
        self.assertTrue(reopened.operation_complete(recovered["operation"], recovered))
        self.assertEqual(self.commit(reopened, operation_id=operation_id), recovered)
        self.assertEqual(self.execute(reopened, "catalog", {})["result"]["head"], 1)
        altered = self.commit(reopened, operation_id=operation_id,
                              record={**self.record, "body": "Changed request"})
        self.assertEqual(altered["reason"], "operation_conflict")
        self.assertEqual(reopened.lookup(unknown["operation"]), recovered)

    def test_interruption_before_atomic_commit_exposes_neither_record_nor_selection(self):
        def checkpoint(event):
            if event == "memory_before_commit":
                raise RuntimeError("Synthetic interruption")
        unknown = self.commit(self.session(checkpoint=checkpoint))
        self.assertEqual(unknown["status"], "unknown")
        reopened = self.session()
        self.assertEqual(self.execute(reopened, "catalog", {})["result"],
                         {"head": 0, "records": [], "current": None, "initial": []})
        absent = reopened.lookup(unknown["operation"])
        self.assertEqual(absent["status"], "unknown")
        self.assertFalse(reopened.operation_complete(unknown["operation"], absent))

    def test_foreign_context_cannot_read_record_or_recover_original_receipt(self):
        committed = self.commit(self.session())
        foreign = self.session(context=Context("d" * 32, self.context.scope, str(uuid4())))
        self.assertEqual(self.execute(foreign, "read", committed["result"]["record"])["status"], "rejected")
        self.assertEqual(self.execute(foreign, "catalog", {})["result"]["records"], [])
        self.assertEqual(foreign.lookup(committed["operation"])["reason"], "invalid_operation_reference")
        wrong_scope = self.session(context=Context(self.context.principal, "another-scope", str(uuid4())))
        self.assertEqual(self.execute(wrong_scope, "catalog", {})["reason"], "not_authorized")
        self.assertEqual(self.execute(self.session(), "read",
            {**committed["result"]["record"], "member_id": "d" * 32})["reason"], "invalid_command")

    def test_receipt_completion_does_not_require_body_disclosure(self):
        committed = self.commit(self.session())
        self.authorize = lambda context, capability, action, arguments, operation_id: action == "lookup"
        reopened = self.session()
        denied = self.execute(reopened, "read", committed["result"]["record"])
        self.assertEqual(denied["reason"], "not_authorized")
        recovered = reopened.lookup(committed["operation"])
        self.assertEqual(recovered, committed)
        self.assertNotIn(self.record["body"], str(recovered))
        self.assertNotIn(self.record["source"]["source_id"], str(recovered))
        self.assertTrue(reopened.operation_complete(committed["operation"], recovered))
        forged = {**recovered, "result": {**recovered["result"], "committed_head": 99}}
        self.assertFalse(reopened.operation_complete(committed["operation"], forged))

    def test_finite_profile_expiry_stops_new_access_and_writes(self):
        session = self.session(clock=lambda: self.profile.expires_ns)
        self.assertEqual(self.commit(session)["reason"], "not_authorized")
        self.assertEqual(self.execute(session, "catalog", {})["reason"], "not_authorized")
        self.assertEqual(self.execute(self.session(), "catalog", {})["result"]["head"], 0)

    def test_capacity_failure_keeps_original_collection_intact(self):
        limited_root = self.root.parent / "limited"
        MemoryStore.provision(limited_root, profile=replace(self.profile, max_operations=1),
                              scope=self.context.scope)
        self.root = limited_root
        first = self.commit(self.session())
        self.assertEqual(first["status"], "known")
        rejected = self.commit(self.session(), head=1)
        self.assertEqual(rejected["reason"], "memory_capacity_exhausted")
        self.assertEqual(self.execute(self.session(), "catalog", {})["result"]["head"], 1)
        self.assertEqual(self.session().lookup(first["operation"]), first)

    def test_stale_or_unsupported_replacements_do_not_change_current_memory(self):
        session = self.session()
        first = self.commit(session)
        self.assertEqual(self.commit(session)["reason"], "stale_head")
        changed = {**self.record, "body": "A replacement awaits the invalidation milestone."}
        self.assertEqual(self.commit(session, head=1, record=changed)["reason"],
                         "revision_replacement_unavailable")
        another = {**self.record, "record_id": "d" * 32}
        self.assertEqual(self.commit(session, head=1, record=another)["reason"],
                         "current_replacement_unavailable")
        self.assertEqual(self.commit(session, head=1, initial="optional")["reason"],
                         "selection_replacement_unavailable")
        self.assertEqual(self.execute(session, "catalog", {})["result"]["current"], first["result"]["record"])
        self.assertEqual(self.execute(session, "read", first["result"]["record"])["result"]["record"]["body"],
                         self.record["body"])

    def test_concurrent_expected_head_admits_one_complete_result(self):
        first_session, second_session = self.session(), self.session()
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.commit, first_session)
            second = pool.submit(self.commit, second_session)
            outcomes = [first.result(), second.result()]
        self.assertEqual(sorted(item["status"] for item in outcomes), ["known", "rejected"])
        rejected = next(item for item in outcomes if item["status"] == "rejected")
        self.assertEqual(rejected["reason"], "stale_head")
        committed = next(item for item in outcomes if item["status"] == "known")
        catalog = self.execute(self.session(), "catalog", {})["result"]
        self.assertEqual(catalog["head"], 1)
        self.assertEqual(catalog["records"], [committed["result"]["record"]])
        self.assertEqual(catalog["current"], committed["result"]["record"])
        self.assertEqual(self.session().lookup(committed["operation"]), committed)
