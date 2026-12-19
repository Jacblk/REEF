"""Ordinary context projection preserves selected memory and expires chat data."""

import json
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
            conversation_source=lambda member, identity, *, include_body=True: {
                **self.source, "expires_ns": self.message["accepted_ns"] + 7 * 86400 * 10 ** 9
            } if self.readable and member == self.context.principal and identity == self.source["source_id"] else None)
        self.projector = OrdinaryMemoryContext(core)
        self.call = SimpleNamespace(context=self.context, member_id=self.context.principal, generation=1,
            original_operation_id="9" * 32, turn_id="9" * 32, memory_wake_sources=("manual",),
            connection=SimpleNamespace(connection_id="reef-core"))

    def retain(self, head):
        return self.store.execute(self.context, "commit", {"expected_head": head,
            "record": {"record_id": uuid4().hex, "kind": "experience",
                       "body": "My independently selected lasting judgment.", "source": self.source},
            "adopt": True, "initial": "required"}, uuid4().hex)

    def test_unclassified_legacy_turn_cannot_skip_a_source_condition(self):
        result = self.store.execute(self.context, "commit", {"expected_head": 0,
            "selection": [{"mode": "current", "requirement": "optional", "require_on": ["mention"]}]}, uuid4().hex)
        self.assertEqual(result.status, "known", result)
        current = self.projector.prepare(self.call, self.session)["manifest"]
        self.assertEqual(current["required_unavailable"], [])
        self.call.memory_wake_sources = ()
        legacy = self.projector.prepare(self.call, self.session)["manifest"]
        self.assertEqual(legacy["required_unavailable"][0]["requirement"], "required")

    def test_pressure_uses_approved_cues_and_preserves_different_standings(self):
        self.readable = False
        self.call.memory_topics = ("project",)
        self.call.memory_input_bytes = 2500
        refs = []
        for head in range(6):
            result = self.store.execute(self.context, "commit", {"expected_head": head,
                "record": {"record_id": uuid4().hex, "kind": "judgment", "topics": ["project"],
                           "body": "Full details " + "a" * 3000, "influence": {"cue": f"View {head}"}},
                "adopt": head < 2}, uuid4().hex)
            self.assertEqual(result.status, "known", result)
            refs.append(result.result["record"])
        self.store.execute(self.context, "commit", {"expected_head": 6,
            "views": [{"reference": refs[0], "standing": "historical"}]}, uuid4().hex)
        prepared = self.projector.prepare(self.call, self.session)
        visible = [json.loads(item["content"]) for item in prepared["items"]]
        self.assertEqual({item["standing"] for item in visible},
                         {"adopted", "historical", "considering"})
        self.assertTrue(all(item["type"] == "member_memory_cue" for item in visible))
        self.assertIn("View 0", str(visible))
        self.assertNotIn("Full details", str(visible))
        manifest = {**prepared["manifest"], "purpose": "inference",
                    "dependencies": prepared["manifest"]["eligible_dependencies"]}
        payload = {"input_items": prepared["items"], "tools": []}
        self.assertTrue(self.projector.check(self.call, self.session, payload, manifest))
        self.store.execute(self.context, "commit", {"expected_head": 7,
            "views": [{"reference": refs[0], "standing": "adopted"}]}, uuid4().hex)
        self.assertFalse(self.projector.check(self.call, self.session, payload, manifest))
        fresh = self.projector.prepare_for_context(self.call, self.session, manifest["dependencies"])
        self.assertFalse(set(manifest["dependencies"]) <= set(fresh["manifest"]["eligible_dependencies"]))
        self.assertTrue(any(t.startswith("auto:guidance:") for t in
            set(manifest["dependencies"]) - set(fresh["manifest"]["eligible_dependencies"])))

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

    def test_only_selected_and_explicitly_read_revisions_enter_context(self):
        first = self.retain(0).result["record"]
        for head in range(1, 135):
            outcome = self.retain(head)
            self.assertEqual(outcome.status, "known", outcome)
        prepared = self.projector.prepare(self.call, self.session)
        self.assertEqual(len(prepared["manifest"]["records"]), 1)
        self.assertEqual(len(prepared["items"]), 2)
        result = self.session.execute("memories", {"version": 1, "action": "read", "arguments": first})
        deps = self.projector.dependencies(self.call, self.session,
            {"capability": "memories", "action": "read"}, first, result)
        fresh = self.projector.prepare_for_context(self.call, self.session, deps)
        self.assertLessEqual(set(deps), set(fresh["manifest"]["eligible_dependencies"]))
        self.assertEqual(len(fresh["items"]), 2)
        self.assertEqual(self.store.execute(self.context, "commit",
            {"expected_head": 135, "withdraw": [first]}, uuid4().hex).status, "known")
        changed = self.projector.prepare_for_context(self.call, self.session, deps)
        self.assertFalse(set(deps) <= set(changed["manifest"]["eligible_dependencies"]))

    def test_history_recounts_hidden_notes_before_reusing_an_older_disclosure(self):
        from reef.memories import RevisionKeys

        keys = self.store.keys = RevisionKeys(self.store.root.parent / "keys")
        event = self.retain(0).result["record"]
        for head in (1, 2):
            existing = set(keys.directory.iterdir())
            saved = self.store.execute(self.context, "commit", {"expected_head": head, "record": {
                "record_id": uuid4().hex, "kind": "recollection", "body": f"Revisited event {head}.",
                "influence": {"target": event}}}, uuid4().hex)
            self.assertEqual(saved.status, "known", saved)
            if head == 1:
                older, = set(keys.directory.iterdir()) - existing
        args = {**event, "history_limit": 1}
        read = {"version": 1, "action": "read", "arguments": args}
        result = self.session.execute("memories", read)
        history = result["result"]["history"]
        self.assertEqual((history["count"], len(history["recent"])), (2, 1))
        deps = self.projector.dependencies(self.call, self.session,
            {"capability": "memories", "action": "read"}, args, result)
        fresh = self.projector.prepare_for_context(self.call, self.session, deps)
        self.assertLessEqual(set(deps), set(fresh["manifest"]["eligible_dependencies"]))
        older.rename(self.store.root.parent / "unavailable")
        changed = self.session.execute("memories", read)["result"]["history"]
        self.assertEqual(changed, {**history, "count": 1})
        refreshed = self.projector.prepare_for_context(self.call, self.session, deps)
        self.assertFalse(set(deps) <= set(refreshed["manifest"]["eligible_dependencies"]))

    def test_automatic_recall_injects_cues_and_keeps_pinned_full_text(self):
        self.readable = False
        self.call.memory_topics = ("project",)
        pinned = self.store.execute(self.context, "commit", {"expected_head": 0, "record": {
            "record_id": uuid4().hex, "kind": "experience", "body": "Pinned full details stay verbatim.",
            "topics": ["project"]}, "adopt": True, "initial": "required"}, uuid4().hex)
        self.assertEqual(pinned.status, "known", pinned)
        recalled = self.store.execute(self.context, "commit", {"expected_head": 1, "record": {
            "record_id": uuid4().hex, "kind": "judgment", "topics": ["project"],
            "body": "Full details " + "b" * 3000, "influence": {"cue": "A compact project cue."}}}, uuid4().hex)
        self.assertEqual(recalled.status, "known", recalled)
        prepared = self.projector.prepare(self.call, self.session)
        visible = [json.loads(item["content"]) for item in prepared["items"]]
        self.assertEqual(visible[0]["type"], "member_memory")
        self.assertEqual(visible[0]["record"]["body"], "Pinned full details stay verbatim.")
        cue = next(item for item in visible if item.get("record", {}).get("revision")
                   == recalled.result["record"]["revision"])
        self.assertEqual(cue["type"], "member_memory_cue")
        self.assertEqual(cue["preview"], "A compact project cue.")
        self.assertEqual(cue["topics"], ["project"])
        self.assertEqual(cue["standing"], "considering")
        self.assertNotIn("Full details", str(visible))
        selected = next(item for item in prepared["manifest"]["selection"]
                        if item.get("revision") == recalled.result["record"]["revision"])
        self.assertTrue(any(token.startswith("record:") for token in selected["dependencies"]))
        self.assertTrue(any(token.startswith("sources:") for token in selected["dependencies"]))
        self.assertTrue(any(token.startswith("auto:guidance:") for token in selected["dependencies"]))
        read = self.session.execute("memories", {"version": 1, "action": "read",
                                                 "arguments": recalled.result["record"]})
        self.assertEqual(read["result"]["record"]["body"], "Full details " + "b" * 3000)

    def test_prepared_context_keeps_stable_prefix_order(self):
        self.call.memory_topics = ("piano",)
        identity = self.store.execute(self.context, "commit", {"expected_head": 0, "record": {
            "record_id": uuid4().hex, "kind": "self_description", "body": "I keep a quiet studio."},
            "adopt": True, "initial": "optional"}, uuid4().hex)
        self.assertEqual(identity.status, "known", identity)
        index = self.store.execute(self.context, "commit", {"expected_head": 1, "record": {
            "record_id": uuid4().hex, "kind": "working_index", "body": "Continue the piano notes.",
            "influence": {"focus": "Finish the piano exercise.", "next_step": "Play the scale."}},
            "adopt": True}, uuid4().hex)
        self.assertEqual(index.status, "known", index)
        pinned = self.store.execute(self.context, "commit", {"expected_head": 2, "record": {
            "record_id": uuid4().hex, "kind": "experience", "body": "Pinned practice note."},
            "adopt": True}, uuid4().hex)
        self.assertEqual(pinned.status, "known", pinned)
        selected = self.store.execute(self.context, "commit", {"expected_head": 3, "selection": [
            {"mode": "exact", "requirement": "optional", **index.result["record"]},
            {"mode": "exact", "requirement": "optional", **pinned.result["record"]},
            {"mode": "current", "requirement": "optional"}]}, uuid4().hex)
        self.assertEqual(selected.status, "known", selected)
        recalled = self.store.execute(self.context, "commit", {"expected_head": 4, "record": {
            "record_id": uuid4().hex, "kind": "experience", "body": "A piano invitation arrived.",
            "topics": ["piano"]}}, uuid4().hex)
        self.assertEqual(recalled.status, "known", recalled)
        prepared = self.projector.prepare(self.call, self.session)
        visible = [json.loads(item["content"]) for item in prepared["items"]]
        kinds = []
        for item in visible:
            if item.get("type") == "conversation_message":
                kinds.append("conversation")
            elif item.get("record", {}).get("kind") == "self_description" or item.get("mode") == "current":
                kinds.append("self_description")
            elif item.get("record", {}).get("kind") == "working_index":
                kinds.append("working_index")
            elif item.get("type") == "member_memory_cue":
                kinds.append("cue")
            elif item.get("type") == "member_memory":
                kinds.append("pinned")
        self.assertEqual(kinds, ["self_description", "working_index", "pinned", "cue", "conversation"])
        self.assertEqual(visible[1]["record"]["influence"]["focus"], "Finish the piano exercise.")
        self.assertEqual(visible[2]["record"]["body"], "Pinned practice note.")
        self.assertEqual(visible[3]["type"], "member_memory_cue")
        self.assertEqual(visible[3]["preview"], "A piano invitation arrived.")
        self.assertNotIn("body", visible[3]["record"])
        self.assertIn("A short lived conversation statement.", visible[4]["body"])

    def test_autonomous_wake_labels_self_and_other_conversation_continuity(self):
        own = {**self.message, "body": "I noted the piano invitation.",
               "author_id": self.context.principal}
        incoming = {**self.message, "body": "A short lived conversation statement.",
                    "author_id": "e" * 32,
                    "source_ref": {**self.source, "source_id": "conversation:" + "b" * 32 + ":" + "f" * 32}}
        self.projector.core.conversation_context = lambda member, turn: [own, incoming]
        self.projector.core.conversation_source = (
            lambda member, identity, *, include_body=True: {
                **(own["source_ref"] if identity == own["source_ref"]["source_id"] else incoming["source_ref"]),
                "expires_ns": self.message["accepted_ns"] + 7 * 86400 * 10 ** 9
            } if self.readable and member == self.context.principal
            and identity in {own["source_ref"]["source_id"], incoming["source_ref"]["source_id"]} else None)
        self.call.memory_wake_sources = ("startup",)
        prepared = self.projector.prepare(self.call, self.session)
        messages = [json.loads(item["content"]) for item in prepared["items"]
                    if json.loads(item["content"]).get("type") == "conversation_message"]
        self.assertEqual([(item["continuity"], item["body"]) for item in messages],
                         [("Self", "I noted the piano invitation."),
                          ("Other", "A short lived conversation statement.")])
        self.assertTrue(all(item["role"] == "user" for item in prepared["items"]
                            if "conversation_message" in item.get("content", "")))
        self.call.memory_wake_sources = ("manual",)
        manual = [json.loads(item["content"]) for item in self.projector.prepare(self.call, self.session)["items"]
                  if "conversation_message" in item.get("content", "")]
        self.assertTrue(all("continuity" not in item for item in manual))
        self.call.memory_wake_sources = ("startup",)
        identity = self.store.execute(self.context, "commit", {"expected_head": 0, "record": {
            "record_id": uuid4().hex, "kind": "self_description", "body": "I keep a quiet studio."},
            "adopt": True, "initial": "optional"}, uuid4().hex)
        self.assertEqual(identity.status, "known", identity)
        labeled = [json.loads(item["content"]) for item in self.projector.prepare(self.call, self.session)["items"]
                   if json.loads(item["content"]).get("record", {}).get("kind") == "self_description"
                   or json.loads(item["content"]).get("mode") == "current"]
        self.assertTrue(labeled)
        self.assertTrue(all(item.get("continuity") == "Self" for item in labeled))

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
