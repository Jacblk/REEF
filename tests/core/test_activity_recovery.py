"""Recover original effects before granting further member activity."""

import time
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from reef.brains import AuthRequired, ModelStepError, ReefAgentBackend
from reef.core import CoreService
from tests.core import test_runtime as fixtures
from tests.core import test_private_chat as chat


class ActivityRecoveryTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    enable_memories = fixtures.CoreRuntimeTests.enable_memories
    allow_source = fixtures.CoreRuntimeTests.allow_source
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def test_failed_discovery_releases_account_without_another_query(self):
        from reef.capabilities import Session

        member = self.member(start=False)
        other = self.member("Pine", start=False)
        self.steps.extend([self.choose("tools.discover", {}, "list-tools"), self.final("Done.")])
        attempts = []
        execute = Session.execute

        def unavailable(session, capability, command):
            if capability == "tools" and command["action"] == "discover":
                attempts.append(command)
                return {"status": "unknown", "reason": "outcome_unavailable", "result": None, "operation": None}
            return execute(session, capability, command)

        with patch.object(Session, "execute", unavailable):
            original = uuid4().hex
            first = self.core.brain(member, "run", operation_id=original, wait_seconds=10, objective="List tools.")
            self.assertEqual(first["result"]["operation_state"], "failed", first)
            self.assertEqual(first["result"]["brain"]["reason"], "tool_read_unavailable")
            self.core = self.reopen()
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["unresolved"], 0)
            second = self.core.brain(other, "run", operation_id=uuid4().hex, wait_seconds=10, objective="Help.")
            self.assertEqual(second["result"]["operation_state"], "completed", second)
            self.assertEqual(len(attempts), 1)
            self.assertEqual(len(self.model_requests), 2)

    def prepare_commit(self):
        self.enable_memories()
        member = self.member()
        record = {"record_id": "3" * 32, "kind": "experience", "body": "Retain the original effect.",
                  "source": {"source_id": "synthetic:recovery", "revision": "v1", "content_sha256": "c" * 64}}
        self.allow_source(member, record["source"])
        self.steps.extend((self.choose("tools.connect", {"capability": "memories"}, "connect-memory"),
            self.choose("memories.commit", {"expected_head": 0, "record": record,
                                           "adopt": True, "initial": "required"}, "save-memory")))
        commits = []

        def lost(event):
            if event == "memory_committed":
                commits.append(event)
                raise TimeoutError("Lost acknowledgement after durable commit")

        self.core.memories.checkpoint = lost
        return member, commits

    def lost_commit(self):
        member, commits = ActivityRecoveryTests.prepare_commit(self)
        original = uuid4().hex
        result = self.core.brain(member, "run", operation_id=original,
                                objective="Commit one memory.", wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "unknown", result)
        self.assertEqual(commits, ["memory_committed"])
        self.assertEqual(len(self.model_requests), 2)
        return member, original

    def test_first_receipt_read_failure_does_not_drop_the_recovery_watch(self):
        import sqlite3

        member, commits = self.prepare_commit()
        self.steps.append(self.final("Recovered once."))
        original = uuid4().hex
        with CoreService(self.core) as service:
            with patch.object(service._pauses, "_receipt", side_effect=sqlite3.OperationalError("Busy")):
                service.request("run", member_id=member, operation_id=original, objective="Commit one memory.")
                lost = chat.PrivateChatTests.completed(self, service, original)["result"]
                self.assertEqual(lost["outcome"]["reason"], "tool_outcome_unknown", lost)
            status = service.request("snapshot")["result"]["members"][0]["activity_recovery"]
            self.assertIsNotNone(status)
            self.assertEqual(status["operation_id"], original)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                outcome = self.core.brain(member, "lookup", operation_id=original)
                if outcome["result"]["operation_state"] == "completed":
                    break
                time.sleep(.05)
            self.assertEqual(outcome["result"]["operation_state"], "completed")
            self.assertEqual(commits, ["memory_committed"])
            self.assertEqual(len(self.model_requests), 3)

    def test_running_service_looks_up_lost_tool_acknowledgement_and_continues_once(self):
        member, commits = self.prepare_commit()
        self.steps.append(self.final("Used the original receipt."))
        original = uuid4().hex
        with CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=original, objective="Commit one memory.")
            lost = chat.PrivateChatTests.completed(self, service, original)["result"]
            self.assertEqual(lost["outcome"]["reason"], "tool_outcome_unknown", lost)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                state = self.core.brain(member, "lookup", operation_id=original)["result"]["operation_state"]
                if state == "completed":
                    break
                time.sleep(.05)
            self.assertEqual(state, "completed")
            self.assertEqual(commits, ["memory_committed"])
            self.assertEqual(len(self.model_requests), 3)

    def test_stopped_unknown_tool_reconciles_without_new_model_or_duplicate_effect(self):
        member, original = self.lost_commit()
        stopped = self.core.brain(member, "interrupt", operation_id=uuid4().hex,
                                  target_operation_id=original, wait_seconds=10)
        self.assertNotEqual((stopped.get("result") or {}).get("operation_state"), "completed")
        self.core = self.reopen()
        result = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "cancelled", result)
        self.assertEqual(len(self.model_requests), 2)
        activity = next(item for item in self.core.resource_snapshot(member)["activities"]
                        if item["operation_id"] == original)
        self.assertEqual((activity["state"], activity["stop_state"]), ("ended", "ended"))
        self.steps.append(self.final("A separate authorized activity."))
        later = self.core.brain(member, "run", operation_id=uuid4().hex,
                               objective="Start a new activity.", wait_seconds=10)
        self.assertEqual(later["result"]["operation_state"], "completed", later)

    def mark_allowance_exhausted(self):
        from tests.core._resource_fixture import default_account_id
        self.core.observe_resources(default_account_id(self.core), {
            "source": "authorized_offline_fixture", "observed_at_ns": time.time_ns(),
            "valid_for_seconds": 3600, "authorization": "authorized", "availability": "limited",
            "included_only": "verified"}, uuid4().hex)

    def test_automatic_tool_lookup_needs_neither_inference_retries_nor_remaining_allowance(self):
        member, commits = self.prepare_commit()
        self.core.configure_request("reef-core", max_retries=0)
        original = uuid4().hex
        with CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=original, objective="Commit one memory.")
            lost = chat.PrivateChatTests.completed(self, service, original)["result"]
            self.assertEqual(lost["outcome"]["reason"], "tool_outcome_unknown", lost)
            self.mark_allowance_exhausted()
            self.steps.append(self.final("Continued after the original tool."))
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                state = self.core.brain(member, "lookup", operation_id=original)["result"]["operation_state"]
                if state == "completed":
                    break
                time.sleep(.05)
            self.assertEqual(state, "completed")
            self.assertEqual(commits, ["memory_committed"])
            self.assertEqual(len(self.model_requests), 3)
            self.assertIsNone(service.request("snapshot")["result"]["members"][0]["activity_recovery"])

    def test_limited_availability_does_not_block_original_tool_lookup_or_further_inference(self):
        member, original = self.lost_commit()
        self.mark_allowance_exhausted()
        self.steps.append(self.final("Continued without a balance check."))
        self.core = self.reopen()
        result = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(len(self.model_requests), 3)
        activity = next(item for item in self.core.resource_snapshot(member)["activities"]
                        if item["operation_id"] == original)
        self.assertEqual(activity["state"], "ended")

    def test_unknown_model_resume_never_repeats_the_provider_request(self):
        member = self.member()

        def unknown(request):
            raise ModelStepError("model_timeout", uncertain=True)

        self.steps.append(unknown)
        original = uuid4().hex
        first = self.core.brain(member, "run", operation_id=original,
                                objective="Observe an uncertain request.", wait_seconds=10)
        self.assertEqual(first["result"]["operation_state"], "unknown", first)
        self.core = self.reopen()
        result = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=10)
        self.assertEqual(result["result"]["operation_state"], "unknown", result)
        self.assertEqual(len(self.model_requests), 1)
        activity = next(item for item in self.core.resource_snapshot(member)["activities"]
                        if item["operation_id"] == original)
        self.assertEqual(activity["state"], "unknown")

    def test_rotated_api_route_keeps_original_subscription_stop_and_blocks_replacement(self):
        member = self.member()
        original = uuid4().hex

        def uncertain(request):
            raise ModelStepError("model_timeout", uncertain=True)

        self.steps.append(uncertain)
        first = self.core.brain(member, "run", operation_id=original,
                                objective="Preserve this unknown subscription activity.")
        self.assertEqual(first["result"]["operation_state"], "unknown", first)
        self.core.register_deepseek()
        rotated = self.core.rotate_model(member, "deepseek-flash", 1, uuid4().hex)
        self.assertEqual(rotated["status"], "known", rotated)
        self.assertEqual(rotated["result"]["brain"]["generation"], 2)
        self.core.brain(member, "interrupt", operation_id=uuid4().hex, target_operation_id=original)
        self.core = self.reopen()
        activity = next(item for item in self.core.resource_snapshot(member)["activities"]
                        if item["operation_id"] == original)
        self.assertEqual(activity["state"], "unknown")
        self.assertEqual(activity["stop_state"], "recovery_needed")
        self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 1)
        self.assertEqual(self.core.brain(member, "lookup", operation_id=original)["result"], first["result"])
        for action, arguments in (("run", {"objective": "Do not replace the unresolved activity."}),
                                  ("resume", {})):
            refused = self.core.brain(member, action, operation_id=uuid4().hex, **arguments)
            self.assertEqual((refused["status"], refused["reason"]),
                             ("rejected", "original_activity_unresolved"), refused)
        self.assertEqual(len(self.model_requests), 1)

    def test_auth_required_duplicate_reads_original_until_explicit_resume(self):
        member = self.member()
        original = uuid4().hex

        def missing(request):
            raise AuthRequired("credential_required")

        self.steps.append(missing)
        first = self.core.brain(member, "run", operation_id=original, objective="Wait for credentials.")
        self.assertEqual(first["result"]["operation_state"], "auth_required", first)
        self.steps.append(self.final("Finished after explicit resume."))
        self.core = self.reopen()
        duplicate = self.core.brain(member, "run", operation_id=original, objective="Wait for credentials.")
        self.assertEqual(duplicate["result"], first["result"])
        self.assertEqual(len(self.model_requests), 1)
        resumed = self.core.brain(member, "resume", operation_id=uuid4().hex)
        self.assertEqual(resumed["result"]["operation_state"], "completed", resumed)
        self.assertEqual(len(self.model_requests), 2)
        activity = next(item for item in self.core.resource_snapshot(member)["activities"]
                        if item["operation_id"] == original)
        self.assertEqual(activity["state"], "ended")

    def test_credential_block_before_a_model_send_allows_operator_recovery(self):
        member = self.member()
        original = uuid4().hex
        self.oauth_busy = True
        blocked = self.core.brain(member, "run", operation_id=original, objective="Await access.")
        self.assertEqual(blocked["result"]["operation_state"], "held", blocked)
        self.assertEqual(self.model_requests, [])
        self.oauth_busy = False
        self.core = self.reopen()
        self.steps.append(self.final("Access restored."))
        result = self.core.brain(member, "resume", operation_id=uuid4().hex, target_operation_id=original)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(self.core.resource_snapshot(member)["activities"][0]["state"], "ended")

    def test_stop_between_model_admission_and_transport_check_prevents_send(self):
        member = self.member()
        entered, release = threading.Event(), threading.Event()

        def before_send(request):
            entered.set()
            self.assertTrue(release.wait(5))

        self.before_model = before_send
        original = uuid4().hex
        with self.core.execution_owner(), ThreadPoolExecutor(max_workers=1) as workers:
            running = workers.submit(self.core.brain, member, "run", operation_id=original,
                                     objective="Stop before the transport send.", wait_seconds=None)
            try:
                self.assertTrue(entered.wait(5))
                stop = self.core.brain(member, "interrupt", operation_id=uuid4().hex,
                                       target_operation_id=original, wait_seconds=None)
                self.assertEqual(stop["status"], "known", stop)
            finally:
                release.set()
            result = running.result(timeout=5)
        self.assertEqual(result["result"]["operation_state"], "cancelled", result)
        self.assertEqual(self.model_requests, [])

    def test_stop_while_session_opens_applies_to_the_original_future_submit(self):
        member = self.member()
        entered, release = threading.Event(), threading.Event()
        original_channel = self.factories["channel_factory"]

        def channel(*args, **kwargs):
            result = original_channel(*args, **kwargs)
            hello = result.hello

            def opening():
                if not entered.is_set():
                    entered.set()
                    self.assertTrue(release.wait(5))
                return hello()

            result.hello = opening
            return result

        self.factories["channel_factory"] = channel
        self.core = self.reopen()
        original = uuid4().hex
        with self.core.execution_owner(), ThreadPoolExecutor(max_workers=1) as workers:
            running = workers.submit(self.core.brain, member, "run", operation_id=original,
                                     objective="Stop before the turn exists.", wait_seconds=None)
            try:
                self.assertTrue(entered.wait(5))
                self.core.brain(member, "interrupt", operation_id=uuid4().hex,
                                target_operation_id=original, wait_seconds=None)
            finally:
                release.set()
            result = running.result(timeout=5)
        self.assertEqual((result.get("result") or {}).get("operation_state"), "cancelled", result)
        self.assertEqual(self.model_requests, [])
        activity = next(item for item in self.core.resource_snapshot(member)["activities"]
                        if item["operation_id"] == original)
        self.assertEqual(activity["state"], "ended")

    def test_saved_model_result_reconciles_lost_resource_notification_without_replay(self):
        member = self.member()
        original = uuid4().hex
        constructor = ReefAgentBackend.__init__
        failed_notifications = []

        def lose_notification(backend, *args, **options):
            original_callback = options["dispatch_result"]

            def report(call, kind, dispatch_id, state):
                if kind == "model" and state == "settled":
                    failed_notifications.append(dispatch_id)
                    raise RuntimeError("Resource notification unavailable")
                return original_callback(call, kind, dispatch_id, state)

            constructor(backend, *args, **{**options, "dispatch_result": report})

        self.steps.append(self.final("The saved result survives the lost notification."))
        with patch.object(ReefAgentBackend, "__init__", lose_notification):
            first = self.core.brain(member, "run", operation_id=original,
                                    objective="Complete once.", wait_seconds=None)
        self.assertEqual(first["result"]["operation_state"], "unknown", first)
        self.assertEqual(len(failed_notifications), 1)
        self.assertEqual(len(self.model_requests), 1)
        self.core = self.reopen()
        result = self.core.brain(member, "resume", operation_id=uuid4().hex, wait_seconds=None)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        self.assertEqual(len(self.model_requests), 1)
        activity = next(item for item in self.core.resource_snapshot(member)["activities"]
                        if item["operation_id"] == original)
        self.assertEqual((activity["state"], activity["worker"]), ("ended", False))
        self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
