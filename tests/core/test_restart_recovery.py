"""The decision model may continue only an interrupted original activity."""

import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import AuthRequired, ModelStepError, ReefAgentBackend
from reef.core import CoreService
from tests.core import test_activity_recovery as recovery
from tests.core import test_autonomous_service as autonomous
from tests.core import test_service_recovery as fixtures


class RestartRecoveryTests(unittest.TestCase):
    setUp = fixtures.CoreServiceRecoveryTests.setUp
    reopen = fixtures.CoreServiceRecoveryTests.reopen
    member = fixtures.CoreServiceRecoveryTests.member
    final = staticmethod(fixtures.CoreServiceRecoveryTests.final)
    wait_receipt = fixtures.CoreServiceRecoveryTests.wait_receipt
    choose = staticmethod(recovery.ActivityRecoveryTests.choose)
    enable_memories = recovery.ActivityRecoveryTests.enable_memories
    allow_source = recovery.ActivityRecoveryTests.allow_source

    def interrupt_model(self):
        def uncertain(request):
            raise ModelStepError("model_timeout", uncertain=True)

        self.steps.append(uncertain)
        member, original = self.member(), uuid4().hex
        with CoreService(self.core) as service:
            accepted = service.request("run", member_id=member, operation_id=original,
                                       objective="Private objective")
            self.assertEqual(accepted["status"], "known", accepted)
            self.wait_receipt(service, original, "unknown")
        return member, original

    def restart(self, selection, *, before_selection=None, **options):
        self.judgments = []
        observations = self.judgments

        class Decision:
            def evaluate(self, projection, candidates, **bindings):
                observations.append((projection, candidates, bindings))
                if before_selection:
                    before_selection()
                return {"status": "selected", "candidate_id": selection, "reason": "fixture_choice"}

        self.factories["decision_model"] = Decision()
        self.core = self.reopen()
        return CoreService(self.core, **options)

    def review(self, service):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = service.request("snapshot")["result"]["members"][0]["restart_recovery"]
            if state and state["state"] != "pending":
                return state
            time.sleep(.02)
        self.fail("No restart judgment was observed")

    def test_laya_approval_never_repeats_an_unknown_provider_effect(self):
        member, original = self.interrupt_model()
        with self.restart("resume") as service:
            review = self.review(service)
            self.assertEqual((review["operation_id"], review["state"]), (original, "submitted"), review)
            receipt = self.wait_receipt(service, review["resume_operation_id"], "unknown")
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            self.assertEqual(service.request("lookup", operation_id=original)["result"]["state"], "unknown")
            service.poll_autonomy()
            self.assertEqual(self.review(service), review)
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 1)
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(len(self.judgments), 1)
        projection, _, binding = self.judgments[0]
        self.assertEqual(binding["purpose"], "resume_interrupted_activity")
        self.assertEqual(projection["unresolved_effects"]["model"], 1)
        for secret in ("Private objective", "Private member note", original, member, "private-core-credential"):
            self.assertNotIn(secret, str(self.judgments))

    def test_decline_and_invalid_selection_keep_custody_without_automatic_cleanup(self):
        member, original = self.interrupt_model()
        for selected, expected in (("leave_pending", "declined"), ("rerun", "abstained")):
            with self.restart(selected) as service:
                review = self.review(service)
                self.assertEqual((review["operation_id"], review["state"]), (original, expected))
                self.assertEqual(len(service.request("snapshot")["result"]["operations"]), 1)
                self.assertEqual(len(self.judgments), 1)
                grant = self.core.resource_snapshot(member)["activities"][0]
                self.assertEqual((grant["state"], grant["worker"], grant["stop_state"]),
                                 ("unknown", False, "none"))
        self.assertEqual(len(self.model_requests), 1)

    def test_frozen_host_does_not_call_the_decision_model_or_attempt_a_resume(self):
        _, original = self.interrupt_model()

        def pressure(root):
            return {"observed_at_ns": time.time_ns(), "memory": {"available_bytes": 0},
                    "storage": {"available_bytes": 2**32}}

        with self.restart("resume", pressure_sample=pressure) as service:
            review = self.review(service)
            self.assertEqual(review["operation_id"], original)
            self.assertEqual(review["reason"], "host_exhaustion_admission_frozen")
            self.assertEqual(len(service.request("snapshot")["result"]["operations"]), 1)
        self.assertEqual(self.judgments, [])
        self.assertEqual(len(self.model_requests), 1)

    def test_known_authorization_hold_is_not_an_interruption(self):
        def credential_required(request):
            raise AuthRequired("credential_required")

        member, original = self.member(), uuid4().hex
        self.steps.append(credential_required)
        with CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=original, objective="Pause on lost access.")
            self.wait_receipt(service, original, "settled")
        with self.restart("resume") as service:
            self.assertIsNone(service.request("snapshot")["result"]["members"][0]["restart_recovery"])
            self.assertEqual(self.core.resource_snapshot(member)["activities"][0]["state"], "held")
        self.assertEqual(self.judgments, [])
        self.assertEqual(len(self.model_requests), 1)

    def test_autonomous_result_reconciles_the_original_service_receipt_without_resending(self):
        member = self.member()
        autonomous.AutonomousServiceTests.configure(self, member, wake_at_ns=time.time_ns())
        self.steps.append(self.final("A saved result"))
        constructor = ReefAgentBackend.__init__

        def lose_confirmation(backend, *args, **options):
            callback = options["dispatch_result"]

            def report(call, kind, dispatch, state):
                if kind == "model" and state == "settled":
                    raise TimeoutError("Local receipt unavailable")
                return callback(call, kind, dispatch, state)

            constructor(backend, *args, **{**options, "dispatch_result": report})

        with patch.object(ReefAgentBackend, "__init__", lose_confirmation), CoreService(self.core) as service:
            original = service.poll_autonomy()["result"]["operation_id"]
            self.wait_receipt(service, original, "unknown")
        with self.restart("resume") as service:
            review = self.review(service)
            self.assertEqual(review["operation_id"], original)
            receipt = self.wait_receipt(service, original, "settled")
            self.assertEqual(receipt["outcome"]["turn_id"], original)
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 0)
            self.assertEqual(self.judgments[0][0]["request_kind"], "autonomous")
        self.assertEqual(len(self.model_requests), 1)

    def test_durable_turn_created_before_first_dispatch_can_be_recovered(self):
        member, original = self.member(), uuid4().hex
        constructor = ReefAgentBackend.__init__

        def interrupted(backend, *args, **options):
            def checkpoint(event):
                if event == "turn_created":
                    raise TimeoutError("Worker lost before first dispatch")

            constructor(backend, *args, **options, checkpoint=checkpoint)

        with patch.object(ReefAgentBackend, "__init__", interrupted), CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=original, objective="Use my journal.")
            self.wait_receipt(service, original, "unknown")
        self.assertEqual(self.model_requests, [])
        self.steps.append(self.final("First and only request"))
        with self.restart("resume") as service:
            review = self.review(service)
            self.assertEqual(review["state"], "submitted", review)
            receipt = self.wait_receipt(service, original, "settled")
            self.assertEqual(receipt["outcome"]["turn_id"], original)
        self.assertEqual(len(self.model_requests), 1)

    def test_late_judgment_cannot_override_a_stop_and_does_not_hold_the_service_lock(self):
        member, original = self.interrupt_model()
        entered, release = threading.Event(), threading.Event()

        def wait():
            entered.set()
            release.wait(5)

        with self.restart("resume", before_selection=wait) as service:
            try:
                self.assertTrue(entered.wait(3))
                stop = uuid4().hex
                service.request("activity_stop", member_id=member, operation_id=stop,
                                target_operation_id=original)
                self.wait_receipt(service, stop, "settled")
            finally:
                release.set()
            self.assertEqual(self.review(service)["state"], "blocked")
            actions = {item["action"] for item in service.request("snapshot")["result"]["operations"]}
            self.assertEqual(actions, {"run", "activity_stop"})
        self.assertEqual(len(self.model_requests), 1)

    def test_recovered_tool_receipt_continues_original_and_later_identical_objective_is_independent(self):
        member, original = recovery.ActivityRecoveryTests.lost_commit(self)
        self.steps.extend((self.final("The original memory was saved."), self.final("New turn.")))
        with self.restart("resume") as service:
            review = self.review(service)
            self.assertEqual(review["operation_id"], original)
            receipt = self.wait_receipt(service, review["resume_operation_id"], "settled")
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
            self.assertEqual(self.core.brain(member, "lookup", operation_id=original)
                             ["result"]["operation_state"], "completed")
            self.assertEqual(len(self.model_requests), 3)
            later = uuid4().hex
            accepted = service.request("run", member_id=member, operation_id=later,
                                       objective="Commit one memory.")
            self.assertEqual(accepted["status"], "known", accepted)
            self.assertEqual(self.wait_receipt(service, later, "settled")["outcome"]["turn_id"], later)
        self.assertEqual(len(self.model_requests), 4)
