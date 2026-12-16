"""Persistence and original-operation evidence through public memory interfaces."""

from contextlib import closing
from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.memories import MemoriesAdapter, MemoryStore, SyntheticMemoryProfile
from tests.memories._legacy import legacy_store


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
        self.allow_source()

    def allow_source(self):
        source = self.record["source"]
        result = MemoryStore(self.root, authorize=lambda *args: True).update_source(
            self.context, source["source_id"], {"revision": source["revision"],
            "content_sha256": source["content_sha256"], "current": True, "readable": True,
            "use_allowed": True, "recipients": []}, expected_epoch=0)
        self.assertEqual(result.status, "known", result)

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

    def test_incomplete_recovery_stage_never_replaces_the_original_database(self):
        path = self.root / "memories.sqlite"
        path.write_bytes(b"unreadable memory database")
        options = {"profile": self.profile, "scope": self.context.scope}
        status = MemoryStore.inspect_store(self.root, **options)
        self.assertEqual(status["state"], "corrupt")
        intent = {"original": status["original"], "state": status["state"], "token": uuid4().hex}
        with patch("reef.memories._impl.store._initialize_database", return_value=None) as initialize:
            with self.assertRaisesRegex(OSError, "Invalid staged continuation"):
                MemoryStore.reinitialize_after_loss(self.root, event_id=uuid4().hex, recovery=intent, **options)
        initialize.assert_called_once()
        self.assertEqual(path.read_bytes(), b"unreadable memory database")
        self.assertFalse((self.root / "preserved_corrupt").exists())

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
        self.assertEqual({key: catalog["result"][key] for key in ("head", "records", "current", "initial")},
                         {"head": 1, "records": [receipt["record"]],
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
        catalog = self.execute(reopened, "catalog", {})["result"]
        self.assertEqual({key: catalog[key] for key in ("head", "records", "current", "initial")},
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

    def test_draft_revision_preserves_current_until_explicit_adoption_and_history_stays_exact(self):
        session = self.session()
        first = self.commit(session)
        self.assertEqual(self.commit(session)["reason"], "stale_head")
        changed = {**self.record, "body": "I also check a counterexample before generalizing."}
        saved = self.commit(session, head=1, record=changed, adopt=False, initial="none")
        self.assertEqual(saved["status"], "known", saved)
        self.assertEqual(self.execute(session, "catalog", {})["result"]["current"], first["result"]["record"])
        selected = self.execute(session, "commit", {"expected_head": 2,
            "selection": [{"mode": "current", "requirement": "required"},
                          {"mode": "exact", **first["result"]["record"], "requirement": "optional"}]}, uuid4().hex)
        self.assertEqual(selected["status"], "known", selected)
        adopted = self.execute(session, "commit", {"expected_head": 3, "current": saved["result"]["record"]}, uuid4().hex)
        self.assertEqual(adopted["status"], "known", adopted)
        catalog = self.execute(self.session(), "catalog", {})["result"]
        self.assertEqual(catalog["initial"], [{**saved["result"]["record"], "requirement": "required"},
                                             {**first["result"]["record"], "requirement": "optional"}])
        self.assertEqual(catalog["selection"][0], {"mode": "current", "requirement": "required"})
        self.assertEqual(self.execute(session, "read", first["result"]["record"])["result"]["record"]["body"],
                         self.record["body"])
        self.assertEqual(session.lookup(first["operation"]), first)
        self.assertEqual(self.execute(session, "catalog", {})["result"]["head"], 4)

    def test_rollback_during_journal_inspection_rechecks_the_same_store(self):
        from reef import _state_storage

        path = self.root / "memories.sqlite"
        journal = path.with_name(path.name + "-journal")
        session = self.session()
        for module, name in ((Path, "resolve"), (_state_storage, "_cold_journal")):
            with self.subTest(check=name), closing(sqlite3.connect(path)) as writer:
                writer.execute("BEGIN IMMEDIATE")
                writer.execute("CREATE TABLE uncommitted(value TEXT)")
                self.assertTrue(journal.exists())
                inspect = getattr(module, name)

                def rollback_before_open(item, *args, **kwargs):
                    if item == journal and writer.in_transaction:
                        writer.rollback()
                    return inspect(item, *args, **kwargs)

                with patch.object(module, name, rollback_before_open):
                    result = self.execute(session, "catalog", {})
                self.assertFalse(writer.in_transaction)
                self.assertEqual(result["status"], "known", result)
                self.assertEqual(result["result"]["head"], 0)
        self.assertEqual(self.commit(session)["status"], "known")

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

    def test_withdrawal_preserves_selected_declaration_and_original_audit_evidence(self):
        session = self.session()
        first = self.commit(session)
        reference = first["result"]["record"]
        withdrawn = self.execute(session, "commit", {"expected_head": 1, "withdraw": [reference]}, uuid4().hex)
        self.assertEqual(withdrawn["status"], "known", withdrawn)
        self.assertEqual(self.execute(session, "read", reference)["reason"], "record_unavailable")
        catalog = self.execute(self.session(), "catalog", {})["result"]
        self.assertEqual(catalog["current"], reference)
        self.assertEqual(catalog["selection"], [{"mode": "current", "requirement": "required"}])
        self.assertEqual(catalog["resolved_initial"], [{"mode": "current", "requirement": "required",
                                                      **reference, "available": False}])
        self.assertEqual(catalog["initial"], [])
        self.assertEqual(catalog["records"], [])
        self.assertEqual(catalog["withdrawn"], [reference])
        self.assertEqual(session.lookup(first["operation"]), first)
        self.assertEqual(self.commit(session, head=2)["reason"], "record_withdrawn")
        store = MemoryStore(self.root, authorize=lambda ctx, cap, action, args, op: action == "read_retained")
        retained = store.read_retained(self.context, reference)
        self.assertEqual(retained.status, "known")
        self.assertEqual(retained.result["record"]["body"], self.record["body"])
        self.assertTrue(retained.result["withdrawn"])
        denied = MemoryStore(self.root, authorize=lambda *args: False).read_retained(self.context, reference)
        self.assertEqual(denied.status, "rejected")
        self.assertNotIn("read_retained", session.describe()[0]["commands"])

    def test_catalog_pages_share_one_head_and_include_withdrawn_revisions(self):
        session = self.session()
        first = self.commit(session)
        second = self.commit(session, head=1, adopt=False, initial="none",
                             record={**self.record, "body": "Another retained revision."})
        first_page = self.execute(session, "catalog", {"limit": 1})["result"]
        self.assertEqual(first_page["head"], 2)
        self.assertFalse(first_page["complete"])
        self.assertEqual(first_page["next_cursor"], 1)
        unbound = self.execute(session, "catalog", {"cursor": 1, "limit": 1})
        self.assertEqual(unbound["reason"], "invalid_cursor")
        second_page = self.execute(session, "catalog", {"expected_head": 2,
            "expected_source_epoch": first_page["source_epoch"], "cursor": 1, "limit": 1})["result"]
        self.assertTrue(second_page["complete"])
        self.assertIsNone(second_page["next_cursor"])
        self.assertCountEqual(first_page["records"] + second_page["records"],
                              [first["result"]["record"], second["result"]["record"]])
        self.execute(session, "commit", {"expected_head": 2, "withdraw": [first["result"]["record"]]}, uuid4().hex)
        stale = self.execute(session, "catalog", {"expected_head": 2, "cursor": 1, "limit": 1})
        self.assertEqual(stale["reason"], "stale_head")
        refreshed = self.execute(session, "catalog", {})["result"]
        self.assertEqual(refreshed["records"], [second["result"]["record"]])
        self.assertEqual(refreshed["withdrawn"], [first["result"]["record"]])

    def use_legacy_store(self, *, profile=None, record=None):
        self.root = self.root.parent / "legacy"
        return legacy_store(self.root, profile=profile or self.profile, context=self.context,
                            record=record or self.record, operation_id="f" * 32)

    def test_legacy_reads_and_original_replay_do_not_migrate_and_receipt_survives_upgrade(self):
        first = self.use_legacy_store()
        original_bytes = (self.root / "memories.sqlite").read_bytes()
        session = self.session()
        catalog = self.execute(session, "catalog", {})["result"]
        self.assertEqual(catalog["selection"], [{"mode": "current", "requirement": "required"}])
        self.assertEqual(self.execute(session, "read", first["result"]["record"])["reason"], "source_unavailable")
        self.assertEqual(catalog["records"], [])
        self.assertEqual(session.lookup(first["operation"]), first)
        self.assertEqual(self.commit(session, operation_id="f" * 32), first)
        self.assertEqual((self.root / "memories.sqlite").read_bytes(), original_bytes)
        self.allow_source()
        second = self.commit(session, head=1, record={**self.record, "body": "Explicitly adopted second revision."}, initial="none")
        self.assertEqual(second["status"], "known", second)
        self.assertEqual(self.execute(self.session(), "catalog", {})["result"]["initial"],
                         [{**second["result"]["record"], "requirement": "required"}])
        self.assertEqual(session.lookup(first["operation"]), first)
        self.assertEqual(self.commit(session, operation_id="f" * 32), first)
        self.assertEqual(self.execute(self.session(), "catalog", {})["result"]["head"], 2)

    def test_migration_and_new_commit_roll_back_together(self):
        first = self.use_legacy_store()
        original_bytes = (self.root / "memories.sqlite").read_bytes()
        events = []
        def interrupt(event):
            events.append(event)
            if event == "memory_before_commit":
                raise RuntimeError("Interrupted after migration and tentative mutation")
        changed = {**self.record, "body": "This new revision must not become visible."}
        unknown = self.commit(self.session(checkpoint=interrupt), head=1, record=changed)
        self.assertEqual(unknown["status"], "unknown")
        self.assertIn("memory_schema_migrated", events)
        self.assertEqual((self.root / "memories.sqlite").read_bytes(), original_bytes)
        self.assertEqual(self.session().lookup(first["operation"]), first)
        self.assertEqual(self.execute(self.session(), "catalog", {})["result"]["head"], 1)

    def test_rejected_stale_or_capacity_changes_do_not_migrate(self):
        self.use_legacy_store(profile=replace(self.profile, max_operations=1))
        original_bytes = (self.root / "memories.sqlite").read_bytes()
        self.assertEqual(self.commit(self.session())["reason"], "stale_head")
        self.assertEqual(self.commit(self.session(), head=1)["reason"], "memory_capacity_exhausted")
        self.assertEqual((self.root / "memories.sqlite").read_bytes(), original_bytes)

    def test_legacy_experience_selection_remains_exact_after_new_adoption(self):
        experience = {**self.record, "kind": "experience"}
        first = self.use_legacy_store(record=experience)
        self.allow_source()
        updated = self.commit(self.session(), head=1, record={**experience, "body": "Newly adopted experience."}, initial="none")
        self.assertEqual(updated["status"], "known", updated)
        catalog = self.execute(self.session(), "catalog", {})["result"]
        self.assertEqual(catalog["initial"], first["result"]["initial"])
        self.assertEqual(catalog["current"], first["result"]["current"])
        self.assertEqual(catalog["selection"], [{"mode": "exact", **first["result"]["record"], "requirement": "required"}])

    def test_store_rechecks_generation_authority_before_atomic_commit(self):
        first = self.commit(self.session())
        permitted = True
        store = MemoryStore(self.root, authorize=lambda *args: permitted,
                            checkpoint=lambda event: revoke() if event == "memory_before_commit" else None)
        def revoke():
            nonlocal permitted
            permitted = False
        # The outer capability grant stays valid; the trusted store binding is
        # independently fenced, as when Core observes a generation transition.
        session = Session(self.context, [MemoriesAdapter(self.context, store)], authorize=lambda *args: True)
        unknown = self.commit(session, head=1, record={**self.record, "body": "A stale generation cannot adopt this."})
        self.assertEqual(unknown["status"], "unknown")
        self.assertEqual(self.execute(self.session(), "catalog", {})["result"]["current"], first["result"]["record"])
        self.assertEqual(self.execute(self.session(), "catalog", {})["result"]["head"], 1)
        self.assertEqual(self.commit(session, head=1)["reason"], "not_authorized")

    def test_selection_rejects_duplicate_selectors_with_conflicting_requirements(self):
        self.commit(self.session())
        rejected = self.execute(self.session(), "commit", {"expected_head": 1,
            "selection": [{"mode": "current", "requirement": "required"},
                          {"mode": "current", "requirement": "optional"}]}, uuid4().hex)
        self.assertEqual(rejected["status"], "rejected", rejected)
        self.assertEqual(self.execute(self.session(), "catalog", {})["result"]["head"], 1)

    def test_empty_selection_and_current_are_explicit_while_withdrawn_revision_stays_withdrawn(self):
        session = self.session()
        first = self.commit(session)
        cleared = self.execute(session, "commit", {"expected_head": 1, "current": {}, "selection": [],
                               "withdraw": [first["result"]["record"]]}, uuid4().hex)
        self.assertEqual(cleared["status"], "known", cleared)
        replacement = self.commit(session, head=2, record={**self.record, "body": "A new independently adopted revision."})
        self.assertEqual(replacement["status"], "known", replacement)
        catalog = self.execute(self.session(), "catalog", {})["result"]
        self.assertEqual(catalog["current"], replacement["result"]["record"])
        self.assertEqual(catalog["withdrawn"], [first["result"]["record"]])
        self.assertEqual(session.lookup(first["operation"]), first)
        self.assertEqual(self.commit(session, operation_id=first["operation"]["operation_id"]), first)
        self.assertEqual(self.execute(session, "read", first["result"]["record"])["reason"], "record_unavailable")

    def test_withdrawn_revisions_still_consume_retention_capacity(self):
        limited_root = self.root.parent / "one-revision"
        MemoryStore.provision(limited_root, profile=replace(self.profile, max_records=1), scope=self.context.scope)
        self.root = limited_root
        session = self.session()
        first = self.commit(session)
        withdrawn = self.execute(session, "commit", {"expected_head": 1,
            "withdraw": [first["result"]["record"]]}, uuid4().hex)
        self.assertEqual(withdrawn["status"], "known", withdrawn)
        rejected = self.commit(session, head=2, record={**self.record, "body": "A second retained revision."})
        self.assertEqual(rejected["reason"], "memory_capacity_exhausted")
        catalog = self.execute(self.session(), "catalog", {})["result"]
        self.assertEqual(catalog["head"], 2)
        self.assertEqual(catalog["records"], [])
        self.assertEqual(catalog["withdrawn"], [first["result"]["record"]])

    def test_experience_selection_never_replaces_the_current_self_description(self):
        session = self.session()
        first = self.commit(session)
        experience = {**self.record, "record_id": "d" * 32, "kind": "experience",
                      "body": "An exact historical observation."}
        selected = self.commit(session, head=1, record=experience, adopt=True, initial="optional")
        self.assertEqual(selected["status"], "known", selected)
        catalog = self.execute(self.session(), "catalog", {})["result"]
        self.assertEqual(catalog["current"], first["result"]["record"])
        self.assertEqual(catalog["selection"], [{"mode": "exact", **selected["result"]["record"],
                                                "requirement": "optional"}])
        rejected = self.execute(session, "commit", {"expected_head": 2,
            "current": selected["result"]["record"]}, uuid4().hex)
        self.assertEqual(rejected["reason"], "current_requires_self_description")
        self.assertEqual(self.execute(session, "catalog", {})["result"]["head"], 2)

    def test_experience_convenience_selection_does_not_create_a_current_self_description(self):
        experience = {**self.record, "kind": "experience"}
        selected = self.commit(self.session(), record=experience)
        self.assertEqual(selected["status"], "known", selected)
        self.assertIsNone(selected["result"]["current"])
        self.assertEqual(selected["result"]["initial"],
                         [{**selected["result"]["record"], "requirement": "required"}])
