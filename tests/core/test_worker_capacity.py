"""Deployment checks and live worker limits through the trusted Core interface."""

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import Core
from reef.core._impl import measurements
from tests.core import test_optional_model, test_runtime
from tests.habitats._image import raw_image


def host(cpus=8, free_mb=8192):
    return {"observed_at_ns": 1000, "cpu_count": cpus, "cpu_source": "fixture",
            "memory": {"available_bytes": None if free_mb is None else free_mb * 1048576},
            "storage": {"available_bytes": 1024**3}}


class WorkerCapacityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Core.provision(Path(folder.name) / "core", image=raw_image(folder.name),
                                   disk_mb=32, principal="operator")
        self.core = self.reopen()
        sample = patch("reef.core._impl.measurements.observe_host", return_value=host())
        self.sample = sample.start()
        self.addCleanup(sample.stop)

    def reopen(self):
        return Core(self.root, principal="operator", host_boot=str(uuid4()))

    def test_legacy_commitment_provider_keeps_its_full_memory_charge(self):
        def commitments(context, *, status_stopped=None):
            return [(2048, 1)]

        with patch.object(self.core.habitats, "runtime_commitments", commitments):
            report, _ = self.core._capacity({"worker_slots": 8}, 0)
        self.assertNotIn("qemu_capacity_unknown", report["limiting_reasons"])
        self.assertEqual(report["calculation"]["memory"]["runtime_commitments"], 2048)
        self.assertEqual(report["calculation"]["memory"]["resident_credit"], 0)
        self.assertGreater(report["available_slots"], 0)

    def test_two_cpu_host_requires_measured_residency_and_explicit_cpu_sharing(self):
        from reef.core._impl.worker_capacity import assess, validate_peaks

        measured = host(cpus=2, free_mb=2048)
        measured["memory"]["total_bytes"] = 4096 * 1048576
        split = validate_peaks({"host_millicpus": 500, "worker_millicpus": 500})

        def live(peaks, resident):
            return assess(measured, self.core.profile, None, peaks=peaks, commitments=[(2048, 1, resident)])

        self.assertEqual(live({}, 0)["limits"], {"cpu": 0, "memory": 0, "permits": 127})
        self.assertEqual(live({}, 2048)["available_slots"], 0)
        self.assertEqual(live(split, 383)["available_slots"], 0)
        report = live(split, 384)
        self.assertEqual(report["available_slots"], 1)
        self.assertEqual(report["calculation"]["cpu"]["unit"], "millicpus")
        self.assertEqual(report["calculation"]["memory"]["resident_credit"], 384)
        self.assertEqual(live({**split, "model_cpus": 1}, 2048)["available_slots"], 0)
        self.assertEqual(assess(measured, self.core.profile, (2048, 1), peaks=split,
                                launching=True, occupied=1)["available_slots"], 0)
        measured["memory"]["cgroup_available_bytes"] = 2048 * 1048576
        self.assertEqual(live(split, 2048)["available_slots"], 0)
        for invalid in ({"host_millicpus": True}, {"host_millicpus": 0}, {"worker_millicpus": 1001},
                        {"host_cpus": 1, "host_millicpus": 500}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_peaks(invalid)

    def test_measurement_preserves_fractional_cpu_policy_and_charges_worker_floor(self):
        self.sample.return_value = host(cpus=2, free_mb=4096)
        peaks = {"host_millicpus": 500, "worker_millicpus": 500}
        outcome = self.core.measure_resources(uuid4().hex, peaks=peaks)
        self.assertEqual(outcome["capacity"]["usable_slots"], 3)
        self.assertEqual(self.reopen().resource_snapshot()["capacity"]["usable_slots"], 3)

    def test_preflight_reports_cpu_and_memory_peaks_without_granting_workers(self):
        current = self.core.resource_snapshot()
        self.assertEqual(current["capacity"]["available_slots"], 0)
        self.assertIn("resource_supply_unconfigured", current["capacity"]["limiting_reasons"])
        peaks = {"host_memory_mb": 1024, "laya_memory_mb": 2048, "model_memory_mb": 1024,
                 "vm_memory_mb": 1536, "laya_cpus": 1, "model_cpus": 1, "vm_cpus": 1}
        report = self.core.check_resources(peaks=peaks)["result"]
        self.assertEqual(report["limits"]["cpu"], 3)
        self.assertEqual(report["limits"]["memory"], 2)
        self.assertEqual(report["calculation"]["memory"], {
            "unit": "MiB", "observed": 8192, "host_reserve": 1024, "laya_reserve": 2048,
            "runtime_commitments": 0, "occupied_workers": 0, "remaining": 5120, "per_slot": 2560})
        self.assertEqual(report["calculation"]["cpu"]["remaining"], 6)
        self.assertEqual(report["available_slots"], 2)
        self.assertEqual(report["limiting_reasons"], ["host_memory_capacity"])
        self.assertIsNone(self.core.resource_snapshot()["supply"])
        self.sample.return_value = host(cpus=1)
        limited = self.core.check_resources()["result"]
        self.assertEqual(limited["available_slots"], 0)
        self.assertIn("host_cpu_capacity", limited["limiting_reasons"])

    def test_manual_permits_cannot_bypass_live_limits_or_revive_a_denial(self):
        self.core.configure_resources({"worker_slots": 64, "reserve_slots": 0, "observed_at_ns": 1,
                                       "source": "operator"}, uuid4().hex)
        ledger = self.core._resources
        member, original = uuid4().hex, uuid4().hex
        grant = ledger.admit_api_key(member, original, connection_id="local")
        self.assertEqual(grant["status"], "known", grant)
        ledger.finish(original, "held", worker_quiescent=True)
        self.sample.return_value = host(free_mb=100)
        self.assertEqual(ledger.resume(original, uuid4().hex)["reason"], "host_memory_capacity")
        self.sample.return_value = host(cpus=1)
        denied, second = uuid4().hex, uuid4().hex
        demand = [{"member_id": second, "operation_id": denied,
                   "admission": "api_key", "connection_id": "local"}]
        self.assertEqual(ledger.preview(demand)["excluded"][0]["reason"], "host_cpu_capacity")
        reply = ledger.admit_api_key(second, denied, connection_id="local")
        self.assertEqual(reply["reason"], "host_cpu_capacity")
        self.sample.return_value = host()
        self.assertEqual(ledger.admit_api_key(second, denied, connection_id="local"), reply)
        self.assertEqual(ledger.resume(original, uuid4().hex)["status"], "known")

    def test_calibration_persists_and_replays_only_the_original_measurement(self):
        operation = uuid4().hex
        peaks = {"worker_slots": 5, "reserve_slots": 2, "model_memory_mb": 512}
        outcome = self.core.measure_resources(operation, peaks=peaks)
        self.assertEqual(outcome["status"], "known")
        self.assertEqual(outcome["capacity"]["available_slots"], 3)
        self.assertEqual(outcome["result"]["supply"]["worker_slots"], 5)
        self.sample.return_value = host(free_mb=1700)
        reopened = self.reopen()
        self.assertEqual(reopened.measure_resources(operation, peaks=peaks), outcome)
        self.assertEqual(reopened.measure_resources(operation)["reason"], "operation_conflict")
        current = reopened.resource_snapshot()["capacity"]
        # The persisted 512 MiB model peak applies to each new worker. No
        # 1024 MiB VM is running merely because it was in the deployment plan.
        self.assertEqual(current["available_slots"], 2)
        self.assertEqual(current["limiting_reasons"], ["host_memory_capacity"])
        self.sample.return_value = host(free_mb=767)
        self.assertEqual(reopened.resource_snapshot()["capacity"]["available_slots"], 0)
        self.sample.return_value = host(free_mb=None)
        unknown = reopened.measure_resources(uuid4().hex)
        self.assertEqual(unknown["reason"], "host_capacity_unknown")
        self.assertEqual(reopened.resource_snapshot()["supply"], outcome["result"]["supply"])
        for peaks in ({"host_cpus": False}, {"laya_memory_mb": -1}, {"reserve_slots": 0},
                      {"worker_slots": 1, "reserve_slots": 2}, {"force": True}):
            with self.subTest(peaks=peaks), self.assertRaises(ValueError):
                reopened.measure_resources(uuid4().hex, peaks=peaks)

    def test_change_in_capacity_during_selection_prevents_a_grant(self):
        sample = self.sample

        class Decision:
            def evaluate(self, projection, candidates, **binding):
                sample.return_value = host(cpus=1)
                return {"status": "selected", "candidate_id": candidates[0]["id"], "reason": "selected"}

        core = Core(self.root, principal="operator", host_boot=str(uuid4()), decision_model=Decision())
        core.measure_resources(uuid4().hex)
        demands = [{"member_id": uuid4().hex, "operation_id": uuid4().hex,
                    "admission": "api_key", "connection_id": "local"} for _ in range(2)]
        result = core._resources.allocate(demands, uuid4().hex)
        self.assertEqual(result["reason"], "host_cpu_capacity", result)
        self.assertEqual(core.resource_snapshot()["occupancy"]["workers"], 0)


class LaunchCapacityTests(unittest.TestCase):
    setUp = test_runtime.CoreRuntimeTests.setUp
    member = test_runtime.CoreRuntimeTests.member
    reopen = test_runtime.CoreRuntimeTests.reopen

    def test_standalone_local_model_cannot_start_when_memory_is_exhausted(self):
        member = self.member(bind_account=False)
        self.core.register_local("loopback", model="local-model")
        self.core.bind_model(member, "loopback")
        with patch.object(measurements, "observe_host", return_value=host(free_mb=64)), patch(
                "reef.brains.ChatToolsModel.step",
                return_value=test_runtime.CoreRuntimeTests.final("Unexpected reply")) as model:
            denied = self.core.brain(member, "run", operation_id=uuid4().hex, objective="A local request")
            self.assertEqual(denied["reason"], "host_memory_capacity", denied)
            model.assert_not_called()

    def test_unstarted_hardware_does_not_block_another_members_local_activity(self):
        member = self.member(bind_account=False)
        other = self.member(start=False, bind_account=False)
        self.core.register_local("loopback", model="local-model")
        self.core.bind_model(member, "loopback")
        args = {"member_id": other, "memory_mb": 8192}

        def interrupt(event):
            if event == "allocation_intent":
                raise RuntimeError("pending before disk creation")

        with patch.object(self.core.habitats, "checkpoint", side_effect=interrupt):
            result = self.core.execute("habitats", "allocate", args, uuid4().hex)
        self.assertEqual(result["status"], "unknown")
        core = self.reopen()
        self.assertEqual(core.resource_snapshot()["capacity"]["available_slots"], 2)
        self.assertEqual(core.habitat_capacity()["habitats"]["preparing"], 1)
        with patch("reef.brains.ChatToolsModel.step",
                   return_value=test_runtime.CoreRuntimeTests.final("Local approval")) as model:
            outcome = core.brain(member, "run", operation_id=uuid4().hex, objective="Existing activity")
            self.assertEqual(outcome["result"]["operation_state"], "completed", outcome)
            model.assert_called_once()
        self.assertEqual(len(self.driver.launches), 1)

    def test_ready_and_stopped_hardware_only_counts_toward_deployment_and_its_own_start(self):
        member = self.member(bind_account=False)
        other = self.member(start=False, bind_account=False)
        self.core.register_deepseek("remote")
        self.core.model_access("remote").set_key("fixture-offline")
        self.core.bind_model(member, "remote")
        args = {"member_id": other}
        self.core.execute("habitats", "allocate", {**args, "memory_mb": 8192}, uuid4().hex)
        self.assertEqual(self.core.check_resources()["result"]["available_slots"], 0)
        self.assertEqual(self.core.resource_snapshot()["capacity"]["available_slots"], 2)
        self.assertEqual(self.core.execute("habitats", "start", args, uuid4().hex)["reason"], "host_memory_capacity")
        with patch("reef.brains.DeepSeekResponsesModel.step",
                   return_value=test_runtime.CoreRuntimeTests.final("API approval")) as model:
            outcome = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Existing activity")
            self.assertEqual(outcome["result"]["operation_state"], "completed", outcome)
            model.assert_called_once()
        with patch.object(measurements, "observe_host", return_value=host(free_mb=12000)):
            started = self.core.execute("habitats", "start", args, uuid4().hex)
            self.assertEqual(started["status"], "known", started)
        vm = self.driver.runtimes[started["result"]["habitat"]["start_id"]]
        for state in ("running", "unknown"):
            vm["state"] = state
            capacity = self.core.resource_snapshot()["capacity"]
            self.assertEqual(capacity["available_slots"], 0)
            self.assertIn("host_memory_capacity", capacity["limiting_reasons"])
        vm["state"] = "stopped"
        self.assertEqual(self.core.resource_snapshot()["capacity"]["available_slots"], 2)
        self.assertEqual(self.core.habitat_capacity()["ports"]["assigned_blocks"], 2)

    def test_calibration_does_not_turn_an_idle_guests_peak_into_a_permanent_worker_ceiling(self):
        member = self.member(start=False, bind_account=False)
        args = {"member_id": member, "memory_mb": 8192}
        self.assertEqual(self.core.execute("habitats", "allocate", args, uuid4().hex)["status"], "known")
        self.assertEqual(self.core.check_resources()["result"]["available_slots"], 0)
        op, demand = uuid4().hex, {"worker_slots": 3, "reserve_slots": 1}
        measured = self.core.measure_resources(op, peaks=demand)
        self.assertEqual(measured["result"]["supply"]["worker_slots"], 3)
        reopened = self.reopen()
        self.assertEqual(reopened.measure_resources(op, peaks=demand), measured)
        self.assertEqual(reopened.resource_snapshot()["capacity"]["available_slots"], 2)
        self.assertEqual(reopened.check_resources()["result"]["available_slots"], 0)
        self.assertEqual(reopened.execute("habitats", "start", {"member_id": member}, uuid4().hex)["reason"],
                         "host_memory_capacity")

    def test_vm_configuration_updates_capacity_and_launch_rechecks_before_dispatch(self):
        member = self.member(start=False)
        args = {"member_id": member}
        self.core.execute("habitats", "allocate", {**args, "vcpus": 3, "memory_mb": 3072}, uuid4().hex)
        with patch.object(measurements, "observe_host", return_value=host(cpus=3)) as sample:
            self.assertEqual(self.core.check_resources()["result"]["available_slots"], 0)
            denied = self.core.execute("habitats", "start", args, uuid4().hex)
            self.assertEqual(denied["reason"], "host_cpu_capacity", denied)
            sample.return_value = host(free_mb=3072)
            denied = self.core.execute("habitats", "start", args, uuid4().hex)
            self.assertEqual(denied["reason"], "host_memory_capacity", denied)
            self.assertFalse(self.driver.launches)
            sample.return_value = host()
            operation = uuid4().hex
            started = self.core.execute("habitats", "start", args, operation)
            self.assertEqual(started["status"], "known", started)
            sample.return_value = host(free_mb=1)
            self.assertEqual(self.core.execute("habitats", "start", args, operation)["status"], "known")
            self.assertEqual(len(self.driver.launches), 1)


@unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0,
                     "The operator CLI requires non-root Linux")
