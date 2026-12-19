"""Stopping an expired chat preserves uncertain effects and releases settled ones."""

import threading
import unittest
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_private_chat as fixtures
from tests.core.test_runtime import dispatched_work


class ChatTranscriptStopTests(unittest.TestCase):
    setUp = fixtures.PrivateChatTests.setUp
    reopen = fixtures.PrivateChatTests.reopen
    member = fixtures.PrivateChatTests.member
    final = staticmethod(fixtures.PrivateChatTests.final)
    completed = fixtures.PrivateChatTests.completed

    def test_retirement_cannot_strand_a_held_account_after_worker_exit(self):
        member, other = self.member(), self.member("Briar")
        original = uuid4().hex
        with CoreService(self.core) as service:
            self.oauth_busy = True
            service.request("run", member_id=member, operation_id=original, objective="Wait.")
            self.completed(service, original)
            self.oauth_busy = False
            stop = uuid4().hex
            service.request("stop", member_id=member, operation_id=stop)
            self.completed(service, stop)
            reply = service.request("member_remove", member_id=member, confirm_member_id=member,
                                    operation_id=uuid4().hex)
            self.assertEqual(reply["reason"], "member_activity_unresolved", reply)
        with CoreService(self.reopen()) as service:
            stop = uuid4().hex
            service.request("activity_stop", member_id=member, target_operation_id=original, operation_id=stop)
            self.assertEqual(self.completed(service, stop)["result"]["outcome"]["status"], "known")
            self.steps.append(self.final("Another member can now use the account."))
            fresh = uuid4().hex
            result = service.request("run", member_id=other, operation_id=fresh, objective="Work.")
            self.assertEqual(result["status"], "known", result)
            self.assertEqual(self.completed(service, fresh)["result"]["outcome"]["operation_state"], "completed")

    def test_expired_inflight_chat_can_be_stopped_after_its_original_effect_settles(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def controlled(request):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Fixture model was not released")
            return self.final("Late private output")

        self.steps.append(controlled)
        with CoreService(self.core) as service:
            # Register after open so the one-time startup notice cannot count as
            # a third model request beside the held chat and the later send.
            member = self.member()
            conversation = service.request("conversation_open", member_id=member,
                operation_id=uuid4().hex)["result"]["conversation_id"]
            try:
                sent = service.request("conversation_send", conversation_id=conversation,
                    body="This private source will expire while the model is active.", operation_id=uuid4().hex)
                original = sent["result"]["wake"]["operation_id"]
                self.assertTrue(entered.wait(3))
                self.core._conversations.clock = lambda: sent["result"]["expires_ns"]
                self.core.maintain_conversations()
            finally:
                release.set()
            activity = self.completed(service, original)
            self.assertEqual(activity["result"]["outcome"]["operation_state"], "held", activity)
            stop = uuid4().hex
            admitted = service.request("activity_stop", member_id=member, operation_id=stop,
                                       target_operation_id=original)
            self.assertEqual(admitted["status"], "known", admitted)
            stopped = self.completed(service, stop)
            self.assertEqual(stopped["result"]["outcome"]["status"], "known", stopped)
            snapshot = self.core.resource_snapshot(member)
            grant = next(item for item in snapshot["activities"] if item["operation_id"] == original)
            self.assertEqual(grant["state"], "ended", snapshot)
            self.assertEqual(grant["stop_state"], "ended", snapshot)
            self.steps.append(self.final("Fresh activity on the released account"))
            following = service.request("conversation_send", conversation_id=conversation,
                body="A fresh explicit message after the original activity ended.", operation_id=uuid4().hex)
            self.assertEqual(following["result"]["wake"]["state"], "admitted", following)
            finished = self.completed(service, following["result"]["wake"]["operation_id"])
            self.assertEqual(finished["result"]["outcome"]["operation_state"], "completed", finished)
        work = dispatched_work(self.model_requests)
        self.assertEqual(len(work), 2)
        self.assertNotIn("one-time wake notice", str(work))


if __name__ == "__main__":
    unittest.main()
