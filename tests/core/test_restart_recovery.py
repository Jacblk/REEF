"""The decision model may continue only an interrupted original activity."""

from contextlib import contextmanager
from functools import partial
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import AuthRequired, ModelStepError, ReefAgentBackend
from reef.core import CoreService, LocalDecisionAdapter
from tests.core import test_activity_recovery as recovery
from tests.core import test_autonomous_service as autonomous
from tests.core import test_service_recovery as fixtures
from tests.core import test_laya_service as laya


class RestartRecoveryTests(unittest.TestCase):
    setUp = fixtures.CoreServiceRecoveryTests.setUp
    reopen = fixtures.CoreServiceRecoveryTests.reopen
    member = fixtures.CoreServiceRecoveryTests.member
    final = staticmethod(fixtures.CoreServiceRecoveryTests.final)
    wait_receipt = fixtures.CoreServiceRecoveryTests.wait_receipt
    choose = staticmethod(recovery.ActivityRecoveryTests.choose)
    enable_memories = recovery.ActivityRecoveryTests.enable_memories
    allow_source = recovery.ActivityRecoveryTests.allow_source

    # Exercise the decision model fallback with automatic isolation explicitly disabled.
    def interrupt_model(self):
        def uncertain(request):
            raise ModelStepError("model_timeout", uncertain=True)

        self.steps.append(uncertain)
        member, original = self.member(), uuid4().hex
        with CoreService(self.core, auto_isolate_models=False) as service:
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

    @contextmanager
    def busy_restart(self, *, timeout=2, idle_race=False):
        release, refused = threading.Event(), threading.Event()
        self.recovery_replies = []
        replies = self.recovery_replies
        fixture = self

        class Engine(laya.Engine):
            def predict(self, state, questions, **kwargs):
                result = super().predict(state, questions, **kwargs)
                if state["purpose"] != "resume_interrupted_activity":
                    release.wait(10)
                    return result
                result["answers"]["allocation_plan"].update(choice="resume",
                    probabilities={"resume": .8, "leave_pending": .2})
                return result

        class ObservedAdapter(LocalDecisionAdapter):
            def wait_until_idle(self, **kwargs):
                if idle_race:
                    # Another client can take the slot after an idle probe.
                    return None
                return super().wait_until_idle(**kwargs)

            def evaluate(self, *args, **kwargs):
                reply = super().evaluate(*args, **kwargs)
                fixture.reviewer_thread = threading.current_thread()
                replies.append(reply)
                refused.set()
                return reply

        engine = Engine()
        with laya.service(engine) as server:
            endpoint = "http://127.0.0.1:%d" % server.server_address[1]
            self.factories["decision_model"] = ObservedAdapter(endpoint, timeout_seconds=timeout)
            self.core = self.reopen()
            expired = laya.send(server, laya.request_body(timeout_seconds=.25))
            self.assertEqual(expired[1]["reason"], "deadline_exceeded")
            with CoreService(self.core, auto_isolate_models=False) as service:
                try:
                    self.assertTrue(refused.wait(3))
                    self.assertEqual(replies[0]["reason"], "local_service_busy")
                    yield service, release, engine
                finally:
                    release.set()

    def test_busy_startup_waits_for_idle_then_obtains_one_judgment_without_replay(self):
        member, original = self.interrupt_model()
        with self.busy_restart() as (service, release, engine):
            release.set()
            review = self.review(service)
            self.assertEqual((review["state"], review["operation_id"]), ("submitted", original))
            self.wait_receipt(service, review["resume_operation_id"], "unknown")
            service.poll_autonomy()
            self.assertEqual(self.review(service), review)
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 1)
        first, second = self.recovery_replies
        self.assertIs(first["accepted"], False)
        self.assertEqual(second["candidate_id"], "resume")
        self.assertNotEqual(first["binding"]["request_id"], second["binding"]["request_id"])
        self.assertEqual(first["binding"]["snapshot_revision"], second["binding"]["snapshot_revision"])
        self.assertEqual(len(engine.calls), 2)
        self.assertEqual(len(self.model_requests), 1)

    def test_human_stop_during_busy_wait_prevents_even_the_second_question(self):
        member, original = self.interrupt_model()
        with self.busy_restart(timeout=5) as (service, release, engine):
            stop = uuid4().hex
            service.request("activity_stop", member_id=member, operation_id=stop,
                            target_operation_id=original)
            self.wait_receipt(service, stop, "settled")
            release.set()
            self.assertEqual(self.review(service)["state"], "blocked")
        self.assertEqual(len(self.recovery_replies), 1)
        self.assertEqual(len(engine.calls), 1)
        self.assertEqual(len(self.model_requests), 1)

    def test_accepted_stop_blocks_a_second_question_before_the_brain_records_it(self):
        member, original = self.interrupt_model()
        with self.busy_restart(timeout=5) as (service, release, engine):
            stop = uuid4().hex
            requester, start = threading.current_thread(), threading.Thread.start
            queued = []

            def delay_new_work(thread):
                if threading.current_thread() is requester:
                    queued.append(thread)
                else:
                    start(thread)

            try:
                with patch.object(threading.Thread, "start", delay_new_work):
                    accepted = service.request("activity_stop", member_id=member, operation_id=stop,
                                               target_operation_id=original)
                self.assertEqual(accepted["status"], "known", accepted)
                release.set()
                state = service.request("snapshot")["result"]["members"][0]["restart_recovery"]
                self.assertEqual((state["state"], state["reason"]), ("blocked", "activity_stopped"))
                self.assertEqual(service.request("lookup", operation_id=stop)["result"]["state"], "accepted")
            finally:
                for thread in queued:
                    thread.start()
            self.wait_receipt(service, stop, "settled")
        self.assertEqual(len(self.recovery_replies), 1)
        self.assertEqual(len(engine.calls), 1)

    def test_stop_that_settles_during_evidence_reads_invalidates_the_entire_review(self):
        member, original = self.interrupt_model()
        with self.busy_restart(timeout=5) as (service, release, engine):
            reading, finish = threading.Event(), threading.Event()
            reviewer = self.reviewer_thread

            class SlowStorage(sqlite3.Connection):
                def close(self):
                    super().close()
                    if threading.current_thread() is reviewer and not finish.is_set():
                        # Delay delivery of an observation already read from disk.
                        reading.set()
                        finish.wait(10)

            with patch.object(sqlite3, "connect", partial(sqlite3.connect, factory=SlowStorage)):
                try:
                    release.set()
                    self.assertTrue(reading.wait(3))
                    stop = uuid4().hex
                    service.request("activity_stop", member_id=member, operation_id=stop,
                                    target_operation_id=original)
                    self.wait_receipt(service, stop, "settled")
                    state = service.request("snapshot")["result"]["members"][0]["restart_recovery"]
                    self.assertEqual((state["state"], state["reason"]), ("blocked", "activity_stopped"))
                finally:
                    finish.set()
                self.assertEqual(self.review(service)["state"], "blocked")
        self.assertEqual(len(self.recovery_replies), 1)
        self.assertEqual(len(engine.calls), 1)

    def test_busy_deadline_leaves_custody_and_no_later_poll_retries(self):
        member, original = self.interrupt_model()
        with self.busy_restart(timeout=.3) as (service, release, engine):
            review = self.review(service)
            self.assertEqual((review["state"], review["reason"]), ("abstained", "local_service_busy"))
            self.assertEqual(review["operation_id"], original)
            release.set()
            service.poll_autonomy()
            self.assertEqual(self.review(service), review)
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 1)
        self.assertEqual(len(self.recovery_replies), 1)
        self.assertEqual(len(self.model_requests), 1)

    def test_another_bound_busy_refusal_ends_the_startup_review(self):
        _, original = self.interrupt_model()
        with self.busy_restart(idle_race=True) as (service, release, engine):
            review = self.review(service)
            self.assertEqual((review["state"], review["operation_id"]), ("abstained", original))
            self.assertEqual(review["reason"], "local_service_busy")
            self.assertEqual(len(self.recovery_replies), 2)
            release.set()
            service.poll_autonomy()
            self.assertEqual(self.review(service), review)
        self.assertEqual(len(self.recovery_replies), 2)
        self.assertEqual(len(engine.calls), 1)
        self.assertEqual(len(self.model_requests), 1)

    def test_unverified_busy_and_accepted_abstentions_are_final(self):
        _, original = self.interrupt_model()
        busy = {"status": "abstained", "reason": "local_service_busy", "candidate_id": None}

        class Decision:
            timeout_seconds = 5

            def __init__(self, answer):
                self.answer, self.asks, self.waits = answer, 0, 0

            def evaluate(self, *args, **kwargs):
                self.asks += 1
                return dict(self.answer)

            def wait_until_idle(self, **kwargs):
                self.waits += 1
                return None

        for answer in (busy, {**busy, "accepted": False},
                       {**busy, "accepted": False, "binding": {"purpose": "other", "request_id": uuid4().hex}},
                       {**busy, "reason": "deadline_exceeded"},
                       {**busy, "reason": "local_service_timeout"},
                       {**busy, "reason": "local_service_unavailable"},
                       {**busy, "reason": "local_service_not_ready", "accepted": False}):
            with self.subTest(answer=answer):
                choice = Decision(answer)
                self.factories["decision_model"] = choice
                self.core = self.reopen()
                with CoreService(self.core, auto_isolate_models=False) as service:
                    review = self.review(service)
                    self.assertEqual((review["state"], review["operation_id"]), ("abstained", original))
                    self.assertEqual(review["reason"], answer["reason"])
                    service.poll_autonomy()
                    self.assertEqual(self.review(service), review)
                self.assertEqual((choice.asks, choice.waits), (1, 0))
        self.assertEqual(len(self.model_requests), 1)

    def test_laya_approval_never_repeats_an_unknown_provider_effect(self):
        member, original = self.interrupt_model()
        with self.restart("resume", auto_isolate_models=False) as service:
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
            with self.restart(selected, auto_isolate_models=False) as service:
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

        with self.restart("resume", pressure_sample=pressure, auto_isolate_models=False) as service:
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

    @staticmethod
    def lose_model_acknowledgement():
        constructor = ReefAgentBackend.__init__

        def lose_confirmation(backend, *args, **options):
            callback = options["dispatch_result"]

            def report(call, kind, dispatch, state):
                if kind == "model" and state == "settled":
                    raise TimeoutError("Local receipt unavailable")
                return callback(call, kind, dispatch, state)

            constructor(backend, *args, **{**options, "dispatch_result": report})

        return patch.object(ReefAgentBackend, "__init__", lose_confirmation)

    def test_running_service_finishes_a_recorded_answer_after_losing_the_local_acknowledgement(self):
        original = uuid4().hex
        self.steps.append(self.final("One answer."))
        with CoreService(self.core) as service:
            member = self.member()
            with self.lose_model_acknowledgement():
                service.request("run", member_id=member, operation_id=original, objective="Reply once.")
                self.wait_receipt(service, original, "unknown")
            retry = service.request("snapshot")["result"]["members"][0]["activity_recovery"]
            self.assertIsNotNone(retry)
            self.assertEqual(retry["operation_id"], original)
            self.wait_receipt(service, original, "settled")
            outcome = self.core.brain(member, "lookup", operation_id=original)["result"]
            self.assertEqual(outcome["operation_state"], "completed")
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 0)
            self.assertEqual(len(self.model_requests), 1)

    def test_restart_uses_a_saved_model_result_if_the_dispatch_callback_never_started(self):
        member, original = self.member(), uuid4().hex
        self.steps.append(self.final("Saved once."))
        with patch.object(ReefAgentBackend, "_dispatch_finished", side_effect=TimeoutError), CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=original, objective="Use the saved response.")
            self.wait_receipt(service, original, "unknown")
        self.core = self.reopen()
        with CoreService(self.core) as service:
            review = self.review(service)
            self.assertEqual(review["state"], "submitted", review)
            receipt = self.wait_receipt(service, review["resume_operation_id"], "settled")
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            self.assertEqual(len(self.model_requests), 1)

    def test_autonomous_result_reconciles_the_original_service_receipt_without_resending(self):
        member = self.member()
        autonomous.AutonomousServiceTests.configure(self, member, wake_at_ns=time.time_ns())
        self.steps.append(self.final("A saved result"))
        with self.lose_model_acknowledgement(), CoreService(self.core) as service:
            original = service.poll_autonomy()["result"]["operation_id"]
            self.wait_receipt(service, original, "unknown")
        with self.restart("resume") as service:
            review = self.review(service)
            self.assertEqual(review["operation_id"], original)
            receipt = self.wait_receipt(service, original, "settled")
            self.assertEqual(receipt["outcome"]["turn_id"], original)
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 0)
            self.assertEqual(self.judgments, [])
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
        with self.restart("leave_pending") as service:
            review = self.review(service)
            self.assertEqual(review["state"], "submitted", review)
            self.assertEqual(self.judgments, [])
            receipt = self.wait_receipt(service, original, "settled")
            self.assertEqual(receipt["outcome"]["turn_id"], original)
            service.poll_startup_wakes()
            runs = [r for r in service.request("snapshot")["result"]["operations"] if r["action"] == "run"]
            self.assertEqual([r["operation_id"] for r in runs], [original])
        self.assertEqual(len(self.model_requests), 1)

    def test_late_judgment_cannot_override_a_stop_and_does_not_hold_the_service_lock(self):
        member, original = self.interrupt_model()
        entered, release = threading.Event(), threading.Event()

        def wait():
            entered.set()
            release.wait(5)

        with self.restart("resume", before_selection=wait, auto_isolate_models=False) as service:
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

    def test_restart_rechecks_the_same_interrupted_turn_when_worker_capacity_returns(self):
        member, original = recovery.ActivityRecoveryTests.lost_commit(self)
        self.steps.append(self.final("Continue with the saved result"))
        self.core = self.reopen()

        def reserve(slots):
            supply = {"worker_slots": 1, "reserve_slots": slots, "source": "offline_fixture",
                      "observed_at_ns": time.time_ns()}
            self.assertEqual(self.core.configure_resources(supply, uuid4().hex)["status"], "known")

        reserve(1)
        with CoreService(self.core) as service:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                current = service.request("snapshot")["result"]["members"][0]["restart_recovery"]
                if current and (current["state"] != "pending" or current.get("reason")):
                    break
                time.sleep(.05)
            self.assertEqual(current["state"], "pending", current)
            self.assertEqual(current["reason"], "local_capacity_busy")
            retry = service.request("snapshot")["result"]["members"][0]["activity_recovery"]
            self.assertEqual(retry, {"operation_id": original, "attempt": 1,
                                     "next_check_ns": current["next_check_ns"]})
            self.assertEqual(len(self.model_requests), 2)
            reserve(0)
            review = self.review(service)
            self.assertEqual(review["state"], "submitted", review)
            receipt = self.wait_receipt(service, review["resume_operation_id"], "settled")
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
            self.assertEqual(len(self.model_requests), 3)
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 0)

    def test_restart_reconciles_a_tool_receipt_without_review_or_repeating_the_effect(self):
        member, original = recovery.ActivityRecoveryTests.lost_commit(self)
        self.steps.append(self.final("Continue with the saved result"))
        self.core = self.reopen()
        with CoreService(self.core) as service:
            review = self.review(service)
            self.assertEqual(review["state"], "submitted", review)
            receipt = self.wait_receipt(service, review["resume_operation_id"], "settled")
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
            self.assertEqual(len(self.model_requests), 3)
            self.assertEqual(self.core.resource_snapshot(member)["occupancy"]["account_owners"], 0)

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
