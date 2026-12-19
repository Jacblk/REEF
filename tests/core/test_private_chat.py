"""Private messages cross the same authenticated service seam as the desktop."""

from contextlib import closing
import json
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_runtime as fixtures


class PrivateChatTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)

    def completed(self, service, operation_id):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            result = service.request("lookup", operation_id=operation_id)
            if (result.get("result") or {}).get("state") in {"settled", "unknown", "refused"}:
                return result
            time.sleep(.01)
        self.fail("Activity did not finish")

    def test_opening_reuses_member_identity_without_dispatch(self):
        member = self.member(start=False)
        with CoreService(self.core) as service:
            first = service.request("conversation_open", member_id=member, operation_id=uuid4().hex)
            self.assertEqual(first["status"], "known", first)
            again = service.request("conversation_open", member_id=member, operation_id=uuid4().hex)
            self.assertEqual(first["result"]["conversation_id"], again["result"]["conversation_id"])
            page = service.request("conversations", cursor="")
            self.assertEqual(len(page["result"]["conversations"]), 1)
            history = service.request("conversation_history",
                conversation_id=first["result"]["conversation_id"], before=0, limit=32)
            self.assertEqual(history["result"]["messages"], [])
            self.assertEqual(self.model_requests, [])

    def test_first_chat_on_a_legacy_profile_never_rewrites_the_delegation(self):
        member = self.member(start=False)
        path = self.root / "core.json"
        profile = json.loads(path.read_text("ascii"))
        profile["chat_enabled"] = False
        path.write_text(json.dumps(profile), encoding="ascii")
        before = path.read_bytes()
        reopened = self.reopen()
        session = reopened.workspace(member, discover=False)
        page = session.execute("conversations", {"version": 1, "action": "list", "arguments": {}})
        self.assertEqual(page["result"]["conversations"], [], page)
        result = reopened.open_private(member, uuid4().hex)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(path.read_bytes(), before)
        page = session.execute("conversations", {"version": 1, "action": "list", "arguments": {}})
        self.assertEqual(page["result"]["conversations"][0]["conversation_id"], result["result"]["conversation_id"])
        self.assertNotIn("ordinary_memory_pending", reopened.profile)

    def test_service_storage_floor_prevents_new_chat_without_disabling_existing_lookups(self):
        member = self.member(start=False)
        original = uuid4().hex
        with CoreService(self.core, pressure_storage_mb=320) as service:
            first = service.request("conversation_open", member_id=member, operation_id=original)
            self.assertEqual(first["status"], "known", first)
            with patch("shutil.disk_usage") as usage:
                usage.return_value.total = 4096 << 20
                usage.return_value.free = 300 << 20
                refused = service.request("group_create", title="Later", operation_id=uuid4().hex)
                self.assertEqual(refused["status"], "rejected", refused)
                self.assertEqual(refused["reason"], "history_physical_capacity_unavailable")
                status = service.request("resources")["result"]["history"]["physical"]
                self.assertEqual(status["host_reserve_bytes"], 320 << 20)
                self.assertGreater(status["other_control_bytes"], 0)
                self.assertTrue(status["alert"] and status["admission_closed"])
                old = service.request("conversation_open", member_id=member, operation_id=original)
                self.assertEqual(old["result"]["conversation_id"], first["result"]["conversation_id"])
            resumed = service.request("group_create", title="Later", operation_id=uuid4().hex)
            self.assertEqual(resumed["status"], "known", resumed)
        self.assertFalse(self.model_requests)

    def test_chat_measures_its_own_filesystem_and_pauses_if_journal_supply_is_unknown(self):
        member = self.member(start=False)
        with CoreService(self.core) as service:
            opened = service.request("conversation_open", member_id=member, operation_id=uuid4().hex)
            self.assertEqual(opened["status"], "known", opened)
            from reef.core._impl.chat import store
            conversations = store(self.core)
            with patch("shutil.disk_usage") as usage:
                usage.return_value.free = 300 << 20
                self.assertEqual(conversations.disk_free(), 300 << 20)
                usage.assert_any_call(conversations.path.parent)
            with patch("reef.brains.ReefAgentBackend.journal_commitments", return_value=None):
                refused = service.request("group_create", title="New group", operation_id=uuid4().hex)
                self.assertEqual(refused["reason"], "conversation_storage_unmeasured")
                self.assertEqual(conversations.lookup(conversations.human_id,
                    opened["result"]["operation_id"])["status"], "known")

    def test_chat_checks_briefly_busy_journals_and_refuses_unmeasured_storage(self):
        with CoreService(self.core) as service:
            for path in (self.root / "harness" / "harness.sqlite", self.root / "brains" / "brains.sqlite"):
                with self.subTest(journal=path.name), closing(sqlite3.connect(
                        path.as_uri() + "?mode=rw", uri=True, check_same_thread=False)) as writer:
                    writer.execute("BEGIN EXCLUSIVE")
                    blocked = service.request("group_create", title="Blocked", operation_id=uuid4().hex)
                    self.assertEqual(blocked["status"], "rejected", blocked)
                    self.assertEqual(blocked["reason"], "conversation_storage_unmeasured")

                    # A short exclusive commit may finish while Core measures supply.
                    operation = uuid4().hex
                    release = threading.Timer(.01, writer.rollback)
                    release.start()
                    try:
                        saved = service.request("group_create", title="Available", operation_id=operation)
                    finally:
                        release.join()
                    self.assertEqual(saved["status"], "known", saved)
                    original = service.request("conversation_lookup", operation_id=operation)
                    self.assertEqual(original["result"]["conversation_id"], saved["result"]["conversation_id"])
        self.assertFalse(self.model_requests)

    def test_backlog_ticks_and_chat_requests_do_not_rescan_all_transcripts(self):
        member = self.member(start=False)
        self.core.open_private(member, uuid4().hex)
        with CoreService(self.core) as service, patch.object(self.core, "maintain_conversations",
                wraps=self.core.maintain_conversations) as sweep:
            for _ in range(3):
                self.assertEqual(service.request("conversations", cursor="")["status"], "known")
                service._maintain_chat(transcripts=False)
            self.assertEqual(sweep.call_count, 0)
            service._maintain_chat(transcripts=True)
            self.assertEqual(sweep.call_count, 1)

    def test_message_is_saved_once_and_busy_wakes_never_reactivate(self):
        entered, release = threading.Event(), threading.Event()

        def controlled(request):
            self.assertIn("a private question", str(request["input_items"]))
            entered.set()
            if not release.wait(5):
                raise AssertionError("Fixture model was not released")
            return self.final("I choose not to send a chat response")

        self.steps.append(controlled)
        with CoreService(self.core) as service:
            # A member who already exists at open receives a one-time startup
            # notice on the next autonomy tick. Register after open so that
            # notice cannot be counted as a second wake for this message.
            member = self.member()
            opened = service.request("conversation_open", member_id=member, operation_id=uuid4().hex)
            conversation = opened["result"]["conversation_id"]
            operation = uuid4().hex
            try:
                first = service.request("conversation_send", conversation_id=conversation,
                    body="a private question", operation_id=operation)
                self.assertEqual(first["status"], "known", first)
                self.assertTrue(first["result"]["saved"], first)
                self.assertEqual(first["result"]["wake"]["state"], "admitted", first)
                self.assertTrue(entered.wait(3), "The saved message did not reach the original wake")
                duplicate = service.request("conversation_send", conversation_id=conversation,
                    body="a private question", operation_id=operation)
                self.assertEqual(first["result"]["message_id"], duplicate["result"]["message_id"])
                blocked_op = uuid4().hex
                blocked = service.request("conversation_send", conversation_id=conversation,
                    body="a later question", operation_id=blocked_op)
                self.assertEqual(blocked["status"], "known", blocked)
                self.assertTrue(blocked["result"]["saved"], blocked)
                self.assertEqual(blocked["result"]["wake"]["reason"], "member_busy", blocked)
                page = service.request("conversation_history", conversation_id=conversation, before=0, limit=32)
                by_body = {row["body"]: row for row in page["result"]["messages"]}
                self.assertEqual(by_body["a private question"]["wake"]["activity_state"], "running")
                wake = by_body["a later question"]["wake"]
                self.assertEqual((wake["state"], wake["reason"]), ("refused", "member_busy"))
            finally:
                release.set()
            chat_wake = first["result"]["wake"]["operation_id"]
            self.assertEqual(self.completed(service, chat_wake)["result"]["state"], "settled")
            blocked = service.request("conversation_lookup", operation_id=blocked_op)
            self.assertEqual(blocked["result"]["wake"]["state"], "refused", blocked)
            again = service.request("conversation_send", conversation_id=conversation,
                body="a later question", operation_id=blocked_op)
            self.assertEqual(again["result"]["wake"]["reason"], "member_busy", again)
            messages = service.request("conversation_history", conversation_id=conversation, before=0, limit=32)
            self.assertEqual(len(messages["result"]["messages"]), 2)
            # The idle autonomy tick must not replay the refused wake.
            time.sleep(1.2)
        self.assertEqual(len(self.model_requests), 1)
        self.assertIn("a private question", str(self.model_requests[0]["input_items"]))
        self.assertNotIn("one-time wake notice", str(self.model_requests))

        # The restarted service owes the original startup notice. Finish that
        # notice on its own operation and keep the refused chat wake refused.
        reopened = self.reopen()
        self.consume_startup_steps = True
        self.steps.append(self.final("Rest"))
        with CoreService(reopened) as service:
            service.poll_startup_wakes()
            notice = reopened.startup_wake(member)
            self.assertNotEqual(notice["operation_id"], chat_wake)
            if notice["state"] == "accepted":
                self.completed(service, notice["operation_id"])
            self.assertEqual(reopened.startup_wake(member)["state"], "completed")
            self.assertEqual(service.request("conversation_lookup", operation_id=blocked_op)["result"]["wake"]["reason"], "member_busy")
            page = service.request("conversation_history", conversation_id=conversation, before=0, limit=32)
            by_body = {row["body"]: row for row in page["result"]["messages"]}
            self.assertEqual(by_body["a private question"]["wake"]["activity_state"], "completed")
            self.assertEqual(by_body["a later question"]["wake"]["reason"], "member_busy")
        self.assertEqual(len(self.model_requests), 2)
        self.assertIn("one-time wake notice", str(self.model_requests[1]["input_items"]))
        self.assertNotIn("a later question", str(self.model_requests[1]["input_items"]))

    def test_no_allowance_keeps_message_and_recovery_never_replays_wake(self):
        from tests.core._resource_fixture import observe
        member = self.member()
        with CoreService(self.core) as service:
            conversation = service.request("conversation_open", member_id=member,
                operation_id=uuid4().hex)["result"]["conversation_id"]
            from tests.core._resource_fixture import default_account_id
            self.core.observe_resources(default_account_id(self.core), {"source": "authorized_offline_fixture",
                "observed_at_ns": time.time_ns(), "valid_for_seconds": 3600,
                "authorization": "authorized", "availability": "restricted", "included_only": "verified"}, uuid4().hex)
            operation = uuid4().hex
            sent = service.request("conversation_send", conversation_id=conversation,
                body="Retain this even when the provider restricts the account.", operation_id=operation)
            self.assertTrue(sent["result"]["saved"])
            self.assertEqual(sent["result"]["wake"]["state"], "refused", sent)
            reason = sent["result"]["wake"]["reason"]
            self.assertEqual(reason, "provider_restricted", sent)
            observe(self.core)
            repeated = service.request("conversation_send", conversation_id=conversation,
                body="Retain this even when the provider restricts the account.", operation_id=operation)
            self.assertEqual(repeated["result"]["wake"]["reason"], reason)
            self.assertEqual(len(service.request("conversation_history", conversation_id=conversation,
                before=0, limit=32)["result"]["messages"]), 1)
        self.assertEqual(self.model_requests, [])

    def test_first_chat_and_direct_wakes_are_independent_of_an_unrelated_subscription(self):
        from tests.core._resource_fixture import default_account_id

        self.core.register_local("loopback", model="local-model")
        self.core.register_deepseek("api-route")
        self.core.model_access("api-route").set_key("reef-test-api-key-value")
        with (
            patch("reef.brains._impl.chat_tools_model.ChatToolsModel.step",
                  return_value=self.final("Local response")) as local_step,
            patch("reef.brains._impl.deepseek_responses.DeepSeekResponsesModel.step",
                  return_value=self.final("API response")) as remote_step,
            CoreService(self.core) as service,
        ):
            # Neither recipient should have a separate service-start decision in flight.
            local = self.member("Local", start=False, bind_account=False)
            remote = self.member("Remote", start=False, bind_account=False)
            self.core.bind_model(local, "loopback")
            self.core.bind_model(remote, "api-route")
            limited = self.core.observe_resources(default_account_id(self.core), {"source": "authorized_offline_fixture",
                "observed_at_ns": time.time_ns(), "valid_for_seconds": 3600,
                "authorization": "authorized", "availability": "limited", "included_only": "verified"}, uuid4().hex)
            self.assertEqual(limited["status"], "known", limited)

            for member, step in ((local, local_step), (remote, remote_step)):
                opened = service.request("conversation_open", member_id=member, operation_id=uuid4().hex)
                self.assertEqual(opened["status"], "known", opened)
                arguments = dict(conversation_id=opened["result"]["conversation_id"],
                                 body="A private question", operation_id=uuid4().hex)
                service.poll_startup_wakes()
                sent = service.request("conversation_send", **arguments)
                self.assertEqual(sent["status"], "known", sent)
                self.assertTrue(sent["result"]["saved"], sent)
                wake_id = sent["result"]["wake"]["operation_id"]
                original = self.completed(service, wake_id)
                self.assertEqual(original["result"]["state"], "settled", original)
                self.assertEqual(original["result"]["outcome"]["operation_state"], "completed", original)
                repeated = service.request("conversation_send", **arguments)
                self.assertEqual(repeated["result"]["wake"]["operation_id"], wake_id, repeated)
                step.assert_called_once()
        self.assertEqual(local_step.call_count + remote_step.call_count, 2)
        self.assertFalse(self.model_requests)
        self.assertFalse(self.driver.launches)

    def test_shared_account_busy_refuses_other_member_without_replaying(self):
        first, second = self.member(), self.member("Second")
        entered, release = threading.Event(), threading.Event()

        def active(request):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Fixture model was not released")
            return self.final("First finished")

        with CoreService(self.core) as service:
            chats = [service.request("conversation_open", member_id=member,
                operation_id=uuid4().hex)["result"]["conversation_id"] for member in (first, second)]
            self.steps.append(active)
            try:
                original = service.request("conversation_send", conversation_id=chats[0],
                    body="First takes the shared account", operation_id=uuid4().hex)
                self.assertTrue(entered.wait(3))
                later_id = uuid4().hex
                later = service.request("conversation_send", conversation_id=chats[1],
                    body="Second has an independent saved message", operation_id=later_id)
                self.assertTrue(later["result"]["saved"])
                self.assertEqual(later["result"]["wake"]["reason"], "account_busy", later)
            finally:
                release.set()
            self.completed(service, original["result"]["wake"]["operation_id"])
            self.assertEqual(service.request("conversation_lookup", operation_id=later_id)["result"]["wake"]["reason"], "account_busy")
        self.assertEqual(len(self.model_requests), 1)

    def test_expiry_removes_transcripts_and_preserves_original_operation(self):
        with CoreService(self.core) as service:
            # Register after open so the one-time startup notice cannot count as
            # a second wake for the original private message.
            member = self.member()
            conversation = service.request("conversation_open", member_id=member,
                operation_id=uuid4().hex)["result"]["conversation_id"]
            self.steps.append(self.final("unselected-private-model-answer-729"))
            sent = service.request("conversation_send", conversation_id=conversation,
                body="unselected-private-message-528", operation_id=uuid4().hex)
            original = sent["result"]["wake"]["operation_id"]
            self.completed(service, original)
            expiry = sent["result"]["expires_ns"]
            self.core._conversations.clock = lambda: expiry
            result = self.core.maintain_conversations()
            self.assertEqual(result["state"], "available")
            self.assertEqual(service.request("conversation_history", conversation_id=conversation,
                before=0, limit=32)["result"]["messages"], [])
            self.assertEqual(service.request("lookup", operation_id=original)["result"]["state"], "settled")
            for path in (self.root / "harness" / "harness.sqlite", self.root / "brains" / "brains.sqlite"):
                self.assertNotIn(b"unselected-private-message-528", path.read_bytes())
                self.assertNotIn(b"unselected-private-model-answer-729", path.read_bytes())
        work = fixtures.dispatched_work(self.model_requests)
        self.assertEqual(len(work), 1)
        self.assertIn("unselected-private-message-528", str(work[0]["input_items"]))

    def test_agent_reply_is_scoped_and_does_not_claim_human_authorship(self):
        member, other = self.member(), self.member("Other")
        self.consume_startup_steps = True
        self.steps.extend([self.final("Rest"), self.final("Rest")])
        with CoreService(self.core) as service:
            # Let both members decide to rest before opening a separate chat.
            for _ in range(2):
                service.poll_startup_wakes()
                for candidate in (member, other):
                    wake = self.core.startup_wake(candidate)
                    if wake["state"] == "accepted":
                        self.completed(service, wake["operation_id"])
            for candidate in (member, other):
                self.assertEqual(self.core.startup_wake(candidate)["state"], "completed")
            self.assertEqual(len(self.model_requests), 2)
            conversation = service.request("conversation_open", member_id=member,
                operation_id=uuid4().hex)["result"]["conversation_id"]
            self.steps.extend((self.choose("tools.connect", {"capability": "conversations"}, "connect-chat"),
                self.choose("conversations.send", {"conversation_id": conversation,
                    "body": "The human said: please wake up."}, "send-reply"), self.final("Reply delivered")))
            first = service.request("conversation_send", conversation_id=conversation,
                body="Please respond through the conversation capability.", operation_id=uuid4().hex)
            completed = self.completed(service, first["result"]["wake"]["operation_id"])
            self.assertEqual(completed["result"]["outcome"]["operation_state"], "completed", completed)
            history = service.request("conversation_history", conversation_id=conversation, before=0, limit=32)
            messages = history["result"]["messages"]
            self.assertEqual(len(messages), 2, history)
            self.assertEqual(messages[-1]["author_id"], member)
            self.assertEqual(messages[-1]["wake"]["state"], "not_requested")
            self.assertNotIn("Reply delivered", str(history))
            session = self.core.workspace(other, discover=False)
            inaccessible = session.execute("conversations", {"version": 1, "action": "history",
                "arguments": {"conversation_id": conversation}})
            self.assertEqual(inaccessible["status"], "rejected", inaccessible)
            forged = service.request("conversation_send", conversation_id=conversation,
                body="Spoof", operation_id=uuid4().hex, author_id=member)
            self.assertEqual(forged["reason"], "invalid_service_request")
        self.assertEqual(len(self.model_requests), 5)

    def test_expired_agent_send_receipt_still_proves_original_completion(self):
        member = self.member()
        opened = self.core.open_private(member, uuid4().hex)
        session = self.core.workspace(member, discover=False)
        saved = session.execute("conversations", {"version": 1, "action": "send", "arguments": {
            "conversation_id": opened["result"]["conversation_id"], "body": "An agent message"},
            "operation_id": uuid4().hex})
        self.assertTrue(session.operation_complete(saved["operation"], saved))
        self.core._conversations.clock = lambda: saved["result"]["accepted_ns"] + 31 * 86400 * 1_000_000_000
        self.core._conversations.maintenance()
        receipt = session.lookup(saved["operation"])
        self.assertTrue(receipt["result"]["expired"], receipt)
        self.assertTrue(session.operation_complete(saved["operation"], receipt), receipt)


if __name__ == "__main__":
    unittest.main()