class CapacityCommandTests(unittest.TestCase):
    invoke = test_optional_model.OptionalModelCommandTests.invoke

    def test_preflight_and_measurement_use_the_same_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root, peaks = Path(folder) / "core", Path(folder) / "peaks.json"
            peaks.write_text(json.dumps({"worker_slots": 1}), encoding="utf-8")
            self.invoke(root, "init", "--image", str(raw_image(folder)), "--disk-mb", "32")
            report = self.invoke(root, "check-resources", "--peaks", str(peaks))["result"]
            self.assertEqual(report["available_slots"], 0)
            self.assertIn("worker_supply", report["limiting_reasons"])
            self.assertIsNone(self.invoke(root, "resources")["result"]["supply"])
            result = self.invoke(root, "measure-resources", "--peaks", str(peaks), "--operation-id", uuid4().hex)
            self.assertEqual(result["result"]["supply"]["reserve_slots"], 1)
            self.assertEqual(self.invoke(root, "resources")["result"]["capacity"]["available_slots"], 0)

    def test_process_and_ancestor_cgroup_quota_are_both_respected(self):
        with tempfile.TemporaryDirectory() as folder:
            parent = Path(folder)
            child = parent / "core"
            child.mkdir()
            (parent / "memory.max").write_text("1048576")
            (parent / "memory.current").write_text("262144")
            (child / "memory.max").write_text("max")
            (child / "cpu.max").write_text("150000 100000")
            with patch.object(measurements, "_cgroup_directories", return_value=[child, parent]):
                result = measurements.observe_host(parent)
            self.assertEqual(result["cpu_count"], 1)
            self.assertEqual(result["memory"]["available_bytes"], 786432)
