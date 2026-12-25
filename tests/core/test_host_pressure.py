"""Offline pressure drill with real service, admission, lifecycle and QEMU journals."""

import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import CoreService
from tests.core import test_runtime


class HostPressureTests(unittest.TestCase):
    setUp = test_runtime.CoreRuntimeTests.setUp
    reopen = test_runtime.CoreRuntimeTests.reopen
    member = test_runtime.CoreRuntimeTests.member
    memory = storage = 512

    def sample(self, root):
        return {"observed_at_ns": time.time_ns(),
                "memory": {"available_bytes": self.memory * 1048576},
                "storage": {"available_bytes": self.storage * 1048576}}

    def manual_pressure(self, member):
        # These drills count successive polls. Keep the startup reading and
        # drive each later sample explicitly, without a racing timer tick.
        service = CoreService(self.core, pressure_stop_members=[member], pressure_sample=self.sample)
        self.enterContext(patch.object(service._pressure, "_loop", return_value=None))
        return service

    def test_low_storage_freezes_before_startup_then_waits_for_measured_headroom(self):
        member = self.member()
        self.storage = 64
        with CoreService(self.core, pressure_sample=self.sample) as service:
            snapshot = service.request("snapshot")["result"]
            self.assertTrue(snapshot["resources"]["admission_frozen"])
            self.assertEqual(snapshot["host_pressure"]["reason"], "storage_pressure")
            self.assertEqual(service.request("run", member_id=member, operation_id=uuid4().hex,
                objective="A new request")["reason"], "host_exhaustion_admission_frozen")
            self.assertEqual(self.core.execute("habitats", "snapshot", {"member_id": member},
                uuid4().hex)["reason"], "host_exhaustion_admission_frozen")
            self.assertEqual(service.request("habitat_snapshot", member_id=member,
                operation_id=uuid4().hex)["reason"], "host_exhaustion_admission_frozen")
            self.assertEqual(service.poll_host_pressure()["reason"], "no_authorized_target")
            self.assertEqual(service.request("habitat", member_id=member)["result"]["habitat_state"], "running")
            self.assertEqual(service.request("resource_admissions_restore", operation_id=uuid4().hex,
                measurement={"source": "operator", "safe_headroom": True,
                             "observed_at_ns": time.time_ns()})["reason"], "host_pressure_release_unconfirmed")
            self.storage = 512
            self.assertEqual(service.poll_host_pressure()["state"], "restored")
            self.assertFalse(self.core.resource_snapshot()["admission_frozen"])
            self.assertEqual(self.model_requests, [])

    def test_escalation_requires_consecutive_breaches_of_the_same_limit(self):
        member = self.member()
        self.memory = 32
        with CoreService(self.core, pressure_stop_members=[member], pressure_sample=self.sample) as service:
            self.memory, self.storage = 512, 32
            self.assertEqual(service.poll_host_pressure()["reason"], "storage_pressure")
            self.assertFalse(self.core.decision_status(member)["result"]["controls"])
            self.assertEqual(service.request("habitat", member_id=member)["result"]["habitat_state"], "running")

    def test_frozen_standalone_local_route_cannot_bypass_service_admission(self):
        member = self.member(bind_account=False)
        self.core.register_local("loopback", model="local-model")
        self.core.bind_model(member, "loopback")
        self.storage = 1
        with CoreService(self.core, pressure_sample=self.sample), patch(
                "reef.brains._impl.chat_tools_model.ChatToolsModel.step",
                return_value=test_runtime.CoreRuntimeTests.final("Unexpected reply")) as model:
            blocked = self.core.brain(member, "run", operation_id=uuid4().hex,
                                      objective="A direct local request")
            self.assertEqual(blocked["reason"], "host_exhaustion_admission_frozen")
            model.assert_not_called()

    def test_original_vm_stop_survives_restart_without_replay_or_assuming_release(self):
        allowed = self.member()
        other = self.member("Other")
        original = self.driver.launches[0].start_id
        attempts = []

        def delayed_stop(allocation, *, authorize):
            self.assertTrue(authorize())
            attempts.append(allocation.start_id)
            raise TimeoutError("Lost QMP reply")

        self.driver.stop = delayed_stop
        self.memory = 128
        options = {"pressure_stop_members": [allowed], "pressure_sample": self.sample}
        with CoreService(self.core, **options) as service:
            self.assertTrue(self.core.resource_snapshot()["admission_frozen"])
            self.assertEqual(attempts, [])
            self.assertEqual(service.poll_host_pressure()["state"], "stopping")
            self.assertEqual(attempts, [original])
            control = self.core.decision_status(allowed)["result"]["controls"][0]
            self.assertEqual(control["situation"], "host_collapse_resource_use")
            self.assertEqual(control["action"], "emergency_stop")
            self.assertFalse(self.core.decision_status(other)["result"]["controls"])
            self.assertEqual(service.poll_host_pressure()["pending_stops"], 1)
        self.memory = 512
        self.driver.runtimes[original] = {"state": "unknown"}
        with CoreService(self.reopen(), **options) as service:
            self.assertEqual(service.poll_host_pressure()["reason"], "release_unconfirmed")
            self.assertTrue(self.core.resource_snapshot()["admission_frozen"])
            self.driver.runtimes[original] = {"state": "stopped"}
            self.assertEqual(service.poll_host_pressure()["state"], "restored")
            self.assertFalse(self.core.resource_snapshot()["admission_frozen"])
            self.assertEqual(attempts, [original])
            self.assertEqual(service.request("habitat", member_id=other)["result"]["habitat_state"], "running")
            self.assertEqual(len(self.driver.launches), 2)

    def test_background_sampling_freezes_without_a_client_and_preserves_independent_control(self):
        member = self.member()
        self.memory = 600
        with CoreService(self.core, pressure_memory_mb=400, pressure_sample=self.sample) as service:
            self.assertFalse(self.core.resource_snapshot()["admission_frozen"])
            self.memory = 399
            deadline = time.monotonic() + 5
            while not self.core.resource_snapshot()["admission_frozen"] and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue(self.core.resource_snapshot()["admission_frozen"])
            self.assertEqual(self.core.execute_decision("emergency_stop", uuid4().hex,
                actor={"kind": "core", "situation": "host_collapse_resource_use"},
                member_id=member, reason="Independent containment", scope="host",
                expires_at_ns=time.time_ns() + 60_000_000_000)["status"], "known")
            self.memory = 600
            self.assertEqual(service.poll_host_pressure()["reason"], "independent_host_freeze")
            self.assertTrue(self.core.resource_snapshot()["admission_frozen"])
            self.assertEqual(service.request("resource_admissions_restore", operation_id=uuid4().hex,
                measurement={"source": "operator", "safe_headroom": True,
                             "observed_at_ns": time.time_ns()})["status"], "known")
            self.assertFalse(self.core.resource_snapshot()["admission_frozen"])

    def test_unavailable_or_stale_measurements_neither_stop_nor_restore(self):
        member = self.member()
        reading = self.sample(self.root)
        reading["storage"]["available_bytes"] = 1
        with CoreService(self.core, pressure_stop_members=[member],
                         pressure_sample=lambda root: dict(reading)) as service:
            self.assertTrue(self.core.resource_snapshot()["admission_frozen"])
            self.assertEqual(service.poll_host_pressure()["state"], "unavailable")
            self.assertEqual(service.request("habitat", member_id=member)["result"]["habitat_state"], "running")
            reading = self.sample(self.root)
            reading["memory"]["available_bytes"] = None
            self.assertEqual(service.poll_host_pressure()["reason"], "host_observation_unavailable")
            reading = self.sample(self.root)
            reading["observed_at_ns"] -= 60_000_000_000
            self.assertEqual(service.poll_host_pressure()["state"], "unavailable")
            self.assertTrue(self.core.resource_snapshot()["admission_frozen"])

    def test_restart_keeps_the_release_floor_without_extending_new_stop_authority(self):
        member = self.member()
        self.memory = 400
        with CoreService(self.core, pressure_memory_mb=512, pressure_sample=self.sample):
            self.assertTrue(self.core.resource_snapshot()["admission_frozen"])
        with CoreService(self.reopen(), pressure_stop_members=[member], pressure_sample=self.sample) as service:
            self.assertEqual(service.poll_host_pressure()["state"], "frozen")
            self.assertEqual(service.request("habitat", member_id=member)["result"]["habitat_state"], "running")
            self.memory = 600
            self.assertEqual(service.poll_host_pressure()["state"], "restored")

    def test_unavailable_guest_during_escalation_cannot_release_a_running_vm(self):
        member = self.member()
        entered, release = threading.Event(), threading.Event()

        def delayed_reply(request):
            entered.set()
            release.wait(5)
            return test_runtime.CoreRuntimeTests.final("Late response")

        self.steps.append(delayed_reply)
        with self.manual_pressure(member) as service:
            try:
                service.request("run", member_id=member, operation_id=uuid4().hex, objective="Wait")
                self.assertTrue(entered.wait(3))
                self.memory = 1
                self.assertEqual(service.poll_host_pressure()["state"], "frozen")
                with patch.object(self.core.habitats, "allocation", side_effect=ValueError("unavailable")):
                    self.assertEqual(service.poll_host_pressure()["state"], "stopping")
            finally:
                release.set()
            deadline = time.monotonic() + 5
            while self.core.resource_snapshot()["occupancy"]["workers"] and time.monotonic() < deadline:
                time.sleep(.01)
            self.assertFalse(self.core.resource_snapshot()["occupancy"]["workers"])
            self.memory = 512
            self.assertEqual(service.request("habitat", member_id=member)["result"]["habitat_state"], "running")
            self.assertEqual(service.poll_host_pressure()["state"], "awaiting_release")
            self.assertTrue(self.core.resource_snapshot()["admission_frozen"])
            self.driver.runtimes[self.driver.launches[0].start_id] = {"state": "stopped"}
            self.assertEqual(service.poll_host_pressure()["state"], "restored")

    def test_restart_can_verify_original_stop_after_the_member_is_removed(self):
        member = self.member()
        self.memory = 32
        with CoreService(self.core, pressure_stop_members=[member], pressure_sample=self.sample) as service:
            self.assertEqual(service.poll_host_pressure()["state"], "stopping")
        self.assertEqual(self.core.remove_member(member, uuid4().hex)["status"], "known")
        self.memory = 512
        with CoreService(self.reopen(), pressure_sample=self.sample) as service:
            self.assertFalse(service.request("snapshot")["result"]["resources"]["admission_frozen"])

    def test_pressure_authority_must_still_be_current_at_qmp_dispatch(self):
        now = time.time_ns()
        self.factories["decision_clock"] = lambda: now
        self.core = self.reopen()
        member = self.member()
        checks = []

        def delayed_stop(allocation, *, authorize):
            nonlocal now
            now += 61 * 10**9
            checks.append(authorize())

        self.driver.stop = delayed_stop
        self.memory = 32
        with CoreService(self.core, pressure_stop_members=[member], pressure_sample=self.sample) as service:
            service.poll_host_pressure()
            self.assertEqual(checks, [False])
            self.assertEqual(service.request("habitat", member_id=member)["result"]["habitat_state"], "running")
            self.assertTrue(self.core.resource_snapshot()["admission_frozen"])

    def test_stopped_vm_does_not_prove_activity_worker_release(self):
        member = self.member()
        entered, release = threading.Event(), threading.Event()

        def delayed_reply(request):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Pressure fixture did not release the provider")
            return test_runtime.CoreRuntimeTests.final("Late provider response")

        self.steps.append(delayed_reply)
        with self.manual_pressure(member) as service:
            try:
                result = service.request("run", member_id=member, operation_id=uuid4().hex,
                                         objective="Observe an interruption")
                self.assertEqual(result["status"], "known", result)
                self.assertTrue(entered.wait(3))
                self.memory = 1
                self.assertEqual(service.poll_host_pressure()["state"], "frozen")
                self.assertEqual(service.poll_host_pressure()["state"], "stopping")
                self.assertEqual(service.request("habitat", member_id=member)["result"]["habitat_state"], "stopped")
                self.memory = 512
                self.assertEqual(service.poll_host_pressure()["state"], "awaiting_release")
                self.assertTrue(self.core.resource_snapshot()["admission_frozen"])
            finally:
                release.set()
            deadline = time.monotonic() + 5
            while self.core.resource_snapshot()["occupancy"]["workers"] and time.monotonic() < deadline:
                time.sleep(.01)
            service.poll_host_pressure()
            self.assertFalse(self.core.resource_snapshot()["admission_frozen"])
