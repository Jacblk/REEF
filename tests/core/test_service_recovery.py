"""Service recovery preserves original operations and private Core contents."""

from contextlib import closing
import json
import os
import select
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import ModelStepError
from reef.core import CoreService
from tests.core import test_runtime as fixtures


class CoreServiceRecoveryTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def test_first_conversation_does_not_wait_for_an_unrelated_running_model(self):
        first, other = self.member(), self.member("Moss", start=False)
        entered, release = threading.Event(), threading.Event()
        original, opening = uuid4().hex, uuid4().hex

        def active(request):
            entered.set()
            self.assertTrue(release.wait(8))
            return self.final("Independent result")

        self.steps.append(active)
        with CoreService(self.core) as service:
            try:
                started = service.request("run", member_id=first, operation_id=original, objective="Work once")
                self.assertEqual(started["status"], "known", started)
                self.assertTrue(entered.wait(4))
                opened = service.request("conversation_open", member_id=other, operation_id=opening)
                self.assertEqual(opened["status"], "known", opened)
                during = service.request("resources")["result"]["history"]["physical"]["other_control_bytes"]
                self.assertEqual(service.request("group_create", title="Other work",
                                                 operation_id=uuid4().hex)["status"], "known")
            finally:
                release.set()
            self.wait_receipt(service, original, "settled")
            again = service.request("conversation_open", member_id=other, operation_id=opening)
            after = service.request("resources")["result"]["history"]["physical"]["other_control_bytes"]
            self.assertGreater(during - after, 2 << 20)
            self.assertEqual(again["result"]["conversation_id"], opened["result"]["conversation_id"])
            self.assertFalse(again["result"]["created"])
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(len(self.driver.launches), 1)

    def test_first_chat_group_and_contact_do_not_resolve_a_different_members_unknown_call(self):
        first, other = self.member(), self.member("Moss", start=False)
        original = uuid4().hex

        def lost(request):
            raise ModelStepError("fixture_reply_lost", uncertain=True)

        self.steps.append(lost)
        with CoreService(self.core, auto_isolate_models=False) as service:
            service.request("run", member_id=first, operation_id=original, objective="Call once")
            self.wait_receipt(service, original, "unknown")
        with CoreService(self.reopen(), auto_isolate_models=False) as service:
            before = service.request("lookup", operation_id=original)["result"]
            self.assertEqual(before["state"], "unknown")
            for action, arguments in (("conversation_open", {"member_id": other}),
                                      ("group_create", {"title": "A separate project"}),
                                      ("collaboration_publish", {"decision": "publish"})):
                with self.subTest(action=action):
                    opened = service.request(action, operation_id=uuid4().hex, **arguments)
                    self.assertEqual(opened["status"], "known", opened)
            self.assertEqual(service.request("lookup", operation_id=original)["result"], before)
        self.assertEqual(len(self.model_requests), 1)
        self.assertEqual(len(self.driver.launches), 1)

    def test_history_compacts_but_cannot_reissue_settled_or_refused_operations(self):
        member, original = self.member(), uuid4().hex
        args = dict(member_id=member, operation_id=original, objective="Run once")
        invalid = dict(member_id=member, operation_id=uuid4().hex, target_operation_id=uuid4().hex)
        self.steps.append(self.final("Completed once"))
        with CoreService(self.core) as service:
            service.request("run", **args)
            self.wait_receipt(service, original, "settled")
            refused = service.request("interrupt", **invalid)
            self.assertEqual(refused["reason"], "target_activity_not_active")
        with patch("time.time_ns", return_value=time.time_ns() + 31 * 86400 * 10**9), CoreService(self.core) as service:
            for action, request in (("run", args), ("interrupt", invalid)):
                prior = service.request("lookup", operation_id=request["operation_id"])
                self.assertEqual(prior["status"], "known", prior)
                self.assertTrue(prior["result"]["outcome"]["details_expired"])
                self.assertEqual(service.request(action, **request)["result"], prior["result"])
            self.assertEqual(service.request("interrupt", **invalid)["reason"], refused["reason"])
            self.assertEqual(service.request("run", **{**args, "objective": "Again"})["reason"],
                             "operation_conflict")
        self.assertEqual(len(self.model_requests), 1)

    def test_hold_after_reservation_releases_only_the_unused_run(self):
        member, operation = self.member(), uuid4().hex
        brain = self.core.brain

        def intercept(target, action, **options):
            if action == "run":
                self.assertEqual(self.core._resources.owner(target)["operation_id"], operation)
                return {"status": "rejected", "result": None, "reason": "member_execution_held"}
            return brain(target, action, **options)

        with CoreService(self.core) as service, patch.object(self.core, "brain", side_effect=intercept):
            service.request("run", member_id=member, operation_id=operation, objective="Before suspension")
            settled = self.wait_receipt(service, operation, "settled")
            self.assertEqual(settled["outcome"]["reason"], "member_execution_held")
            self.assertIsNone(self.core._resources.owner(member))
        self.assertEqual(self.model_requests, [])

    def test_worker_exception_before_claim_releases_an_unused_service_reservation(self):
        member, op = self.member(), uuid4().hex
        brain = self.core.brain

        def unavailable(target, action, **options):
            if action == "run":
                raise BlockingIOError("Temporary local failure before execution")
            return brain(target, action, **options)

        with CoreService(self.core) as service:
            args = dict(member_id=member, operation_id=op, objective="Never sent")
            with patch.object(self.core, "brain", side_effect=unavailable):
                self.assertEqual(service.request("run", **args)["status"], "known")
                receipt = self.wait_receipt(service, op, "settled")
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["reason"], "model_request_not_started")
            self.assertEqual(receipt["outcome"]["operation_state"], "failed")
            self.assertIsNone(self.core._resources.owner(member))
            self.assertEqual(service.request("run", **args)["result"], receipt)
            self.assertEqual(self.model_requests, [])
            self.steps.append(self.final("New request"))
            new = uuid4().hex
            service.request("run", member_id=member, operation_id=new, objective="Independent")
            finished = self.wait_receipt(service, new, "settled")
            self.assertEqual(finished["outcome"]["operation_state"], "completed", finished)
            self.assertEqual(len(self.model_requests), 1)

    def test_late_claim_cannot_be_released_by_an_earlier_worker_failure(self):
        from tests.core.test_private_chat import PrivateChatTests

        member, op, execution = self.member(), uuid4().hex, uuid4().hex
        brain = self.core.brain

        def competing_claim(target, action, **options):
            if action == "run":
                raise BlockingIOError("Earlier worker failed")
            result = brain(target, action, **options)
            if action == "lookup" and options.get("operation_id") == op:
                self.core._resources.begin(op, execution)
            return result

        with CoreService(self.core) as service, patch.object(self.core, "brain", side_effect=competing_claim):
            service.request("run", member_id=member, operation_id=op, objective="Once")
            receipt = PrivateChatTests.completed(self, service, op)["result"]
            self.assertEqual(receipt["state"], "unknown", receipt)
            grant = self.core._resources.owner(member)
            self.assertEqual(grant["execution_id"], execution, grant)
            self.assertTrue(grant["worker"])
            self.assertEqual(self.model_requests, [])

    def test_pressure_blocks_new_receipts_but_keeps_stop_and_settlement_available(self):
        member = self.member()
        with CoreService(self.core) as service, patch("shutil.disk_usage") as usage:
            usage.return_value.free = 1024
            snapshot = service.request("snapshot")["result"]
            self.assertTrue(snapshot["service"]["control_storage"]["admission_closed"])
            op = uuid4().hex
            rejected = service.request("interrupt", member_id=member, operation_id=op,
                                       target_operation_id=uuid4().hex)
            self.assertEqual(rejected["reason"], "service_receipt_capacity_unavailable")
            self.assertEqual(service.request("lookup", operation_id=op)["status"], "unknown")
            invalid_stop = service.request("activity_stop", member_id=member, operation_id=uuid4().hex,
                                           target_operation_id=uuid4().hex)
            self.assertEqual(invalid_stop["reason"], "service_receipt_capacity_unavailable")
            self.assertEqual(service.request("account_register", alias="New", operation_id=uuid4().hex)["status"],
                             "rejected")
            stop = uuid4().hex
            self.assertEqual(service.request("stop", member_id=member, operation_id=stop)["status"], "known")
            self.wait_receipt(service, stop, "settled")

    def test_stop_receipt_settles_while_original_request_is_still_unwinding(self):
        original, stop_id = uuid4().hex, uuid4().hex
        entered, release = threading.Event(), threading.Event()

        def before_send(request):
            entered.set()
            self.assertTrue(release.wait(5))

        self.before_model = before_send
        with CoreService(self.core) as service:
            # Register after open so the one-time startup notice cannot be
            # counted as a send from the cancelled original request.
            member = self.member()
            try:
                service.request("run", member_id=member, operation_id=original, objective="Stop before send")
                self.assertTrue(entered.wait(5))
                with patch("shutil.disk_usage") as usage:
                    usage.return_value.free = 1
                    requested = service.request("activity_stop", member_id=member, operation_id=stop_id,
                                                target_operation_id=original)
                self.assertEqual(requested["status"], "known", requested)
                receipt = self.wait_receipt(service, stop_id, "settled")
                self.assertEqual(receipt["outcome"]["target_operation_id"], original)
                self.assertEqual(receipt["outcome"]["activity"]["stop_state"], "stopping")
            finally:
                release.set()
            ended = self.wait_receipt(service, original, "settled")
            self.assertEqual(ended["outcome"]["operation_state"], "cancelled", ended)
        self.assertEqual(fixtures.dispatched_work(self.model_requests), [])
        self.assertNotIn("Stop before send", str(self.model_requests))

    def wait_receipt(self, service, operation_id, state):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = service.request("lookup", operation_id=operation_id)
            if result["status"] == "known" and result["result"]["state"] == state:
                return result["result"]
            time.sleep(.01)
        self.fail("Receipt did not reach " + state + ": " + str(result))

    def test_direct_refusal_diagnostic_survives_service_reopen_only_on_original_receipt(self):
        from reef.brains import OpenAIResponsesModel

        init = OpenAIResponsesModel.__init__
        def refusal(*args, response_info, **options):
            response_info.update(request_id="req_42", details="private diagnostic")
            return 429, b'{"error":{"code":"insufficient_quota","message":"private diagnostic"}}'

        def offline(adapter, *args, **options):
            init(adapter, *args, transport=refusal, **options)

        self.core.register_api_key("direct", "OpenAI", model="fixture")
        self.core.set_api_key("direct", "fixture-key")
        self.core.set_default_connection("direct")
        member = self.member(bind_account=False)
        original = uuid4().hex
        with patch.object(OpenAIResponsesModel, "__init__", offline), CoreService(self.core) as service:
            service.request("run", member_id=member, operation_id=original, objective="Offline")
            outcome = self.wait_receipt(service, original, "settled")["outcome"]
            self.assertEqual(outcome["reason"], "model_quota_exhausted", outcome)
            self.assertEqual(outcome["provider_observation"], {"code": "model_quota_exhausted",
                "phase": "http_admission", "http_status": 429, "request_id": "req_42"})
            self.assertNotIn("private diagnostic", str(outcome))
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("lookup", operation_id=original)["result"]["outcome"], outcome)

    def test_invalid_requests_have_no_receipt_or_model_effect(self):
        member_id, operation_id = self.member(start=False), uuid4().hex
        arguments = {"member_id": member_id, "operation_id": operation_id,
                     "objective": "A valid objective"}
        cases = [
            ("run", {**arguments, "operation_id": "../operation"}),
            ("run", {**arguments, "member_id": "A" * 32}),
            ("run", {**arguments, "operation_id": True}),
            ("run", {**arguments, "objective": "  "}),
            ("run", {**arguments, "objective": "x" * 65536}),
            ("run", {**arguments, "unexpected": "field"}),
            ("interrupt", {"member_id": member_id, "operation_id": operation_id,
                           "target_operation_id": "not-an-operation"}),
            ("events", {"cursor": {"epoch": "", "after": True}}),
            ("events", {"cursor": {"epoch": "", "after": -1}}),
        ]
        with CoreService(self.core) as service:
            for action, values in cases:
                with self.subTest(action=action, fields=tuple(values)):
                    result = service.request(action, **values)
                    self.assertEqual(result["status"], "rejected", result)
                    self.assertEqual(result["reason"], "invalid_service_request")
            self.assertEqual(service.request("snapshot")["result"]["operations"], [])
            self.assertEqual(service.request("lookup", operation_id=operation_id)["status"], "unknown")
        self.assertEqual(self.model_requests, [])

    def test_reconnect_preserves_receipts_redacts_contents_and_resets_cursor(self):
        operation_id = uuid4().hex
        self.steps.append(self.final("Confidential model answer"))
        with CoreService(self.core) as service:
            # Register after open so the first session's event list stays the original run.
            member_id = self.member()
            original_cursor = service.request("snapshot")["result"]["cursor"]
            service.request("run", member_id=member_id, operation_id=operation_id,
                            objective="Confidential human objective")
            self.wait_receipt(service, operation_id, "settled")
            events = service.request("events", cursor=original_cursor)
            self.assertEqual(events["status"], "known", events)
            self.assertEqual({item["operation_id"] for item in events["result"]["events"]},
                             {operation_id})
            self.assertEqual(events["result"]["events"][-1]["state"], "settled")
            cursor = events["result"]["cursor"]
            self.assertEqual(service.request("events", cursor=cursor)["result"]["events"], [])
            views = [service.request("snapshot"), events,
                     service.request("lookup", operation_id=operation_id),
                     service.request("read", member_id=member_id),
                     service.request("habitat", member_id=member_id)]
            serialized = json.dumps(views)
            for private in ("Confidential human objective", "Confidential model answer",
                            "Private member note", "private-core-credential", "private-core-refresh"):
                self.assertNotIn(private, serialized)
        with CoreService(self.reopen()) as service:
            stale = service.request("events", cursor=cursor)
            self.assertEqual(stale["reason"], "snapshot_required", stale)
            snapshot = service.request("snapshot")["result"]
            self.assertNotEqual(snapshot["cursor"]["epoch"], cursor["epoch"])
            original = next(item for item in snapshot["operations"] if item["operation_id"] == operation_id)
            self.assertEqual(original["state"], "settled")
            self.assertEqual(service.request("events", cursor=snapshot["cursor"])["result"]["events"], [])
            future = {**snapshot["cursor"], "after": snapshot["cursor"]["after"] + 1}
            self.assertEqual(service.request("events", cursor=future)["reason"], "snapshot_required")
        self.assertEqual(len(self.model_requests), 1)

    def test_unknown_model_result_blocks_replacement_across_service_restart(self):
        member_id, operation_id = self.member(), uuid4().hex

        def uncertain(request):
            raise ModelStepError("fixture_reply_lost", uncertain=True)

        self.steps.append(uncertain)
        arguments = {"member_id": member_id, "operation_id": operation_id,
                     "objective": "Preserve the original uncertain operation"}
        with CoreService(self.core, auto_isolate_models=False) as service:
            service.request("run", **arguments)
            receipt = self.wait_receipt(service, operation_id, "unknown")
            self.assertEqual(receipt["outcome"]["operation_state"], "unknown")
            self.assertEqual(service.request("run", **arguments)["result"]["state"], "unknown")
            conflict = service.request("run", **{**arguments, "objective": "Changed input"})
            self.assertEqual(conflict["reason"], "operation_conflict")
        with CoreService(self.reopen(), auto_isolate_models=False) as service:
            self.assertEqual(service.request("lookup", operation_id=operation_id)["result"]["state"], "unknown")
            refused_requests = []
            for action in ("run", "allocate", "start"):
                values = {"member_id": member_id, "operation_id": uuid4().hex}
                if action == "run":
                    values["objective"] = "A replacement must not be dispatched"
                with self.subTest(action=action):
                    result = service.request(action, **values)
                    self.assertEqual(result["reason"], "original_operation_unresolved", result)
                    refused_requests.append((action, values, result))
            snapshot = service.request("snapshot")["result"]
            operations = {item["operation_id"]: item for item in snapshot["operations"]}
            self.assertEqual(operations[operation_id]["state"], "unknown")
            for _, values, _ in refused_requests:
                self.assertEqual(operations[values["operation_id"]]["state"], "refused")
            recovery_id = uuid4().hex
            resumed = service.request("resume", member_id=member_id, operation_id=recovery_id)
            self.assertEqual(resumed["status"], "known", resumed)
            recovered = self.wait_receipt(service, recovery_id, "unknown")
            self.assertEqual(recovered["outcome"]["operation_state"], "unknown")
        with CoreService(self.reopen(), auto_isolate_models=False) as service:
            for action, values, refused in refused_requests:
                self.assertEqual(service.request(action, **values), refused)
            self.assertEqual(service.request("lookup", operation_id=operation_id)["result"]["state"], "unknown")
        self.assertEqual(len(self.model_requests), 1)

    def test_stale_interrupt_cannot_stop_a_newer_activity(self):
        member_id, old_operation, current_operation = self.member(), uuid4().hex, uuid4().hex
        entered, release = threading.Event(), threading.Event()

        def controlled(request):
            entered.set()
            if not release.wait(10):
                raise AssertionError("Controlled model was not released")
            return self.final("New activity completed")

        self.steps.extend((self.final("Old activity completed"), controlled))
        with CoreService(self.core) as service:
            service.request("run", member_id=member_id, operation_id=old_operation, objective="First activity")
            self.wait_receipt(service, old_operation, "settled")
            try:
                service.request("run", member_id=member_id, operation_id=current_operation,
                                objective="Second activity")
                self.assertTrue(entered.wait(5))
                denied = service.request("interrupt", member_id=member_id, operation_id=uuid4().hex,
                                         target_operation_id=old_operation)
                self.assertEqual(denied["reason"], "target_activity_not_active", denied)
                self.assertEqual(service.request("lookup", operation_id=current_operation)["result"]["state"],
                                 "running")
            finally:
                release.set()
            result = self.wait_receipt(service, current_operation, "settled")
            self.assertEqual(result["outcome"]["operation_state"], "completed", result)
        self.assertEqual(len(self.model_requests), 2)

    def kill_model_worker(self, *, foreground=False, resume=False, direct=False):
        member_id, operation_id = self.member(bind_account=not direct), uuid4().hex
        read_pipe, write_pipe = os.pipe()

        def interrupted_model(request):
            os.write(write_pipe, b"model-started")
            threading.Event().wait()

        if direct:
            from reef.brains import DeepSeekResponsesModel
            from reef.core._impl.api_keys import CoreApiKeyAccess

            first = resume

            def transport(*args, **kwargs):
                nonlocal first
                if os.getpid() == parent:
                    if first:
                        first = False
                        return 429, b"{}"
                    self.model_requests.append("direct")
                    response = {"id": "resp_second", "status": "completed",
                                **self.final("Independent result")}
                    return 200, ("event: response.completed\ndata: " + json.dumps({
                        "type": "response.completed", "response": response}) + "\n\n").encode()
                return interrupted_model(None)

            parent = os.getpid()

            def model(broker, **options):
                return DeepSeekResponsesModel(broker, transport=transport, **options)

            def access(root, **options):
                return CoreApiKeyAccess(root, model_factory=model, **options)

            self.factories["api_model_access_factory"] = access
            self.core = self.reopen()
            self.core.register_deepseek()
            self.core.model_access("deepseek-flash").set_key("offline-test-key")
            self.core.bind_model(member_id, "deepseek-flash")
        else:
            self.steps.append(interrupted_model)
        command = dict(member_id=member_id, operation_id=operation_id,
                       objective="Original process will be terminated")
        if resume:
            from reef.brains import AuthRequired

            def hold(request):
                raise AuthRequired("credential_required")

            self.steps.appendleft(hold)
            if foreground:
                paused = self.core.brain(action="run", **command)
                self.assertEqual(paused["result"]["operation_state"], "held" if direct else "auth_required", paused)
            else:
                with CoreService(self.core) as service:
                    service.request("run", **command)
                    paused = self.wait_receipt(service, operation_id, "settled")
                    self.assertEqual(paused["outcome"]["operation_state"], "auth_required")
            self.model_requests.clear()
        child = os.fork()
        if child == 0:
            os.close(read_pipe)
            try:
                if foreground and resume:
                    self.reopen().brain(member_id, "resume", operation_id=uuid4().hex)
                elif foreground:
                    self.reopen().brain(action="run", **command)
                else:
                    with CoreService(self.reopen()) as service:
                        if resume:
                            service.request("resume", member_id=member_id, operation_id=uuid4().hex)
                        else:
                            service.request("run", **command)
                os._exit(2)
            except BaseException:
                os._exit(3)
        os.close(write_pipe)
        try:
            ready, _, _ = select.select([read_pipe], [], [], 10)
            self.assertTrue(ready, "Child did not reach the controlled model boundary")
            self.assertEqual(os.read(read_pipe, 64), b"model-started")
        finally:
            os.close(read_pipe)
            os.kill(child, signal.SIGKILL)
            _, status = os.waitpid(child, 0)
        self.assertTrue(os.WIFSIGNALED(status))
        self.assertEqual(os.WTERMSIG(status), signal.SIGKILL)
        self.steps.clear()
        return member_id, operation_id

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_during_resume_keeps_the_pause_and_isolates_the_interrupted_resume(self):
        member, original = self.kill_model_worker(resume=True)
        with CoreService(self.reopen()) as service:
            paused = service.request("lookup", operation_id=original)["result"]
            self.assertEqual(paused["outcome"]["operation_state"], "auth_required")
            controls = service.request("snapshot")["result"]["operations"]
            resume, = [item for item in controls if item["action"] == "resume"]
            receipt = service.request("lookup", operation_id=resume["operation_id"])["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertTrue(receipt["outcome"]["automatic"])
            self.assertEqual(receipt["outcome"]["target_operation_id"], original)
            self.assertEqual(service.request("read", member_id=member)["result"]["generation"], 2)
            self.assertEqual(self.model_requests, [])

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_of_foreground_subscription_allows_new_work_without_a_service(self):
        self.assert_foreground_recovered(direct=False)

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_of_foreground_api_allows_new_work_without_a_service(self):
        self.assert_foreground_recovered(direct=True)

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_during_foreground_api_resume(self):
        self.assert_foreground_recovered(direct=True, resume=True)

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_during_api_resume_with_explicit_owner(self):
        member, original = self.kill_model_worker(foreground=True, direct=True, resume=True)
        core = self.reopen()
        self.steps.append(self.final("Independent result"))
        with core.execution_owner():
            fresh = core.brain(member, "run", operation_id=uuid4().hex, objective="New work")
            self.assertEqual(fresh["status"], "known", fresh)
            self.assertEqual(fresh["result"]["operation_state"], "completed", fresh)
            self.assertEqual(core.brain(member, "lookup", operation_id=original)["result"]["operation_state"], "unknown")
        self.assertEqual(len(self.model_requests), 1)

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_during_foreground_subscription_resume(self):
        self.assert_foreground_recovered(direct=False, resume=True)

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_during_foreground_subscription_at_startup(self):
        member, original = self.kill_model_worker(foreground=True, resume=True)
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("read", member_id=member)["result"]["generation"], 2)
            self.assertEqual(self.core.resource_snapshot()["occupancy"]["account_owners"], 0)
            old = self.core.brain(member, "lookup", operation_id=original)["result"]
            self.assertEqual(old["operation_state"], "unknown", old)
            self.assertEqual(self.model_requests, [])

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_before_a_fresh_foreground_allocation(self):
        member, original = self.kill_model_worker(foreground=True)
        core = self.reopen()
        self.steps.append(self.final("New allocation"))
        command = {"member_id": member, "operation_id": uuid4().hex, "objective": "New work"}
        follow = core.allocate_activities([command], uuid4().hex)
        self.assertEqual(follow["status"], "known", follow)
        self.assertEqual(follow["result"]["activity"]["result"]["operation_state"], "completed", follow)
        self.assertEqual(core.brain(member, "lookup", operation_id=original)["result"]["operation_state"], "unknown")
        self.assertEqual(len(self.model_requests), 1)

    def assert_foreground_recovered(self, *, direct, resume=False):
        member, original = self.kill_model_worker(foreground=True, direct=direct, resume=resume)
        core = self.reopen()
        if not resume:
            self.assertEqual(core.brain(member, "lookup", operation_id=original)["result"]["operation_state"], "unknown")
        self.assertEqual(core.brain(member, "read")["result"]["brain"]["generation"], 1)
        self.steps.append(self.final("Independent result"))
        follow = core.brain(member, "run", operation_id=uuid4().hex, objective="New task")
        self.assertEqual(follow["status"], "known", follow)
        self.assertEqual(follow["result"]["operation_state"], "completed", follow)
        self.assertEqual(follow["result"]["brain"]["generation"], 2)
        self.assertEqual(core.brain(member, "lookup", operation_id=original)["result"]["operation_state"], "unknown")
        self.assertEqual(len(self.model_requests), 1)

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_during_api_key_inference_releases_the_member_without_another_call(self):
        member, original = self.kill_model_worker(direct=True)
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=original)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertTrue(receipt["outcome"]["automatic"])
            self.assertEqual(service.request("read", member_id=member)["result"]["generation"], 2)
            self.assertEqual(self.model_requests, [])

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_isolates_only_the_interrupted_inference_on_restart(self):
        member, original = self.kill_model_worker()
        with CoreService(self.reopen()) as service:
            receipt = service.request("lookup", operation_id=original)["result"]
            self.assertEqual(receipt["state"], "settled", receipt)
            self.assertEqual(receipt["outcome"]["operation_state"], "unknown")
            self.assertEqual(receipt["outcome"]["reason"], "service_execution_interrupted")
            self.assertTrue(receipt["outcome"]["automatic"])
            repeated = service.request("run", member_id=member, operation_id=original,
                                       objective="Original process will be terminated")
            self.assertEqual(repeated["result"], receipt)
            self.assertEqual(self.model_requests, [])
            self.assertEqual(service.request("read", member_id=member)["result"]["generation"], 2)
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("lookup", operation_id=original)["result"], receipt)
            self.assertEqual(service.request("read", member_id=member)["result"]["generation"], 2)
            self.steps.append(self.final("Independent result"))
            follow = uuid4().hex
            started = service.request("run", member_id=member, operation_id=follow, objective="New task")
            self.assertEqual(started["status"], "known", started)
            finished = self.wait_receipt(service, follow, "settled")
            self.assertEqual(finished["outcome"]["operation_state"], "completed")
            self.assertEqual(len(self.model_requests), 1)

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process groups and inherited controlled I/O")
    def test_process_death_waits_for_surviving_client_group_then_recovers_without_a_restart(self):
        member, original = self.kill_model_worker()
        with subprocess.Popen([sys.executable, "-I", "-c", "import sys; sys.stdin.read()"],
                              stdin=subprocess.PIPE, start_new_session=True) as client:
            try:
                with closing(sqlite3.connect(self.root / "harness" / "harness.sqlite")) as db:
                    db.execute("UPDATE turns SET document=json_set(document,'$.steps[#-1].client_group',?)",
                               (client.pid,))
                    db.commit()
                with CoreService(self.reopen()) as service:
                    before = service.request("lookup", operation_id=original)["result"]
                    self.assertEqual(before["state"], "unknown", before)
                    self.assertEqual(service.request("read", member_id=member)["result"]["generation"], 1)
                    denied = service.request("run", member_id=member, operation_id=uuid4().hex,
                                             objective="Must wait for CLI shutdown")
                    self.assertEqual(denied["reason"], "original_operation_unresolved", denied)
                    self.assertIsNone(client.poll())
                    resumed = service.request("resume", member_id=member, operation_id=uuid4().hex)
                    self.assertEqual(resumed["reason"], "original_operation_unresolved", resumed)
                    direct = service.core.brain(member, "resume", operation_id=uuid4().hex)
                    self.assertEqual(direct["status"], "rejected", direct)
                    self.assertEqual(direct["reason"], "original_operation_unresolved", direct)
                    client.stdin.close()
                    client.wait(timeout=5)
                    after = self.wait_receipt(service, original, "settled")
                    self.assertTrue(after["outcome"]["automatic"])
                    self.assertEqual(service.request("read", member_id=member)["result"]["generation"], 2)
                    self.assertEqual(self.model_requests, [])
            finally:
                client.stdin.close()

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_in_manual_mode_leaves_unknown_receipt_without_automatic_replay(self):
        member_id, operation_id = self.kill_model_worker()
        with CoreService(self.reopen(), auto_isolate_models=False) as service:
            receipt = service.request("lookup", operation_id=operation_id)["result"]
            self.assertEqual(receipt["state"], "unknown", receipt)
            self.assertEqual(receipt["outcome"]["reason"], "service_execution_interrupted")
            repeated = service.request("run", member_id=member_id, operation_id=operation_id,
                                       objective="Original process will be terminated")
            self.assertEqual(repeated["result"]["state"], "unknown")
            replacement_id = uuid4().hex
            denied = service.request("run", member_id=member_id, operation_id=replacement_id,
                                     objective="Replacement is not recovery")
            self.assertEqual(denied["reason"], "original_operation_unresolved", denied)
            snapshot = service.request("snapshot")["result"]
            operations = {item["operation_id"]: item for item in snapshot["operations"]}
            self.assertEqual(operations[operation_id]["state"], "unknown")
            self.assertEqual(operations[replacement_id]["state"], "refused")
        with CoreService(self.reopen(), auto_isolate_models=False) as service:
            self.assertEqual(service.request("run", member_id=member_id, operation_id=replacement_id,
                                            objective="Replacement is not recovery"), denied)
            self.assertEqual(service.request("lookup", operation_id=operation_id)["result"]["state"], "unknown")
            args = dict(member_id=member_id, target_operation_id=operation_id)
            review = service.request("model_recovery_check", **args)
            self.assertEqual(review["status"], "known", review)
            self.assertEqual(service.request("read", member_id=member_id)["result"]["generation"], 1)
            confirmed = service.request("model_recovery_fence", **args, operation_id=uuid4().hex,
                                        confirmation=review["result"]["confirmation"])
            self.assertEqual(confirmed["status"], "known", confirmed)
            self.assertEqual(service.request("read", member_id=member_id)["result"]["generation"], 2)
        self.assertEqual(self.model_requests, [])
