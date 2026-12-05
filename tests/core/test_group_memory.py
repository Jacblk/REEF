"""Group membership controls raw sources without revoking retained judgments."""

import json
import unittest
from uuid import uuid4

from reef.core._impl.chat import store
from tests.core import test_runtime as fixtures


class GroupMemoryTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)

    def known(self, outcome):
        self.assertEqual(outcome["status"], "known", outcome)
        return outcome["result"]

    def join(self, conversation, member):
        conversations = store(self.core)
        invited = self.known(conversations.manage_group(conversations.human_id,
            conversation, "invite", uuid4().hex, member_id=member))
        return self.known(conversations.respond_invitation(member,
            invited["invitation_id"], "accept", uuid4().hex))

    def memory(self, member, action, arguments, operation_id=None):
        command = {"version": 1, "action": action, "arguments": arguments}
        if operation_id is not None:
            command["operation_id"] = operation_id
        return self.core.workspace(member, discover=False).execute("memories", command)

    def retain(self, member, source, *, head=0):
        return self.memory(member, "commit", {"expected_head": head,
            "record": {"record_id": uuid4().hex, "kind": "experience",
                "body": "I retained the practice of checking evidence before generalizing.",
                "source": source["source_ref"]}, "adopt": True,
            "initial": "required"}, uuid4().hex)

    def test_rejoining_does_not_restore_raw_sources_but_selected_memory_survives(self):
        member = self.member()
        conversation = self.known(self.core.create_group("Observations", uuid4().hex))["conversation_id"]
        first_join = self.join(conversation, member)
        conversations = store(self.core)
        human_membership = self.known(conversations.group(conversations.human_id,
            conversation))["membership_id"]
        saved = self.known(conversations.send(conversations.human_id, conversation,
            "A transient group example that must not survive through raw context.", uuid4().hex,
            membership_id=human_membership))
        source = self.known(conversations.source(member, saved["message_id"]))
        retained = self.known(self.retain(member, source))

        self.known(conversations.manage_group(conversations.human_id, conversation,
            "remove", uuid4().hex, member_id=member))
        self.assertIsNone(self.core.conversation_source(member, source["source_id"]))
        self.assertEqual(self.retain(member, source, head=1)["reason"], "source_unavailable")
        self.known(self.memory(member, "read", retained["record"]))

        second_join = self.join(conversation, member)
        self.assertNotEqual(first_join["membership_id"], second_join["membership_id"])
        self.assertEqual(self.known(conversations.history(member, conversation))["messages"], [])
        self.assertIsNone(self.core.conversation_source(member, source["source_id"]))
        self.assertEqual(self.retain(member, source, head=1)["reason"], "source_unavailable")
        self.known(conversations.source(conversations.human_id, saved["message_id"]))

        self.core = self.reopen()
        self.known(self.memory(member, "read", retained["record"]))
        self.assertIsNone(self.core.conversation_source(member, source["source_id"]))
        self.steps.append(self.final("The independently retained judgment remains available."))
        result = self.core.brain(member, "run", operation_id=uuid4().hex,
            objective="Consider your selected lasting memory.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        inputs = json.dumps(self.model_requests[-1]["input_items"])
        self.assertIn("checking evidence before generalizing", inputs)
        self.assertNotIn(source["body"], inputs)

    def test_an_invitation_does_not_grant_pre_join_sources_or_another_members_memory(self):
        owner, invitee = self.member(), self.member("Moss")
        self.core.enable_conversations()
        workspace = self.core.workspace(owner, discover=False)
        created = self.known(workspace.execute("conversations", {"version": 1,
            "action": "group_create", "arguments": {"title": "Agent observations"},
            "operation_id": uuid4().hex}))
        conversation = created["conversation_id"]
        conversations = store(self.core)
        sent = self.known(workspace.execute("conversations", {"version": 1,
            "action": "send", "arguments": {"conversation_id": conversation,
                "body": "A statement shared before the invitation was accepted.",
                "membership_id": created["membership_id"]}, "operation_id": uuid4().hex}))
        source = self.known(conversations.source(owner, sent["message_id"]))
        retained = self.known(self.retain(owner, source))
        self.assertEqual(conversations.group(conversations.human_id, conversation)["status"], "rejected")
        self.assertEqual(conversations.source(conversations.human_id, sent["message_id"])["status"], "rejected")

        invitation = self.known(workspace.execute("conversations", {"version": 1,
            "action": "group_manage", "arguments": {"conversation_id": conversation,
                "command": "invite", "member_id": invitee}, "operation_id": uuid4().hex}))
        self.assertIsNone(self.core.conversation_source(invitee, source["source_id"]))
        self.assertEqual(self.retain(invitee, source)["reason"], "source_unavailable")
        self.assertEqual(self.memory(invitee, "read", retained["record"])["status"], "rejected")
        self.known(self.core.workspace(invitee, discover=False).execute("conversations", {
            "version": 1, "action": "invitation_respond", "arguments": {
                "invitation_id": invitation["invitation_id"], "decision": "accept"},
            "operation_id": uuid4().hex}))
        self.assertEqual(self.known(conversations.history(invitee, conversation))["messages"], [])
        self.assertIsNone(self.core.conversation_source(invitee, source["source_id"]))
        self.assertEqual(self.retain(invitee, source)["reason"], "source_unavailable")
        later = self.known(conversations.send(owner, conversation,
            "A new source shared after joining.", uuid4().hex,
            membership_id=created["membership_id"]))
        visible = self.known(conversations.source(invitee, later["message_id"]))
        self.known(self.retain(invitee, visible))
        self.assertEqual(self.memory(invitee, "read", retained["record"])["status"], "rejected")


if __name__ == "__main__":
    unittest.main()
