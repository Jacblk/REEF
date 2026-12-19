"""Mixed groups use the authenticated service and member capability interfaces."""

import threading
import time
import unittest
from uuid import uuid4
from unittest.mock import patch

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

    def test_only_structured_mentions_dispatch_including_member_authors(self):
        with CoreService(self.core) as service:
            # Members registered before open receive the one-time startup notice
            # on the next autonomy tick. That notice is not a mention dispatch.
            member, other = self.member(), self.member("Moss")
            group = self.create(service)
            for target in (member, other):
                self.join(service, group, target)
            plain = self.send(service, group,
                body="@Fern and @Moss are plain text", operation_id=uuid4().hex)
            self.assertEqual(plain["result"]["wakes"], [])
            self.steps.append(self.final("No reply required"))
            agent = self.capability(member, "send", {"conversation_id": group,
                "body": "A member chooses to contribute", "mentions": [other],
                "membership_id": self.capability(member, "group_read", {"conversation_id": group})["result"]["membership_id"]}, mutate=True)
            self.assertEqual(agent["status"], "known", agent)
            self.assertEqual([wake["member_id"] for wake in agent["result"]["wakes"]], [other])
            self.completed(service, agent["result"]["wakes"][0]["operation_id"])
            history = service.request("conversation_history", conversation_id=group, before=0, limit=32)
            self.assertEqual(history["result"]["messages"][-1]["author_id"], member)
            time.sleep(1.2)
        self.assertEqual(len(self.model_requests), 1)
        observed = str(self.model_requests[0]["input_items"])
        self.assertIn("A member chooses to contribute", observed)
        self.assertNotIn("one-time wake notice", observed)

    def test_receipt_pages_require_the_original_send_lookup_grant(self):
        from reef.capabilities import Session
        from reef.core._impl.chat import ConversationAdapter

        member = self.member()
        self.core.enable_conversations()
        group = self.capability(member, "group_create", {"title": "Local"}, mutate=True)["result"]
        sends = [uuid4().hex, uuid4().hex]
        for original in sends:
            outcome = self.capability(member, "send", {"conversation_id": group["conversation_id"],
                "membership_id": group["membership_id"], "body": "Private"}, mutate=True,
                operation_id=original)
            self.assertEqual(outcome["status"], "known", outcome)
        context = self.core.workspace(member, discover=False).context
        session = Session(context, [ConversationAdapter(context, self.core)],
                          authorize=lambda _, name, action, args, op: action != "lookup" or op != sends[0])
        for original, expected in zip(sends, ("rejected", "known")):
            result = session.execute("conversations", {"version": 1, "action": "receipt",
                "arguments": {"send_id": original, "cursor": ""}})
            self.assertEqual(result["status"], expected, result)
            if expected == "rejected":
                self.assertEqual(result["reason"], "not_authorized")

    def test_member_draft_requires_publish_and_directed_duplicates_issue_one_wake(self):
        with CoreService(self.core) as service:
            # Register after startup so independent startup notices cannot count as mentions.
            member, other = self.member(), self.member("Moss")
            group = self.create(service)
            for target in (member, other):
                self.join(service, group, target)
            membership = self.capability(member, "group_read", {"conversation_id": group})["result"]["membership_id"]
            previous = None
            for _ in range(4):
                args = {"conversation_id": group, "membership_id": membership, "body": "\u6d4b" * 3000,
                        "mentions": [other]}
                if previous:
                    args["previous_id"] = previous
                part = self.capability(member, "stage", args, mutate=True)
                self.assertEqual(part["status"], "known", part)
                previous = part["result"]["operation_id"]
            self.assertEqual(self.capability(other, "history", {"conversation_id": group})["result"]["messages"], [])
            self.assertFalse(self.model_requests)
            self.steps.append(self.final("No reply needed"))
            operation = uuid4().hex
            for _ in range(2):
                sent = self.capability(member, "publish", {"last_part_id": previous},
                                       operation_id=operation, mutate=True)
                self.assertEqual(sent["status"], "known", sent)
                self.assertEqual(len(sent["result"]["wakes"]), 1)
            self.completed(service, sent["result"]["wakes"][0]["operation_id"])
            details = self.capability(member, "receipt", {"send_id": operation})
            self.assertEqual(details["result"]["wake_count"], 1)
            self.assertEqual(self.capability(other, "receipt", {"send_id": operation})["status"], "unknown")
            item = self.capability(other, "history", {"conversation_id": group})["result"]["messages"][0]
            text = item["body"]
            while item.get("next_part") is not None:
                item = self.capability(other, "read", {"message_id": item["message_id"],
                                                       "part": item["next_part"]})["result"]
                text += item["body"]
            self.assertEqual(text, "\u6d4b" * 12000)
        self.assertEqual(len(self.model_requests), 1)

    def test_peer_chat_is_bilateral_forward_only_read_only_and_revocable(self):
        with CoreService(self.core) as service:
            # A startup invitation is independent of the two sends below.
            first, second = self.member(), self.member("Moss")
            self.create(service)
            opened = self.capability(first, "open_private", {"member_id": second}, mutate=True)
            self.assertEqual(opened["status"], "known", opened)
            chat = opened["result"]["conversation_id"]
            self.assertEqual(chat, self.capability(second, "open_private",
                {"member_id": first}, mutate=True)["result"]["conversation_id"])

            def share(who, decision):
                outcome = self.capability(who, "human_visibility",
                    {"conversation_id": chat, "decision": decision}, mutate=True)
                self.assertEqual(outcome["status"], "known", outcome)
                return outcome["result"]["human_visible"]

            def history():
                return service.request("conversation_history", conversation_id=chat, before=0, limit=32)

            def send(text):
                self.steps.append(self.final("Read privately"))
                op = uuid4().hex
                args = {"conversation_id": chat, "body": text}
                saved = self.capability(first, "send", args, mutate=True, operation_id=op)
                wake = saved["result"]["wake"]
                self.assertEqual(wake["member_id"], second)
                self.assertEqual(wake["state"], "admitted", saved)
                self.completed(service, wake["operation_id"])
                duplicate = self.capability(first, "send", args, mutate=True, operation_id=op)
                self.assertEqual(wake["operation_id"], duplicate["result"]["wake"]["operation_id"])
                self.assertEqual(service.request("conversation_lookup", operation_id=op)["status"], "unknown")

            self.assertFalse(share(first, "allow"))
            send("Private")
            self.assertEqual(history()["status"], "rejected")
            self.assertNotIn(chat, str(service.request("conversations", cursor="")))
            self.assertTrue(share(second, "allow"))
            send("Shared")
            self.assertEqual([item["body"] for item in history()["result"]["messages"]], ["Shared"])
            self.assertTrue(history()["result"]["read_only"])
            denied = service.request("conversation_send", conversation_id=chat, body="Forged", operation_id=uuid4().hex)
            self.assertEqual(denied["status"], "rejected")
            self.assertFalse(share(first, "withdraw"))
            noop = self.capability(first, "human_visibility",
                {"conversation_id": chat, "decision": "withdraw"}, mutate=True)
            self.assertEqual(noop["status"], "rejected")
            self.assertEqual(history()["status"], "rejected")
            self.assertFalse(share(second, "allow"))
            self.assertTrue(share(first, "allow"))
            self.assertEqual(history()["result"]["messages"], [])
            retained = self.capability(second, "history", {"conversation_id": chat})
            self.assertEqual([item["body"] for item in retained["result"]["messages"]], ["Private", "Shared"])
        self.assertEqual(len(self.model_requests), 2)

    def test_private_direct_wake_obeys_suspension(self):
        first, second = self.member(), self.member("Moss")
        self.core.enable_conversations()
        with CoreService(self.core) as service:
            chat = self.capability(first, "open_private", {"member_id": second}, mutate=True)["result"]["conversation_id"]
            for actor in (first, second):
                self.capability(actor, "human_visibility",
                                {"conversation_id": chat, "decision": "allow"}, mutate=True)
            control = service.request("lifecycle_control", action="suspend", member_id=second, reason="Hold",
                                      scope="member_execution", operation_id=uuid4().hex,
                                      expires_at_ns=time.time_ns() + 60 * 10**9)
            self.assertEqual(control["status"], "known", control)
            args = {"conversation_id": chat, "body": "Read later"}
            op = uuid4().hex
            self.assertTrue(self.core._decisions.blocks_admission(second))
            saved = self.capability(first, "send", args, mutate=True, operation_id=op)
            self.assertIsNone(self.core._resources.owner(second))
            self.assertEqual(saved["result"]["wake"]["state"], "refused", saved)
            self.assertEqual(self.capability(second, "history", {"conversation_id": chat})
                             ["result"]["messages"][0]["body"], args["body"])
            self.assertEqual(self.capability(first, "send", args, mutate=True,
                             operation_id=op)["result"]["wake"], saved["result"]["wake"])
        self.assertEqual(self.model_requests, [])

    def collaborate(self, member, action, *, operation_id=None, **arguments):
        session = self.core.workspace(member, discover=False)
        request = {"version": 1, "action": action, "arguments": arguments}
        if operation_id:
            request["operation_id"] = operation_id
        result = session.execute("collaboration", request)
        if operation_id and result["status"] == "known":
            self.assertTrue(session.operation_complete(result["operation"], result))
        return result

    def test_collaboration_is_independent_of_chat_and_accepts_original_terms_only(self):
        first, second = self.member(), self.member("Moss")
        self.core.enable_conversations()
        with CoreService(self.core) as service:
            op = uuid4().hex
            expiry = time.time_ns() + 3600 * 10**9
            terms = dict(member_id=second, terms="Check the tidal chart", expires_at_ns=expiry,
                         evidence_until_ns=expiry + 10**12, withdrawal_seconds=1800)
            unlisted = self.collaborate(first, "invite", operation_id=uuid4().hex, **terms)
            self.assertEqual(unlisted["reason"], "contact_unavailable")
            self.assertEqual(self.collaborate(second, "publish", decision="publish",
                                             operation_id=uuid4().hex)["status"], "known")
            issued = self.collaborate(first, "invite", operation_id=op, **terms)
            self.assertEqual(issued["status"], "known", issued)
            invitation = issued["result"]["invitation_id"]
            self.assertEqual(self.collaborate(first, "invite", operation_id=op, **terms)["result"], issued["result"])
            self.assertEqual(self.collaborate(first, "invite", operation_id=op,
                             **{**terms, "terms": "Changed"})["reason"], "operation_conflict")
            self.assertEqual(self.capability(second, "list", {})["result"]["conversations"], [])
            self.assertEqual(self.capability(second, "invitations", {})["result"]["invitations"], [])
            self.assertEqual(service.request("collaboration_status", invitation_id=invitation)["status"], "rejected")
            inbox = self.collaborate(second, "inbox")["result"]["invitations"]
            self.assertEqual([item["terms"] for item in inbox], [terms["terms"]])
            self.assertEqual(inbox[0]["state"], "pending")
            args = {"invitation_id": invitation, "terms_hash": inbox[0]["terms_hash"], "decision": "accept"}
            for actor, options in ((first, args), (second, {**args, "terms_hash": "0" * 64})):
                self.assertEqual(self.collaborate(actor, "decide", operation_id=uuid4().hex, **options)["status"], "rejected")
            accepted = self.collaborate(second, "decide", operation_id=uuid4().hex, **args)
            self.assertEqual(accepted["result"]["state"], "accepted")
            late = self.collaborate(first, "decide", operation_id=uuid4().hex, **{**args, "decision": "revoke"})
            self.assertEqual(late["status"], "rejected")
            self.assertEqual(self.collaborate(first, "status", invitation_id=invitation)["result"]["state"], "accepted")
            self.assertEqual(self.collaborate(second, "inbox")["result"]["invitations"], [])
            from reef.core._impl.recovery_sources import capture_sources
            with capture_sources(self.core) as sources:
                self.assertNotIn(terms["terms"], str(sources))
                self.assertEqual(sources["conversations"]["offers"][0]["state"], "accepted")
        self.assertEqual(self.model_requests, [])

    def test_service_offer_without_chat_can_be_declined_and_contact_closed(self):
        member = self.member()
        self.core.enable_conversations()
        with CoreService(self.core) as service:
            self.collaborate(member, "publish", operation_id=uuid4().hex, decision="publish")
            expiry = time.time_ns() + 3600 * 10**9
            terms = dict(member_id=member, terms="Read the chart", expires_at_ns=expiry,
                         evidence_until_ns=expiry, withdrawal_seconds=3600)
            sent = service.request("collaboration_invite", operation_id=uuid4().hex, **terms)
            self.assertEqual(sent["status"], "known", sent)
            item, = self.collaborate(member, "inbox")["result"]["invitations"]
            invitation = item["invitation_id"]
            self.assertEqual(service.request("conversations", cursor="")["result"]["conversations"], [])
            self.assertEqual(service.request("collaboration_inbox")["result"]["invitations"], [])
            self.assertEqual(self.collaborate(member, "decide", operation_id=uuid4().hex,
                decision="decline", terms_hash=item["terms_hash"], invitation_id=invitation)["status"], "known")
            status = service.request("collaboration_status", invitation_id=invitation)
            self.assertEqual(status["result"]["state"], "declined")
            with patch("shutil.disk_usage") as usage:
                usage.return_value.free = 1
                closed = self.collaborate(member, "contact", member_id=item["inviter_id"], decision="close",
                                          operation_id=uuid4().hex)
                self.assertEqual(closed["status"], "known", closed)
            refused = service.request("collaboration_invite", operation_id=uuid4().hex, **terms)
            self.assertEqual(refused["reason"], "contact_unavailable")
        self.assertEqual(self.model_requests, [])

    def test_member_tool_send_to_busy_account_is_retained_and_never_retried(self):
        self.core.enable_conversations()
        with CoreService(self.core) as service:
            # The sender and recipient must not have independent startup notices.
            first, second = self.member(), self.member("Moss")
            chat = self.capability(first, "open_private", {"member_id": second}, mutate=True)["result"]["conversation_id"]
            self.steps.extend((self.choose("tools.connect", {"capability": "conversations"}, "connect-chat"),
                self.choose("conversations.send", {"conversation_id": chat, "body": "Hold this"}, "peer-send"),
                self.final("Stored")))
            op = uuid4().hex
            service.request("run", member_id=first, operation_id=op, objective="Send one private message")
            completed = self.completed(service, op)
            self.assertEqual(completed["result"]["outcome"]["operation_state"], "completed", completed)
            item, = self.capability(second, "history", {"conversation_id": chat})["result"]["messages"]
            self.assertEqual(item["wake"]["reason"], "account_busy")
            self.assertEqual(item["body"], "Hold this")
            service.poll_autonomy()
            service.poll_startup_wakes()
            retained = self.capability(second, "history", {"conversation_id": chat})
            self.assertEqual(retained["result"]["messages"], [item])
        self.assertEqual(len(self.model_requests), 3)

    def test_shared_account_has_independent_per_target_wake_receipts(self):
        entered, release = threading.Event(), threading.Event()

        def controlled(request):
            self.assertIn("Discuss this together", str(request["input_items"]))
            entered.set()
            if not release.wait(5):
                raise AssertionError("Fixture group model was not released")
            return self.final("I choose not to send a group reply")

        self.steps.append(controlled)
        with CoreService(self.core) as service:
            member, other = self.member(), self.member("Moss")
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
        # Restart notices have their own operations. Let both finish and
        # verify that neither reopens the refused mention.
        reopened = self.reopen()
        self.consume_startup_steps = True
        self.steps.extend((self.final("Rest"), self.final("Rest")))
        with CoreService(reopened) as service:
            for _ in range(2):
                service.poll_startup_wakes()
                for target in (member, other):
                    notice = reopened.startup_wake(target)
                    if notice["state"] == "accepted":
                        self.completed(service, notice["operation_id"])
            for target in (member, other):
                notice = reopened.startup_wake(target)
                self.assertEqual(notice["state"], "completed", notice)
                self.assertNotIn(notice["operation_id"], {wake["operation_id"] for wake in wakes})
            after_restart = service.request("conversation_lookup", operation_id=operation)
            self.assertEqual(after_restart["result"]["wakes"], receipt["result"]["wakes"])
        self.assertEqual(len(self.model_requests), 3)
        for request in self.model_requests[1:]:
            self.assertIn("one-time wake notice", str(request["input_items"]))

    def test_no_allowance_is_terminal_even_after_allowance_recovers(self):
        from tests.core._resource_fixture import observe

        member = self.member()
        with CoreService(self.core) as service:
            group = self.create(service)
            self.join(service, group, member)
            from tests.core._resource_fixture import default_account_id
            self.core.observe_resources(default_account_id(self.core), {"source": "authorized_offline_fixture",
                "observed_at_ns": time.time_ns(), "valid_for_seconds": 3600,
                "authorization": "authorized", "availability": "restricted", "included_only": "verified"}, uuid4().hex)
            operation = uuid4().hex
            sent = self.send(service, group, body="Provider restricted",
                mentions=[member], operation_id=operation)
            self.assertEqual(sent["result"]["wakes"][0]["state"], "refused", sent)
            reason = sent["result"]["wakes"][0]["reason"]
            self.assertEqual(reason, "provider_restricted", sent)
            observe(self.core)
            repeated = self.send(service, group, body="Provider restricted",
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
