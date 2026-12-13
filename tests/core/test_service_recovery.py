"""Service recovery preserves original operations and private Core contents."""

import json
import os
import select
import signal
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
        first, other = self.member(start=False), self.member("Moss", start=False)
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
        self.assertFalse(self.driver.launches)

    def test_first_chat_group_and_contact_do_not_resolve_a_different_members_unknown_call(self):
        first, other = self.member(start=False), self.member("Moss", start=False)
        original = uuid4().hex

        def lost(request):
            raise ModelStepError("fixture_reply_lost", uncertain=True)

        self.steps.append(lost)
        with CoreService(self.core) as service:
            service.request("run", member_id=first, operation_id=original, objective="Call once")
            self.wait_receipt(service, original, "unknown")
        with CoreService(self.reopen()) as service:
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
        self.assertFalse(self.driver.launches)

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
        member, original, stop_id = self.member(), uuid4().hex, uuid4().hex
        entered, release = threading.Event(), threading.Event()

        def before_send(request):
            entered.set()
            self.assertTrue(release.wait(5))

        self.before_model = before_send
        with CoreService(self.core) as service:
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
        self.assertEqual(self.model_requests, [])

    def wait_receipt(self, service, operation_id, state):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            result = service.request("lookup", operation_id=operation_id)
            if result["status"] == "known" and result["result"]["state"] == state:
                return result["result"]
            time.sleep(.01)
        self.fail("Receipt did not reach " + state + ": " + str(result))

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
        member_id, operation_id = self.member(), uuid4().hex
        self.steps.append(self.final("Confidential model answer"))
        with CoreService(self.core) as service:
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
            self.assertEqual(snapshot["operations"][0]["operation_id"], operation_id)
            self.assertEqual(snapshot["operations"][0]["state"], "settled")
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
        with CoreService(self.core) as service:
            service.request("run", **arguments)
            receipt = self.wait_receipt(service, operation_id, "unknown")
            self.assertEqual(receipt["outcome"]["operation_state"], "unknown")
            self.assertEqual(service.request("run", **arguments)["result"]["state"], "unknown")
            conflict = service.request("run", **{**arguments, "objective": "Changed input"})
            self.assertEqual(conflict["reason"], "operation_conflict")
        with CoreService(self.reopen()) as service:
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
        with CoreService(self.reopen()) as service:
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

    @unittest.skipUnless(sys.platform.startswith("linux") and hasattr(os, "fork"),
                         "Requires Linux process death and inherited controlled I/O")
    def test_process_death_leaves_unknown_receipt_without_automatic_replay(self):
        member_id, operation_id = self.member(), uuid4().hex
        read_pipe, write_pipe = os.pipe()

        def interrupted_model(request):
            os.write(write_pipe, b"model-started")
            threading.Event().wait()

        self.steps.append(interrupted_model)
        child = os.fork()
        if child == 0:
            os.close(read_pipe)
            try:
                with CoreService(self.reopen()) as service:
                    service.request("run", member_id=member_id, operation_id=operation_id,
                                    objective="Original process will be terminated")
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
        with CoreService(self.reopen()) as service:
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
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("run", member_id=member_id, operation_id=replacement_id,
                                            objective="Replacement is not recovery"), denied)
            self.assertEqual(service.request("lookup", operation_id=operation_id)["result"]["state"], "unknown")
        self.assertEqual(self.model_requests, [])
