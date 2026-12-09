"""Normal Core model binding preserves original operations across generations."""

import json
import unittest
from uuid import uuid4

from reef.brains import ModelStepError
from tests.core import test_runtime as fixtures


class ModelSwitchingTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def test_completed_turn_rebinds_without_model_or_guest_work_and_reopens_fresh(self):
        self.core.register_openai("next-model", model="fixture-next", reasoning_effort="none")
        member = self.member()
        original = uuid4().hex
        self.steps.append(self.final("Old dialogue belongs to the old generation."))
        first = self.core.brain(member, "run", operation_id=original,
                                objective="Original generation only.", wait_seconds=10)
        self.assertEqual(first["result"]["operation_state"], "completed", first)
        identity = self.core.execute("members", "read", {"member_id": member})
        habitat = self.core.execute("habitats", "read", {"member_id": member})
        before = (len(self.channels), len(self.model_requests), len(self.credential_binds))
        operation = uuid4().hex
        switched = self.core.rebind_model(member, "next-model", 1, operation)
        self.assertEqual(switched["status"], "known", switched)
        brain = switched["result"]["brain"]
        self.assertEqual((brain["generation"], brain["state"], brain["session_id"]), (2, "bound", None))
        self.assertEqual(brain["connection"]["connection_id"], "next-model")
        self.assertEqual(before, (len(self.channels), len(self.model_requests), len(self.credential_binds)))
        self.core = self.reopen()
        self.assertEqual(self.core.brain(member, "lookup", operation_id=operation), switched)
        self.assertEqual(self.core.rebind_model(member, "next-model", 1, operation), switched)
        self.steps.append(self.final("New generation complete."))
        second = self.core.brain(member, "run", operation_id=uuid4().hex,
                                 objective="Continue in a fresh generation.", wait_seconds=10)
        self.assertEqual(second["result"]["operation_state"], "completed", second)
        self.assertEqual(second["result"]["brain"]["generation"], 2)
        self.assertNotEqual(first["result"]["brain"]["session_id"], second["result"]["brain"]["session_id"])
        self.assertEqual(self.model_requests[-1]["model"], "fixture-next")
        payload = json.dumps(self.model_requests[-1]["input_items"])
        self.assertNotIn("Original generation only.", payload)
        self.assertNotIn("Old dialogue belongs", payload)
        self.assertEqual(self.core.execute("members", "read", {"member_id": member}), identity)
        self.assertEqual(self.core.execute("habitats", "read", {"member_id": member}), habitat)
        self.assertEqual(self.core.brain(member, "lookup", operation_id=original), first)

    def test_original_rebind_replay_preserves_a_later_route_and_rejects_changed_request(self):
        self.core.register_openai("second", model="fixture-second", reasoning_effort="none")
        self.core.register_openai("third", model="fixture-third", reasoning_effort="none")
        from tests.core._resource_fixture import bind_default_account
        created = self.core.create_member("Stable owner", "Keep the original creation receipt.", uuid4().hex)
        member = created["result"]["member"]["member_id"]
        bind_default_account(self.core, member)
        first = self.core.rebind_model(member, "reef-core", 0, uuid4().hex)
        self.assertEqual(first["result"]["brain"]["generation"], 1)
        operation = uuid4().hex
        # The caller loses this return; the durable original operation is the
        # recovery path, even after another authorized generation transition.
        self.core.rebind_model(member, "second", 1, operation)
        self.core = self.reopen()
        recovered = self.core.brain(member, "lookup", operation_id=operation)
        self.assertEqual(recovered["result"]["brain"]["generation"], 2)
        latest = self.core.rebind_model(member, "third", 2, uuid4().hex)
        self.assertEqual(latest["result"]["brain"]["generation"], 3)
        self.assertEqual(self.core.rebind_model(member, "second", 1, operation), recovered)
        conflict = self.core.rebind_model(member, "third", 1, operation)
        self.assertEqual((conflict["status"], conflict["reason"]), ("rejected", "operation_conflict"))
        stale = self.core.rebind_model(member, "second", 1, uuid4().hex)
        self.assertEqual((stale["status"], stale["reason"]), ("rejected", "stale_generation"))
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"], latest["result"]["brain"])
        self.assertEqual(self.core.create_member("Stable owner", "Keep the original creation receipt.",
                                                created["operation"]["operation_id"]), created)
        self.assertEqual(self.core.profile["member_connections"][member], "reef-core")
        self.assertEqual((self.channels, self.model_requests, self.credential_binds), ([], [], []))

    def test_unresolved_model_effect_cannot_be_used_as_normal_rebind(self):
        self.core.register_openai("next-model", model="fixture-next", reasoning_effort="none")
        member = self.member()

        def unknown(request):
            raise ModelStepError("fixture_lost_response", uncertain=True)

        self.steps.append(unknown)
        original = self.core.brain(member, "run", operation_id=uuid4().hex,
                                   objective="Retain the unknown original request.", wait_seconds=10)
        self.assertEqual(original["result"]["operation_state"], "unknown", original)
        denied = self.core.rebind_model(member, "next-model", 1, uuid4().hex)
        self.assertEqual((denied["status"], denied["reason"]), ("rejected", "active_brain_unresolved"))
        self.assertEqual(self.core.brain(member, "read")["result"]["brain"]["generation"], 1)
        self.assertEqual(len(self.model_requests), 1)

    def test_revoked_operator_cannot_rebind_or_read_an_old_rebind_receipt(self):
        member = self.member(start=False)
        operation = uuid4().hex
        original = self.core.rebind_model(member, "reef-core", 0, operation)
        self.assertEqual(original["status"], "known", original)
        fixtures.CoreRuntimeTests.revoke(self)
        with self.assertRaises(PermissionError):
            self.core.rebind_model(member, "reef-core", 1, uuid4().hex)
        with self.assertRaises(PermissionError):
            self.core.rebind_model(member, "reef-core", 0, operation)
        self.assertEqual((self.channels, self.model_requests, self.credential_binds), ([], [], []))


if __name__ == "__main__":
    unittest.main()
