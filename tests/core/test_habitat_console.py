"""Exercise operator hardware changes without a live model or a real VM."""

import threading
import time
import unittest
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_runtime, test_service_lifecycle, test_service_recovery


class HardwareAdvisor:
    def __init__(self):
        self.requests = []
        self.choice = "append"
        self.before_reply = lambda: None

    def evaluate(self, projection, candidates, **binding):
        self.requests.append((projection, candidates, binding))
        self.before_reply()
        return {"status": "selected", "candidate_id": self.choice, "reason": "fixture_choice"}


class HabitatConsoleTests(unittest.TestCase):
    setUp = test_runtime.CoreRuntimeTests.setUp
    reopen = test_runtime.CoreRuntimeTests.reopen
    member = test_runtime.CoreRuntimeTests.member
    wait_receipt = test_service_recovery.CoreServiceRecoveryTests.wait_receipt
    serving = test_service_lifecycle.CoreServiceLifecycleTests.serving

    def mutation(self, service, action, **settings):
        op = uuid4().hex
        response = service.request(action, operation_id=op, **settings)
        self.assertEqual(response["status"], "known", response)
        return self.wait_receipt(service, op, "settled")

    def test_human_sets_hardware_at_birth_and_appends_once_without_a_model(self):
        with CoreService(self.core) as service:
            birth = uuid4().hex
            service.request("birth_submit", request_id=birth, intent="create_member")
            committed = service.request("birth_approve", request_id=birth, operation_id=uuid4().hex)
            member = committed["result"]["member_id"]
            view = service.request("habitat", member_id=member)["result"]
            self.assertEqual(view["defaults"], {"vcpus": 1, "memory_mb": 1024, "disk_mb": 32})
            self.assertFalse(view["decision_model_configured"])
            for action, args in (("habitat_suggest", {}), ("habitat_apply_suggestion", {"operation_id": uuid4().hex})):
                denied = service.request(action, member_id=member, **args)
                self.assertEqual(denied["reason"], "decision_model_not_configured")
            allocated = self.mutation(service, "allocate", member_id=member, memory_mb=768, vcpus=2, disk_mb=40)
            self.assertEqual(allocated["outcome"]["operation_state"], "completed", allocated)
            change = {"member_id": member, "memory_mb": 1536, "append_disk_mb": 48}
            receipt = self.mutation(service, "habitat_configure", **change)
            self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
            repeated = service.request("habitat_configure", **change, operation_id=receipt["operation_id"])
            self.assertEqual(repeated["result"], receipt)
            conflict = service.request("habitat_configure", **change, vcpus=3, operation_id=receipt["operation_id"])
            self.assertEqual(conflict["reason"], "operation_conflict")
            for fields in ({}, {"vcpus": True}, {"disk_mb": 48}, {"append_disk_mb": -1}, {"delete_disk": 1}):
                refused = service.request("habitat_configure", member_id=member, operation_id=uuid4().hex, **fields)
                self.assertEqual(refused["reason"], "invalid_service_request", refused)
            view = service.request("habitat", member_id=member)["result"]
            self.assertEqual((view["habitat_state"], view["vcpus"], view["memory_mb"]), ("ready", 2, 1536))
            self.assertEqual(view["disk_bytes"], 40 * 1048576)
            self.assertEqual(view["data_disk_bytes"], [48 * 1048576])
            self.assertNotIn(str(self.root), str(view))
            self.assertEqual(self.driver.launches, [])

    def test_suggestion_is_read_only_and_explicit_delegation_rechecks_the_original(self):
        member = self.member(start=False, bind_account=False)
        self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
        advisor = HardwareAdvisor()
        self.factories["decision_model"] = advisor
        core = self.reopen()
        with self.serving(core) as (_, service):
            response = service.request("habitat_suggest", member_id=member)
            self.assertEqual(response["result"]["settings"], {"append_disk_mb": 32})
            self.assertEqual(service.request("habitat", member_id=member)["result"]["data_disk_bytes"], [])
            for private in (member, "Private member note", str(self.root), "private-core-credential"):
                self.assertNotIn(private, str(advisor.requests))
            receipt = self.mutation(service, "habitat_apply_suggestion", member_id=member)
            self.assertEqual(receipt["outcome"]["operation_state"], "completed", receipt)
            repeated = service.request("habitat_apply_suggestion", member_id=member, operation_id=receipt["operation_id"])
            self.assertEqual(repeated["result"], receipt)
            self.assertEqual(len(advisor.requests), 2)
            advisor.choice = "keep"
            unchanged = self.mutation(service, "habitat_apply_suggestion", member_id=member)
            self.assertEqual(unchanged["outcome"]["operation_state"], "unchanged")
            advisor.choice = "append"
            repeated = service.request("habitat_apply_suggestion", member_id=member,
                                       operation_id=unchanged["operation_id"])
            self.assertEqual(repeated["result"], unchanged)
            self.assertEqual(len(advisor.requests), 3)
            advisor.choice = "erase"
            invalid = self.mutation(service, "habitat_apply_suggestion", member_id=member)
            self.assertEqual(invalid["outcome"]["status"], "rejected")
            advisor.choice = "append"
            advisor.before_reply = lambda: core.execute("habitats", "configure", {
                "member_id": member, "vcpus": 2}, uuid4().hex)
            stale = self.mutation(service, "habitat_apply_suggestion", member_id=member)
            self.assertEqual(stale["outcome"]["reason"], "habitat_configuration_changed", stale)
            view = service.request("habitat", member_id=member)["result"]
            self.assertEqual(view["data_disk_bytes"], [32 * 1048576])
            self.assertEqual(view["vcpus"], 2)
            self.assertEqual(self.driver.launches, [])

    def test_running_vm_and_termination_hold_cannot_be_bypassed_through_the_console(self):
        member = self.member()
        denied = self.core.execute("habitats", "configure", {"member_id": member, "vcpus": 2}, uuid4().hex)
        self.assertEqual(denied["reason"], "stopped_habitat_required")
        self.core.execute("habitats", "stop", {"member_id": member}, uuid4().hex)
        stage = self.core.execute_decision("termination_stage_a", uuid4().hex, actor={"kind": "human"},
                                           member_id=member, intent="terminate")
        self.assertEqual(stage["status"], "known", stage)
        refused = self.core.execute("habitats", "configure", {"member_id": member, "vcpus": 2}, uuid4().hex)
        self.assertEqual(refused["reason"], "member_execution_held")

    def test_pressure_during_delegation_invalidates_advice_but_keeps_human_reads(self):
        member = self.member(start=False, bind_account=False)
        advisor = HardwareAdvisor()
        advisor.choice = "baseline"
        entered, release = threading.Event(), threading.Event()

        def wait_for_pressure():
            entered.set()
            release.wait(5)

        advisor.before_reply = wait_for_pressure
        self.factories["decision_model"] = advisor
        core = self.reopen()
        memory_mb = 512

        def sample(root):
            return {"observed_at_ns": time.time_ns(), "memory": {"available_bytes": memory_mb * 1048576},
                    "storage": {"available_bytes": 512 * 1048576}}

        with CoreService(core, pressure_sample=sample) as service:
            op = uuid4().hex
            try:
                for _ in range(2):
                    accepted = service.request("habitat_apply_suggestion", member_id=member, operation_id=op)
                    self.assertEqual(accepted["status"], "known", accepted)
                    self.assertTrue(entered.wait(2))
                memory_mb = 32
                self.assertEqual(service.poll_host_pressure()["state"], "frozen")
                advice = service.request("habitat_suggest", member_id=member)
                self.assertEqual(advice["reason"], "host_exhaustion_admission_frozen")
            finally:
                release.set()
            receipt = self.wait_receipt(service, op, "settled")
            self.assertEqual(receipt["outcome"]["reason"], "host_exhaustion_admission_frozen")
            self.assertEqual(len(advisor.requests), 1)
            hardware = service.request("habitat", member_id=member)
            self.assertEqual(hardware["status"], "known")
            self.assertEqual(hardware["result"]["habitat_state"], "unavailable")
