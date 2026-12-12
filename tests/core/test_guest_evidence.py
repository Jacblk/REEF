"""Loss of a guest reply through Core's real harness and admission ledger."""

import json
import unittest
from uuid import uuid4

from tests.core import test_runtime as fixtures


class GuestEvidenceTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)

    def test_lost_guest_write_reply_allows_next_step_and_releases_host_worker(self):
        member = self.member()
        service = self.services[member]
        dispatch = service.handle
        requests = []

        def lose_reply(request):
            requests.append(request)
            dispatch(request)
            raise TimeoutError("Serial connection closed after the write")

        service.handle = lose_reply
        self.steps.extend((self.choose("tools.connect", {"capability": "workspace"}, "connect"),
                           self.choose("workspace.write", {"path": "note", "content": "once"}, "write"),
                           self.final("The write could not be confirmed.")))
        operation = uuid4().hex
        objective = "Write a note once."
        result = self.core.brain(member, "run", operation_id=operation, objective=objective)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual((service.workspace / "note").read_text(), "once")
        observed = json.loads(self.model_requests[-1]["input_items"][-1]["output"])
        self.assertEqual(observed["status"], "unknown")
        self.assertEqual(observed["operation"]["operation_id"], requests[0]["command"]["operation_id"])
        self.assertEqual(self.core.resource_snapshot(member)["activities"][0]["state"], "ended")
        replay = self.reopen().brain(member, "run", operation_id=operation, objective=objective)
        self.assertEqual(replay["result"]["operation_state"], "completed")
        self.assertEqual(len(requests), 1)
        self.assertEqual(len(self.model_requests), 3)
