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

    def test_selected_memory_survives_reopen_and_history_expiry_in_a_new_activity(self):
        member = self.member()
        self.assertIsNone(self.core.memories)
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

    def test_ordinary_turn_does_not_add_synthetic_output_or_cumulative_token_limits(self):
        member = self.member()
        self.assertEqual(self.core.open_private(member, uuid4().hex)["status"], "known")
        def connect(request):
            value = self.choose("tools.connect", {"capability": "conversations"}, "connect-private-chat")(request)
            value["usage"] = {"input_tokens": self.core.profile["budgets"]["max_total_tokens"] + 1,
                              "output_tokens": 2}
            return value
        self.steps.extend((connect, self.final("The independent ordinary turn continued.")))
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Discover your authorized conversations.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(len(self.model_requests), 2)
        self.assertTrue(all(request.get("max_output_tokens") is None for request in self.model_requests))


if __name__ == "__main__":
    unittest.main()
