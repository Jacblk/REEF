"""Actual private-message sources enter ordinary member memory through Core."""

import json
import unittest
from uuid import uuid4

from reef.core import CoreService
from reef.core._impl.chat import store
from reef.memories import OrdinaryMemoryProfile, SyntheticMemoryProfile
from tests.core import test_runtime as fixtures


class OrdinaryChatMemoryTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)

    def source_message(self, member):
        self.steps.append(self.final("Read the message without implicitly retaining it."))
        with CoreService(self.core) as service:
            opened = service.request("conversation_open", member_id=member, operation_id=uuid4().hex)
            self.assertEqual(opened["status"], "known", opened)
            conversation = opened["result"]["conversation_id"]
            saved = service.request("conversation_send", conversation_id=conversation,
                body="The human supplied an example that is short term history.", operation_id=uuid4().hex)
            self.assertEqual(saved["status"], "known", saved)
        message = store(self.core).source(member, saved["result"]["message_id"])
        self.assertEqual(message["status"], "known", message)
        return conversation, message["result"]

    @staticmethod
    def memory(session, action, arguments, operation_id=None):
        command = {"version": 1, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id
        return session.execute("memories", command)

    def retain(self, member, message):
        return self.memory(self.core.workspace(member, discover=False), "commit", {
            "expected_head": 0, "record": {"record_id": uuid4().hex, "kind": "experience",
                "body": "I selected the practice of checking an example before generalizing.",
                "source": message["source_ref"]}, "adopt": True, "initial": "required"}, uuid4().hex)

    def test_optional_memory_yields_to_final_tools_and_keeps_member_cue(self):
        self.core.configure_request("reef-core", max_request_bytes=6400)
        for initial in ("optional", "required"):
            member = self.member(initial, start=False)
            session = self.core.workspace(member, discover=False)
            saved = self.memory(session, "commit", {"expected_head": 0, "record": {
                "record_id": uuid4().hex, "kind": "judgment", "body": "A" * 3500,
                "influence": {"cue": "A brief reminder."}}, "adopt": True, "initial": initial}, uuid4().hex)
            self.assertEqual(saved["status"], "known", saved)
            self.steps.append(self.final("Done."))
            response = self.core.brain(member, "run", operation_id=uuid4().hex,
                                       objective="An apple", wait_seconds=10)
            if initial == "optional":
                self.assertEqual(response["result"]["operation_state"], "completed", response)
                items = str(self.model_requests[0]["input_items"])
                self.assertIn("A brief reminder.", items)
                self.assertNotIn("A" * 3500, items)
            else:
                self.assertEqual(response["result"]["brain"]["reason"], "required_memory_overflow")
            self.assertEqual(len(self.model_requests), 1)

    def test_member_can_pin_an_exact_cue_without_waiving_required_full_entries(self):
        self.core.configure_request("reef-core", max_request_bytes=6400)
        member = self.member(start=False)
        session = self.core.workspace(member, discover=False)
        saved = self.memory(session, "commit", {"expected_head": 0, "record": {
            "record_id": uuid4().hex, "kind": "judgment", "body": "A" * 3500,
            "influence": {"cue": "Chosen short version 747."}}, "adopt": True}, uuid4().hex)
        reference = saved["result"]["record"]
        pin = {"mode": "exact", "requirement": "required", "presentation": "cue", **reference}
        selected = self.memory(session, "commit", {"expected_head": 1, "selection": [pin]}, uuid4().hex)
        self.assertEqual(selected["status"], "known", selected)
        self.steps.append(self.final("Use the chosen reminder."))
        result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Think.")
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        items = str(self.model_requests[-1]["input_items"])
        self.assertIn("Chosen short version 747.", items)
        self.assertNotIn("A" * 3500, items)
        session = self.core.workspace(member, discover=False)
        self.assertEqual(self.memory(session, "read", reference)["result"]["record"]["body"], "A" * 3500)
        denied = self.memory(session, "commit", {"expected_head": 2, "withdraw": [reference]}, uuid4().hex)
        self.assertEqual(denied["status"], "known", denied)
        result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Continue.")
        self.assertEqual(result["result"]["brain"]["reason"], "required_memory_unavailable")
        self.assertEqual(len(self.model_requests), 1)

    def test_optional_topic_memory_yields_to_compaction_capacity(self):
        from reef.brains import ContextCompactionPolicy

        self.core.configure_compaction(policy=ContextCompactionPolicy(context_window_tokens=1900))
        member = self.member(start=False)
        saved = self.memory(self.core.workspace(member, discover=False), "commit", {"expected_head": 0,
            "record": {"record_id": uuid4().hex, "kind": "judgment", "body": "A" * 3500,
                       "topics": ["apple"]}, "adopt": True}, uuid4().hex)
        self.assertEqual(saved["status"], "known", saved)
        self.steps.append(self.final("Done."))
        response = self.core.brain(member, "run", operation_id=uuid4().hex,
                                   objective="An apple", wait_seconds=10)
        self.assertEqual(response["result"]["operation_state"], "completed", response)
        self.assertEqual(len(self.model_requests), 1)
        self.assertNotIn("A" * 3500, str(self.model_requests[0]["input_items"]))

    def test_member_can_keep_a_personal_experience_before_chat_or_guest_start(self):
        member = self.member(start=False)
        session = self.core.workspace(member, discover=False)
        self.assertEqual(self.memory(session, "catalog", {})["result"]["records"], [])
        result = self.memory(session, "commit", {"expected_head": 0, "record": {
            "record_id": uuid4().hex, "kind": "experience", "body": "My first composition."},
            "adopt": True, "initial": "required"}, uuid4().hex)
        self.assertEqual(result["status"], "known", result)
        self.core = self.reopen()
        self.steps.append(self.final("I remember."))
        turn = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Reflect on your progress.", wait_seconds=10)
        self.assertEqual(turn["result"]["operation_state"], "completed", turn)
        self.assertIn("My first composition.", str(self.model_requests[-1]["input_items"]))
        self.assertEqual(self.channels, [])
        review = self.memory(self.core.workspace(member, discover=False), "review_forgetting",
                             {"reference": result["result"]["record"]})
        self.assertEqual(review["result"]["dependencies"]["turn_count"], 1)

    def test_new_activity_sees_neither_finished_private_work_nor_another_members_chat(self):
        member, other = self.member(start=False), self.member("Moss", start=False)
        self.steps.append(self.final("Independent working note 847."))
        turn = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Think of a temporary note.", wait_seconds=10)
        self.assertEqual(turn["result"]["operation_state"], "completed", turn)
        _, other_message = self.source_message(other)
        self.assertEqual(self.core.open_private(member, uuid4().hex)["status"], "known")
        self.core = self.reopen()
        self.steps.append(self.final("Continuing."))
        next_turn = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Continue your work.", wait_seconds=10)
        self.assertEqual(next_turn["result"]["operation_state"], "completed", next_turn)
        context = str(self.model_requests[-1]["input_items"])
        self.assertNotIn("Independent working note 847.", context)
        self.assertNotIn(other_message["body"], context)

        self.steps.append(self.final("Independent activity after my own chat."))
        own = self.core.brain(other, "run", operation_id=uuid4().hex,
            objective="A separate activity.", wait_seconds=10)
        self.assertEqual(own["result"]["operation_state"], "completed", own)
        context = str(self.model_requests[-1]["input_items"])
        self.assertNotIn(other_message["body"], context)
        self.assertNotIn("Read the message without implicitly retaining it.", context)

    def test_selected_memory_survives_reopen_and_history_expiry_in_a_new_activity(self):
        member = self.member()
        self.assertIsInstance(self.core.memories.profile, OrdinaryMemoryProfile)
        conversation, message = self.source_message(member)
        self.assertIsInstance(self.core.memories.profile, OrdinaryMemoryProfile)
        session = self.core.workspace(member, discover=False)
        self.assertEqual(self.memory(session, "catalog", {})["result"]["records"], [])
        retained = self.retain(member, message)
        self.assertEqual(retained["status"], "known", retained)
        self.core = self.reopen()
        store(self.core).clock = lambda: message["expires_ns"]
        self.assertIsNone(self.core.conversation_source(member, message["source_id"]))
        self.assertEqual(store(self.core).history(store(self.core).human_id, conversation)["result"]["messages"], [])
        read = self.memory(self.core.workspace(member, discover=False), "read", retained["result"]["record"])
        self.assertEqual(read["status"], "known", read)
        self.steps.append(self.final("The selected judgment is available independently of old chat history."))
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Use your selected lasting memory in this independent activity.", wait_seconds=10)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        inputs = json.dumps(self.model_requests[-1]["input_items"])
        self.assertIn("checking an example before generalizing", inputs)
        self.assertNotIn(message["body"], inputs)
        self.assertIsNone(self.model_requests[-1].get("max_output_tokens"))
        resources = self.core.resource_snapshot(member)
        self.assertEqual(resources["lasting_memory"]["state"], "available")
        self.assertGreater(resources["lasting_memory"]["used_bytes"], 0)

    def test_other_member_cannot_read_source_or_retain_it_as_its_own(self):
        member, other = self.member(), self.member("Moss")
        _, message = self.source_message(member)
        retained = self.retain(member, message)
        self.assertEqual(retained["status"], "known", retained)
        foreign = self.core.workspace(other, discover=False)
        self.assertIsNone(self.core.conversation_source(other, message["source_id"]))
        self.assertEqual(self.memory(foreign, "read", retained["result"]["record"])["status"], "rejected")
        attempted = self.retain(other, message)
        self.assertEqual(attempted["reason"], "source_unavailable", attempted)

    def test_withdrawal_stops_use_without_releasing_retained_storage(self):
        member = self.member()
        _, message = self.source_message(member)
        retained = self.retain(member, message)
        self.assertEqual(retained["status"], "known", retained)
        before = self.core.resource_snapshot(member)["lasting_memory"]["used_bytes"]
        session = self.core.workspace(member, discover=False)
        result = self.memory(session, "commit", {"expected_head": 1,
            "withdraw": [retained["result"]["record"]], "selection": []}, uuid4().hex)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(self.memory(session, "read", retained["result"]["record"])["status"], "rejected")
        self.assertGreater(self.core.resource_snapshot(member)["lasting_memory"]["used_bytes"], before)

    def test_opening_ordinary_chat_does_not_convert_a_synthetic_profile(self):
        fixtures.CoreRuntimeTests.enable_memories(self)
        member = self.member(start=False)
        with self.assertRaisesRegex(ValueError, "synthetic"):
            self.core.open_private(member, uuid4().hex)
        self.assertIsInstance(self.core.memories.profile, SyntheticMemoryProfile)
        self.assertNotIn("ordinary_memory", self.core.profile)

    def test_verified_migration_preserves_versions_and_fences_the_old_session(self):
        member = self.member(start=False)
        session = self.core.workspace(member, discover=False)
        op = uuid4().hex
        saved = self.memory(session, "commit", {"expected_head": 0, "record": {
            "record_id": uuid4().hex, "kind": "experience", "body": "Before migration."}}, op)
        self.assertEqual(saved["status"], "known", saved)
        before = self.core.memories.profile
        target = self.folder / "new-memory"
        with self.assertRaises(ValueError):
            self.core.migrate_memory(target, max_member_bytes=1024, max_bytes=1024)
        self.assertFalse(target.exists())
        self.core.migrate_memory(target, max_member_bytes=before.max_member_bytes + 8192,
                                 max_bytes=before.max_bytes + 16384)
        self.assertEqual(self.memory(session, "commit", {"expected_head": 1, "selection": []},
                                     uuid4().hex)["status"], "rejected")
        self.core = self.reopen()
        self.assertEqual(self.core.memories.root, target)
        current = self.core.workspace(member, discover=False)
        self.assertEqual(current.lookup(saved["operation"]), saved)
        result = self.memory(current, "read", saved["result"]["record"])
        self.assertEqual(result["result"]["record"]["body"], "Before migration.")
        capacity = self.memory(current, "capacity", {})["result"]
        self.assertEqual(capacity["member_ceiling_bytes"], before.max_member_bytes + 8192)

    def test_member_growth_uses_only_uncommitted_space_and_honors_retained_pressure(self):
        member = self.member(start=False)
        before = self.core.memories.profile
        target = self.folder / "expanded-memory"
        self.core.migrate_memory(target, max_member_bytes=before.max_member_bytes,
            max_bytes=before.max_member_bytes * self.core.profile["max_members"] + 131072)
        session = self.core.workspace(member, discover=False)
        args = {"expected_head": 0, "additional_bytes": 32768}
        op = uuid4().hex
        grant = self.memory(session, "commit", args, op)
        self.assertEqual(grant["status"], "known", grant)
        self.assertEqual(self.memory(session, "commit", args, op), grant)
        denied = self.memory(session, "commit", {"expected_head": 1,
            "additional_bytes": 131072}, uuid4().hex)
        self.assertEqual(denied["status"], "rejected", denied)
        view = self.memory(session, "capacity", {})["result"]
        self.assertEqual(view["member_ceiling_bytes"], before.max_member_bytes + 32768)
        self.assertEqual(self.core.configure_retained_storage(1024, 0, uuid4().hex)["status"], "known")
        failed = self.memory(session, "commit", {"expected_head": 1, "record": {
            "record_id": uuid4().hex, "kind": "experience", "body": "No room."}}, uuid4().hex)
        self.assertEqual(failed["status"], "rejected", failed)
        self.assertEqual(self.memory(session, "catalog", {})["result"]["head"], 1)

    def test_conditional_requirement_applies_to_private_wake_but_allows_manual_work(self):
        member = self.member(start=False)
        session = self.core.workspace(member, discover=False)
        selector = {"mode": "current", "requirement": "optional", "require_on": ["private"]}
        for invalid in ([], ["typo"], ["private", "private"], "manual", [{}]):
            change = {"expected_head": 0, "selection": [{**selector, "require_on": invalid}]}
            self.assertEqual(self.memory(session, "commit", change, uuid4().hex)["status"], "rejected")
        request = {"expected_head": 0, "selection": [selector]}
        self.assertEqual(self.memory(self.core.memory_maintenance(member),
                                    "commit", request, uuid4().hex)["status"], "rejected")
        selected = self.memory(session, "commit", request, uuid4().hex)
        self.assertEqual(selected["status"], "known", selected)
        self.core = self.reopen()
        self.steps.append(self.final("Take a break."))
        result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Private message received.")
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        with CoreService(self.core) as service:
            chat = service.request("conversation_open", member_id=member,
                                   operation_id=uuid4().hex)["result"]["conversation_id"]
            sent = service.request("conversation_send", conversation_id=chat, body="Manual task.",
                                   operation_id=uuid4().hex)
            self.assertEqual(sent["status"], "known", sent)
        self.assertEqual(len(self.model_requests), 1)
        brain = self.core.brain(member, "read")["result"]["brain"]
        self.assertEqual(brain["reason"], "required_memory_unavailable", brain)

    def test_private_and_group_recall_use_the_directed_message_topic(self):
        for group in (False, True):
            with self.subTest(group=group):
                member = self.member(start=False)
                session = self.core.workspace(member, discover=False)
                for head, topic in enumerate(("piano", "conversation")):
                    reply = self.memory(session, "commit", {"expected_head": head, "record": {
                        "record_id": uuid4().hex, "kind": "experience", "body": "Note about " + topic,
                        "topics": [topic]}}, uuid4().hex)
                    self.assertEqual(reply["status"], "known")
                self.steps.append(self.final("Read the question."))
                with CoreService(self.core) as service:
                    args = {}
                    if group:
                        created = service.request("group_create", title="Music", operation_id=uuid4().hex)["result"]
                        chat = created["conversation_id"]
                        invite = service.request("group_manage", conversation_id=chat, command="invite",
                                                 member_id=member, operation_id=uuid4().hex)["result"]
                        answer = session.execute("conversations", {"version": 1, "action": "invitation_respond",
                            "arguments": {"invitation_id": invite["invitation_id"], "decision": "accept"},
                            "operation_id": uuid4().hex})
                        self.assertEqual(answer["status"], "known")
                        args.update(membership_id=created["membership_id"], mentions=[member])
                    else:
                        chat = service.request("conversation_open", member_id=member,
                                               operation_id=uuid4().hex)["result"]["conversation_id"]
                    saved = service.request("conversation_send", conversation_id=chat,
                        body="Practice piano.", operation_id=uuid4().hex, **args)
                    self.assertEqual(saved["status"], "known")
                inputs = str(self.model_requests[-1]["input_items"])
                self.assertIn("Practice piano.", inputs)
                self.assertIn("Note about piano", inputs)
                self.assertNotIn("Note about conversation", inputs)

    def test_association_uses_distinct_events_and_honors_sealing(self):
        member = self.member(start=False)
        session = self.core.workspace(member, discover=False)
        events = [uuid4().hex for _ in range(3)]
        refs = []
        for head, event in enumerate([events[0], events[0], events[1], events[2]]):
            record = {"record_id": uuid4().hex, "event_id": event, "kind": "experience",
                      "body": f"Original melody {head}", "topics": ["piano"]}
            if head == 3:
                record["possible_repeat_of"] = events[1]
            result = self.memory(session, "commit", {"expected_head": head, "record": record}, uuid4().hex)
            self.assertEqual(result["status"], "known", result)
            refs.append(result["result"]["record"])
        def recall():
            return self.memory(session, "recall", {"topic": "Piano"})["result"]
        found = recall()
        self.assertEqual((found["minimum_events"], found["uncertain_events"]), (2, 1))
        self.assertEqual(len(found["records"]), 4)
        self.assertEqual(recall(), found)
        self.assertEqual(self.memory(session, "commit", {"expected_head": 4,
            "seal": [refs[0]]}, uuid4().hex)["status"], "known")
        self.assertNotIn(refs[0], recall()["records"])
        self.assertNotIn(refs[0], self.memory(session, "catalog", {})["result"]["records"])
        self.assertEqual(self.memory(session, "read", refs[0])["status"], "rejected")
        self.steps.append(self.final("I can decide whether to play."))
        self.core.brain(member, "run", operation_id=uuid4().hex, objective="Practice piano.", wait_seconds=10)
        inputs = str(self.model_requests[-1]["input_items"])
        self.assertIn("Original melody", inputs)
        self.assertNotIn("Original melody 0", inputs)
        session = self.core.workspace(member, discover=False)
        self.assertEqual(self.memory(session, "commit", {"expected_head": 5,
            "unseal": [refs[0]]}, uuid4().hex)["status"], "known")
        self.assertIn(refs[0], recall()["records"])

    def test_new_activity_receives_views_with_standing_and_scoped_habits(self):
        member = self.member(start=False)
        session = self.core.workspace(member, discover=False)
        def save(head, kind, text, **fields):
            result = self.memory(session, "commit", {"expected_head": head,
                "record": {"record_id": uuid4().hex, "kind": kind, "body": text,
                           "topics": ["delivery"], **fields}}, uuid4().hex)
            self.assertEqual(result["status"], "known", result)
            return result["result"]["record"]
        old = save(0, "judgment", "Decline.")
        fresh = save(1, "preference", "Allow a fallback.")
        save(2, "habit", "Ask the team first.", influence={"scope": ["team"]})
        save(3, "habit", "Check one day early.")
        changed = self.memory(session, "commit", {"expected_head": 4,
            "views": [{"reference": old, "standing": "adopted"}]}, uuid4().hex)
        self.assertEqual(changed["status"], "known", changed)
        changed = self.memory(session, "commit", {"expected_head": 5,
            "views": [{"reference": old, "standing": "historical"},
                      {"reference": fresh, "standing": "adopted",
                       "reason": {"body": "I valued the warning.", "certainty": "possible"}}]}, uuid4().hex)
        self.assertEqual(changed["status"], "known", changed)
        self.core = self.reopen()
        self.steps.append(self.final("I will decide for this project."))
        turn = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Consider solo delivery.", wait_seconds=10)
        self.assertEqual(turn["result"]["operation_state"], "completed", turn)
        items = [json.loads(item["content"]) for item in self.model_requests[-1]["input_items"]
                 if "member_memory" in item.get("content", "")]
        self.assertEqual({item["preview"]: item["standing"] for item in items},
            {"Allow a fallback.": "adopted", "Decline.": "historical", "Check one day early.": "considering"})
        self.assertTrue(all(item["type"] == "member_memory_cue" for item in items))
        self.assertNotIn("valued the warning", str(items))
        self.assertFalse(self.channels)
        self.assertEqual(self.memory(self.core.memory_maintenance(member), "commit", {"expected_head": 6,
            "views": [{"reference": old, "standing": "adopted"}]}, uuid4().hex)["status"], "rejected")

    def test_member_tool_choice_changes_later_recall_without_changing_endorsement(self):
        member = self.member(start=False)
        session = self.core.workspace(member, discover=False)
        refs = []
        for head, body in enumerate(("Write freely.", "Outline first.")):
            outcome = self.memory(session, "commit", {"expected_head": head,
                "record": {"kind": "habit", "record_id": uuid4().hex, "topics": ["writing"], "body": body},
                "adopt": head == 1}, uuid4().hex)
            self.assertEqual(outcome["status"], "known", outcome)
            refs.append(outcome["result"]["record"])
        change = {"record_id": uuid4().hex, "kind": "choice", "event_id": uuid4().hex,
                  "body": "I tried free writing.", "influence": {"target": refs[1],
                  "outcome": "departed", "alternative": refs[0], "situation": ["solo"]}}
        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect"),
            self.choose("memories.commit", {"expected_head": 2, "record": change}, "record-choice"),
            self.final("Saved my own choice.")))
        run = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Record what happened this morning.", wait_seconds=10)
        self.assertEqual(run["result"]["operation_state"], "completed", run)
        self.core = self.reopen()
        for situation, first in (("solo", "Write freely."), ("team", "Outline first.")):
            self.steps.append(self.final("I can choose either routine."))
            run = self.core.brain(member, "run", operation_id=uuid4().hex,
                objective=f"Consider {situation} writing.", wait_seconds=10)
            self.assertEqual(run["result"]["operation_state"], "completed", run)
            memories = [json.loads(item["content"]) for item in self.model_requests[-1]["input_items"]
                        if "member_memory" in item.get("content", "")]
            self.assertEqual(memories[0]["preview"], first)
            self.assertEqual({m["preview"]: m["standing"] for m in memories},
                             {"Outline first.": "adopted", "Write freely.": "considering"})
            self.assertNotIn("I tried free writing.", str(memories))
            self.assertEqual(sum(m.get("guidance", {}).get("followed", 0) for m in memories),
                             int(situation == "solo"))
        self.assertEqual(self.channels, [])

    def test_ordinary_turn_does_not_add_synthetic_output_or_cumulative_token_limits(self):
        member = self.member()
        self.assertEqual(self.core.open_private(member, uuid4().hex)["status"], "known")
        def connect(request):
            value = self.choose("tools.connect", {"capability": "conversations"}, "connect-private-chat")(request)
            value["usage"] = {"input_tokens": 10000001, "output_tokens": 2}
            return value
        self.steps.extend((connect, self.final("The independent ordinary turn continued.")))
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Discover your authorized conversations.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(len(self.model_requests), 2)
        self.assertTrue(all(request.get("max_output_tokens") is None for request in self.model_requests))


if __name__ == "__main__":
    unittest.main()
