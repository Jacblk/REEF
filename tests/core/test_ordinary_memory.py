"""Ordinary context projection preserves selected memory and expires chat data."""

from pathlib import Path
from contextlib import nullcontext
from types import SimpleNamespace
import tempfile
import time
import unittest
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.memories import MemoriesAdapter, MemoryStore, OrdinaryMemoryProfile
from reef.core._impl.ordinary_memory import OrdinaryMemoryContext


class OrdinaryContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-ordinary-context-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name) / "memories"
        self.context = Context("a" * 32, "members:ordinary", str(uuid4()))
        MemoryStore.provision(root, scope=self.context.scope,
            profile=OrdinaryMemoryProfile(2 * 1024 ** 2, 8 * 1024 ** 2, 32 * 1024 ** 2, 0))
        self.store = MemoryStore(root, authorize=lambda *args: True, source_authority=lambda *args: True)
        self.session = Session(self.context, [MemoriesAdapter(self.context, self.store)], authorize=lambda *args: True)
        self.source = {"source_id": "conversation:" + "b" * 32 + ":" + "c" * 32,
                       "revision": "1", "content_sha256": "d" * 64}
        self.readable = True
        self.message = {"body": "A short lived conversation statement.", "source_ref": self.source,
                        "author_id": "e" * 32, "accepted_ns": time.time_ns()}
        recipient = {"connection_id": "reef-core", "revision": 1, "provider": "fixture",
                     "model": "fixture", "endpoint": "https://memory.invalid"}
        core = SimpleNamespace(memories=self.store, profile={"profile_id": "f" * 32},
            _current=lambda: None, memory_recipient=lambda _: recipient,
            conversation_admission=lambda member: nullcontext(),
            conversation_context=lambda member, turn: [self.message] if self.readable else [],
            conversation_source=lambda member, identity: {
                **self.source, "expires_ns": self.message["accepted_ns"] + 7 * 86400 * 10 ** 9
            } if self.readable and member == self.context.principal and identity == self.source["source_id"] else None)
        self.projector = OrdinaryMemoryContext(core)
        self.call = SimpleNamespace(context=self.context, member_id=self.context.principal, generation=1,
            turn_id="9" * 32, connection=SimpleNamespace(connection_id="reef-core"))

    def retain(self, head):
        return self.store.execute(self.context, "commit", {"expected_head": head,
            "record": {"record_id": uuid4().hex, "kind": "experience",
                       "body": "My independently selected lasting judgment.", "source": self.source},
            "adopt": True, "initial": "required"}, uuid4().hex)

    def test_expired_chat_invalidates_old_context_but_not_selected_memory(self):
        self.assertEqual(self.retain(0).status, "known")
        prepared = self.projector.prepare(self.call, self.session)
        chat_token = self.projector.chat_dependency(self.source)
        manifest = {**prepared["manifest"], "purpose": "inference",
                    "dependencies": prepared["manifest"]["eligible_dependencies"]}
        payload = {"input_items": prepared["items"], "tools": []}
        with self.projector.admission(self.call, self.session):
            self.assertTrue(self.projector.check(self.call, self.session, payload, manifest))
        self.readable = False
        fresh = self.projector.prepare_for_context(self.call, self.session, [chat_token])
        self.assertNotIn(chat_token, fresh["manifest"]["eligible_dependencies"])
        self.assertFalse(self.projector.check(self.call, self.session, payload, manifest))
        self.assertIn("independently selected lasting judgment", str(fresh["items"]))
        self.assertNotIn("short lived conversation", str(fresh["items"]))
        self.assertEqual(self.projector.transcript_deadline(self.call, self.session, [chat_token]), 0)

    def test_reading_chat_never_creates_memory_or_source_grants(self):
        self.projector.prepare(self.call, self.session)
        capacity = self.store.capacity(self.context).result
        self.assertEqual((capacity["member_records"], capacity["member_operations"], capacity["member_used_bytes"]), (0, 0, 0))
        self.assertIsNone(self.projector.transcript_deadline(self.call, self.session, []))

    def test_ordinary_catalog_larger_than_synthetic_limit_still_prepares_selection(self):
        for head in range(40):
            outcome = self.retain(head)
            self.assertEqual(outcome.status, "known", outcome)
        prepared = self.projector.prepare(self.call, self.session)
        self.assertEqual(len(prepared["manifest"]["records"]), 40)
        self.assertEqual(len(prepared["items"]), 2)

    def test_explicit_source_read_has_lineage_even_outside_current_chat_page(self):
        token = self.projector.chat_dependency(self.source)
        outcome = {"status": "known", "result": {**self.source, "body": self.message["body"]}}
        self.assertEqual(self.projector.dependencies(self.call, self.session,
            {"capability": "conversations", "action": "read"}, {}, outcome), [token])
        self.projector.core.conversation_context = lambda member, turn: []
        prepared = self.projector.prepare_for_context(self.call, self.session, [token])
        self.assertIn(token, prepared["manifest"]["eligible_dependencies"])
        self.assertEqual(prepared["items"], [])


if __name__ == "__main__":
    unittest.main()
