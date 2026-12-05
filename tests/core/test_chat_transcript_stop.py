"""Stopping an expired chat preserves uncertain effects and releases settled ones."""

import threading
import unittest
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_private_chat as fixtures


class ChatTranscriptStopTests(unittest.TestCase):
    setUp = fixtures.PrivateChatTests.setUp
    reopen = fixtures.PrivateChatTests.reopen
    member = fixtures.PrivateChatTests.member
    final = staticmethod(fixtures.PrivateChatTests.final)
    completed = fixtures.PrivateChatTests.completed

    def test_expired_inflight_chat_can_be_stopped_after_its_original_effect_settles(self):
        member = self.member()
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def controlled(request):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Fixture model was not released")
            return self.final("Late private output")

        self.steps.append(controlled)
        with CoreService(self.core) as service:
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
        self.assertEqual(len(self.model_requests), 2)


if __name__ == "__main__":
    unittest.main()
