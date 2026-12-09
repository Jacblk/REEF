"""Mixed groups use the authenticated service and member capability interfaces."""

import threading
import time
import unittest
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_runtime as fixtures


class GroupChatTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)

    def capability(self, member, action, arguments, *, mutate=False, operation_id=None):
        session = self.core.workspace(member, discover=False)
        command = {"version": 1, "action": action, "arguments": arguments}
        if mutate:
            command["operation_id"] = operation_id or uuid4().hex
        result = session.execute("conversations", command)
        if mutate and result["status"] == "known":
            self.assertTrue(session.operation_complete(result["operation"], result), result)
        return result

    def create(self, service):
        result = service.request("group_create", title="Working group", operation_id=uuid4().hex)
        self.assertEqual(result["status"], "known", result)
        return result["result"]["conversation_id"]

    def send(self, service, group, **arguments):
        membership = service.request("group_read", conversation_id=group)["result"]["membership_id"]
        return service.request("conversation_send", conversation_id=group,
                               membership_id=membership, **arguments)

    def invite(self, service, group, member):
        result = service.request("group_manage", conversation_id=group, command="invite",
                                 member_id=member, operation_id=uuid4().hex)
        self.assertEqual(result["status"], "known", result)
        return result["result"]["invitation_id"]

    def join(self, service, group, member):
        invitation = self.invite(service, group, member)
        result = self.capability(member, "invitation_respond",
            {"invitation_id": invitation, "decision": "accept"}, mutate=True)
        self.assertEqual(result["status"], "known", result)
        return result

    def completed(self, service, operation_id):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = service.request("lookup", operation_id=operation_id)
            if (result.get("result") or {}).get("state") in {"settled", "refused", "unknown"}:
                return result
            time.sleep(.01)
        self.fail("Original group activity did not finish")

    def test_invitation_acceptance_starts_visibility_without_model_calls(self):
        from tools.reef_desktop import conversation_history_view

        member, other = self.member(), self.member("Moss")
        with CoreService(self.core) as service:
            group = self.create(service)
            before = self.send(service, group,
                body="Before the invitation", operation_id=uuid4().hex)
            invitation = self.invite(service, group, member)
            self.assertEqual(self.capability(member, "history", {"conversation_id": group})["status"], "rejected")
            foreign = self.capability(other, "invitation_respond",
                {"invitation_id": invitation, "decision": "accept"}, mutate=True)
            self.assertEqual(foreign["status"], "rejected", foreign)
            incoming = self.capability(member, "invitations", {})
            self.assertEqual(incoming["result"]["invitations"][0]["invitation_id"], invitation)
            self.assertEqual(incoming["result"]["invitations"][0]["payload_retention_seconds"], 604800)
            self.assertEqual(incoming["result"]["invitations"][0]["receipt_minimum_seconds"], 2592000)
            accepted = self.capability(member, "invitation_respond",
                {"invitation_id": invitation, "decision": "accept"}, mutate=True)
            self.assertEqual(accepted["status"], "known", accepted)
            after = self.send(service, group,
                body="After acceptance", operation_id=uuid4().hex)
            page = self.capability(member, "history", {"conversation_id": group})
            self.assertEqual([m["message_id"] for m in page["result"]["messages"]], [after["result"]["message_id"]])
            self.assertEqual(self.capability(member, "read", {"message_id": before["result"]["message_id"]})["status"], "rejected")
            human_page = service.request("conversation_history", conversation_id=group, before=0, limit=32)
            projected = conversation_history_view(human_page, group)
            self.assertEqual(projected["next_cursor"], 0)
            self.assertEqual(len(projected["messages"]), 2)
        self.assertEqual(self.model_requests, [])

    def test_member_can_create_a_group_without_the_human_and_invite_them(self):
        member = self.member()
        self.core.enable_conversations()
        directory = self.capability(member, "directory", {})
        self.assertEqual(directory["status"], "known", directory)
        self.assertIn(member, [item["member_id"] for item in directory["result"]["members"]])
        self.assertNotIn("Private member note", str(directory))
        created = self.capability(member, "group_create", {"title": "Agent initiative"}, mutate=True)
        self.assertEqual(created["status"], "known", created)
        group = created["result"]["conversation_id"]
        with CoreService(self.core) as service:
            human = service.request("conversations", cursor="")["result"]["human_id"]
            self.assertEqual(service.request("group_read", conversation_id=group)["status"], "rejected")
            invited = self.capability(member, "group_manage",
                {"conversation_id": group, "command": "invite", "member_id": human}, mutate=True)
            self.assertEqual(invited["status"], "known", invited)
            pending = service.request("invitations", cursor="")["result"]["invitations"]
            self.assertEqual(pending[0]["invitation_id"], invited["result"]["invitation_id"])
            accepted = service.request("invitation_respond", invitation_id=pending[0]["invitation_id"],
                decision="accept", operation_id=uuid4().hex)
            self.assertEqual(accepted["status"], "known", accepted)
            observed = service.request("group_read", conversation_id=group)
            self.assertEqual(observed["result"]["role"], "member")
            denied = service.request("group_manage", conversation_id=group, command="close", operation_id=uuid4().hex)
            self.assertEqual(denied["status"], "rejected", denied)
        self.assertEqual(self.model_requests, [])

    def test_plain_text_and_agent_mentions_do_not_dispatch(self):
        member, other = self.member(), self.member("Moss")
        with CoreService(self.core) as service:
            group = self.create(service)
            for target in (member, other):
                self.join(service, group, target)
            plain = self.send(service, group,
                body="@Fern and @Moss are plain text", operation_id=uuid4().hex)
            self.assertEqual(plain["result"]["wakes"], [])
            agent = self.capability(member, "send", {"conversation_id": group,
                "body": "A member chooses to contribute", "mentions": [other],
                "membership_id": self.capability(member, "group_read", {"conversation_id": group})["result"]["membership_id"]}, mutate=True)
            self.assertEqual(agent["status"], "known", agent)
            self.assertFalse(any(wake["state"] == "pending" for wake in agent["result"]["wakes"]))
            history = service.request("conversation_history", conversation_id=group, before=0, limit=32)
            self.assertEqual(history["result"]["messages"][-1]["author_id"], member)
        self.assertEqual(self.model_requests, [])

    def test_shared_account_has_independent_per_target_wake_receipts(self):
        member, other = self.member(), self.member("Moss")
        entered, release = threading.Event(), threading.Event()

        def controlled(request):
            self.assertIn("Discuss this together", str(request["input_items"]))
            entered.set()
            if not release.wait(5):
                raise AssertionError("Fixture group model was not released")
            return self.final("I choose not to send a group reply")

        self.steps.append(controlled)
        with CoreService(self.core) as service:
            group = self.create(service)
            for target in (member, other):
                self.join(service, group, target)
            operation = uuid4().hex
            try:
                sent = self.send(service, group,
                    body="Discuss this together", mentions=[member, other], operation_id=operation)
                self.assertEqual(sent["status"], "known", sent)
                self.assertTrue(sent["result"]["saved"], sent)
                self.assertTrue(entered.wait(3))
                wakes = sent["result"]["wakes"]
                self.assertEqual(len({wake["operation_id"] for wake in wakes}), 2)
                admitted = [wake for wake in wakes if wake["state"] == "admitted"]
                refused = [wake for wake in wakes if wake["reason"] == "account_busy"]
                self.assertEqual(len(admitted), 1, sent)
                self.assertEqual(len(refused), 1, sent)
                self.assertEqual(len(sent["result"]["retention"]), 3)
                duplicate = self.send(service, group,
                    body="Discuss this together", mentions=[member, other], operation_id=operation)
                self.assertEqual(duplicate["result"]["wakes"], wakes)
            finally:
                release.set()
            self.completed(service, admitted[0]["operation_id"])
            receipt = service.request("conversation_lookup", operation_id=operation)
            refused_after = next(wake for wake in receipt["result"]["wakes"] if wake["member_id"] == refused[0]["member_id"])
            self.assertEqual(refused_after["reason"], "account_busy")
            history = service.request("conversation_history", conversation_id=group, before=0, limit=32)
            self.assertEqual(len(history["result"]["messages"]), 1)
        self.assertEqual(len(self.model_requests), 1)
        with CoreService(self.reopen()) as service:
            receipt = service.request("conversation_lookup", operation_id=operation)
            self.assertEqual(next(w for w in receipt["result"]["wakes"] if w["member_id"] == refused[0]["member_id"])["reason"], "account_busy")
        self.assertEqual(len(self.model_requests), 1)

    def test_no_allowance_is_terminal_even_after_allowance_recovers(self):
        from tests.core._resource_fixture import observe

        member = self.member()
        with CoreService(self.core) as service:
            group = self.create(service)
            self.join(service, group, member)
            from tests.core._resource_fixture import default_account_id
            self.core.observe_resources(default_account_id(self.core), {"source": "authorized_offline_fixture",
                "observed_at_ns": time.time_ns(), "valid_for_seconds": 3600,
                "authorization": "authorized", "availability": "limited", "included_only": "verified",
                "experiment": {"configured_fraction": .15, "enforcement": "verified", "measured_fraction": .01}}, uuid4().hex)
            operation = uuid4().hex
            sent = self.send(service, group, body="No allowance",
                mentions=[member], operation_id=operation)
            self.assertEqual(sent["result"]["wakes"][0]["state"], "refused", sent)
            reason = sent["result"]["wakes"][0]["reason"]
            self.assertEqual(reason, "no_allowance", sent)
            observe(self.core)
            repeated = self.send(service, group, body="No allowance",
                mentions=[member], operation_id=operation)
            self.assertEqual(repeated["result"]["wakes"][0]["reason"], reason)
        self.assertEqual(self.model_requests, [])

    def test_service_rejects_spoofed_authors_and_malformed_group_targets(self):
        member = self.member()
        with CoreService(self.core) as service:
            group = self.create(service)
            self.join(service, group, member)
            invalid = [
                ("conversation_send", {"conversation_id": group, "body": "Spoof", "author_id": member}),
                ("conversation_send", {"conversation_id": group, "body": "Duplicate", "mentions": [member, member]}),
                ("conversation_send", {"conversation_id": group, "body": "Forged", "mentions": [{"member_id": member}]}),
                ("group_manage", {"conversation_id": group, "command": "leave", "member_id": member}),
                ("group_manage", {"conversation_id": group, "command": "transfer"}),
                ("invitation_respond", {"invitation_id": uuid4().hex, "decision": True}),
            ]
            for action, arguments in invalid:
                with self.subTest(action=action, arguments=arguments):
                    result = service.request(action, **arguments, operation_id=uuid4().hex)
                    self.assertEqual(result["reason"], "invalid_service_request", result)
        self.assertEqual(self.model_requests, [])

    def test_rejoining_rejects_a_send_composed_under_the_previous_membership(self):
        member = self.member()
        with CoreService(self.core) as service:
            group = self.create(service)
            self.join(service, group, member)
            old = self.capability(member, "group_read", {"conversation_id": group})["result"]["membership_id"]
            removed = service.request("group_manage", conversation_id=group, command="remove",
                member_id=member, operation_id=uuid4().hex)
            self.assertEqual(removed["status"], "known", removed)
            self.join(service, group, member)
            stale = self.capability(member, "send", {"conversation_id": group,
                "body": "A draft from a departed membership", "membership_id": old}, mutate=True)
            self.assertEqual(stale["reason"], "membership_conflict", stale)
            fresh = self.capability(member, "group_read", {"conversation_id": group})["result"]["membership_id"]
            self.assertNotEqual(old, fresh)
            sent = self.capability(member, "send", {"conversation_id": group,
                "body": "A new contribution after rejoining", "membership_id": fresh}, mutate=True)
            self.assertEqual(sent["status"], "known", sent)
            page = service.request("conversation_history", conversation_id=group, before=0, limit=32)
            self.assertEqual([item["body"] for item in page["result"]["messages"]], ["A new contribution after rejoining"])
        self.assertEqual(self.model_requests, [])

    def test_closing_group_prevents_next_tool_dispatch_of_an_existing_wake(self):
        member = self.member()
        entered, release = threading.Event(), threading.Event()
        with CoreService(self.core) as service:
            group = self.create(service)
            self.join(service, group, member)
            membership = self.capability(member, "group_read", {"conversation_id": group})["result"]["membership_id"]

            def controlled(request):
                entered.set()
                if not release.wait(5):
                    raise AssertionError("Fixture group model was not released")
                return self.choose("conversations.send", {"conversation_id": group,
                    "membership_id": membership, "body": "This late reply must not be published"}, "late-group-send")(request)

            self.steps.extend((self.choose("tools.connect", {"capability": "conversations"}, "connect-group"), controlled))
            try:
                sent = self.send(service, group, body="Consider this before closure", mentions=[member], operation_id=uuid4().hex)
                self.assertEqual(sent["status"], "known", sent)
                self.assertTrue(entered.wait(3))
                closed = service.request("group_manage", conversation_id=group, command="close", operation_id=uuid4().hex)
                self.assertEqual(closed["status"], "known", closed)
            finally:
                release.set()
            completed = self.completed(service, sent["result"]["wakes"][0]["operation_id"])
            self.assertEqual(completed["result"]["outcome"]["operation_state"], "held", completed)
            history = service.request("conversation_history", conversation_id=group, before=0, limit=32)
            self.assertEqual([item["body"] for item in history["result"]["messages"]], ["Consider this before closure"])
            readable = self.capability(member, "read", {"message_id": sent["result"]["message_id"]})
            self.assertEqual(readable["status"], "known", readable)
        self.assertEqual(len(self.model_requests), 2)


if __name__ == "__main__":
    unittest.main()
