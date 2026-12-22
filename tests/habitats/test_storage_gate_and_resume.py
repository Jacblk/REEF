"""95% storage gate with emergency cleanup slot, own-blocks accounting, and QMP cont resume."""

from collections import namedtuple
from contextlib import contextmanager
from dataclasses import replace
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.habitats._impl import copy_space
from reef.habitats._impl.qemu import LinuxQemuDriver
from tests.habitats.test_manager import HabitatFixture


_DiskUsage = namedtuple("_DiskUsage", ("total", "used", "free"))


class _ResumableDriver:
    """Substitute habitat driver supporting io-error pause and QMP cont resume."""

    def __init__(self):
        self.launches = []
        self.stops = []
        self.resumes = []
        self.processes = {}
        self.resume_re_pauses = False

    def launch(self, allocation, *, authorize):
        if authorize() is not True:
            raise PermissionError("Launch authorization denied")
        self.launches.append(allocation)
        identity = {"pid": 5000 + len(self.launches), "process_start": str(len(self.launches)),
                    "host_boot": "fixture-boot"}
        self.processes[allocation.start_id] = {"state": "running", **identity}
        return identity

    def observe(self, allocation):
        return dict(self.processes.get(allocation.start_id, {"state": "unknown"}))

    def stop(self, allocation, *, authorize, force=False):
        if authorize() is not True:
            raise PermissionError("Stop authorization denied")
        self.stops.append((allocation.start_id, force))
        self.processes[allocation.start_id] = {"state": "stopped"}
        return {"state": "stopped"}

    def resume(self, allocation, *, authorize):
        if authorize() is not True:
            raise PermissionError("Resume authorization denied")
        self.resumes.append(allocation.start_id)
        current = dict(self.processes.get(allocation.start_id, {"state": "unknown"}))
        if not current.get("io_error"):
            raise ValueError("habitat_not_io_error")
        if self.resume_re_pauses:
            return current
        resumed = {k: v for k, v in current.items() if k not in {"reason", "io_error"}}
        resumed["state"] = "running"
        self.processes[allocation.start_id] = resumed
        return dict(resumed)


class _FakeQmp:
    def __init__(self, *, status, on_command):
        self.identity = {"pid": 6161, "process_start": "7", "host_boot": "fixture-boot"}
        self._status = status
        self._on_command = on_command

    def command(self, name):
        self._on_command(name)
        if name == "query-status":
            return dict(self._status)
        return {}


class StorageGateAndResumeTests(HabitatFixture):
    def setUp(self):
        super().setUp()
        self.driver = _ResumableDriver()
        self.manager = self.make_manager()
        self.session = self.make_session(self.manager)

    def _request(self, action, *, member_id=None, **arguments):
        req = self.command(action, member_id or self.member)
        req["arguments"].update(arguments)
        return req

    def test_capacity_reports_own_allocated_blocks_and_filesystem_pressure(self):
        self.allocate()
        with patch("shutil.disk_usage", return_value=_DiskUsage(total=100 * 1024**3, used=60 * 1024**3, free=40 * 1024**3)):
            cap = self.manager.capacity(self.context)
        storage = cap["storage"]
        self.assertIsInstance(storage["own_allocated_bytes"], int)
        self.assertGreaterEqual(storage["own_allocated_bytes"], 0)
        self.assertEqual(storage["filesystem_total_bytes"], 100 * 1024**3)
        self.assertEqual(storage["filesystem_free_bytes"], 40 * 1024**3)
        self.assertAlmostEqual(storage["filesystem_used_ratio"], 0.6, places=6)
        self.assertEqual(storage["storage_threshold_ratio"], copy_space.STORAGE_BLOCK_RATIO)
        self.assertFalse(storage["storage_threshold_exceeded"])

    def test_ninety_five_percent_threshold_blocks_allocations_appends_and_second_start_with_cleanup_slot(self):
        second = self.create_member()
        # Allocate both members while storage is healthy (<95%).
        self.allocate(self.member)
        self.allocate(second)

        # Simulate host filesystem at 96% used (4 GiB free out of 100 GiB).
        full_96 = _DiskUsage(total=100 * 1024**3, used=96 * 1024**3, free=4 * 1024**3)
        with patch("shutil.disk_usage", return_value=full_96):
            # 1. New allocation for a third member is blocked.
            third = self.create_member()
            blocked_alloc = self.session.execute("habitats", self._request("allocate", member_id=third))
            self.assertEqual(blocked_alloc["status"], "rejected", blocked_alloc)
            self.assertEqual(blocked_alloc["reason"], "habitat_storage_threshold_exceeded")

            # 2. Appending a new data disk is blocked, while lowering memory offline stays allowed.
            blocked_disk = self.session.execute("habitats", self._request("configure", append_disk_mb=32))
            self.assertEqual(blocked_disk["status"], "rejected", blocked_disk)
            self.assertEqual(blocked_disk["reason"], "habitat_storage_threshold_exceeded")
            allowed_mem = self.session.execute("habitats", self._request("configure", memory_mb=256))
            self.assertEqual(allowed_mem["status"], "known", allowed_mem)

            # 3. With zero VMs running, the single emergency cleanup start slot is admitted.
            first_start = self.session.execute("habitats", self._request("start", member_id=self.member))
            self.assertEqual(first_start["status"], "known", first_start)
            self.assertEqual(first_start["result"]["habitat"]["state"], "running")

            # 4. While that 1 VM is running, a second VM start is blocked.
            second_start = self.session.execute("habitats", self._request("start", member_id=second))
            self.assertEqual(second_start["status"], "rejected", second_start)
            self.assertEqual(second_start["reason"], "habitat_storage_threshold_exceeded")
            self.assertTrue(second_start["result"]["emergency_cleanup_slot_occupied"])
            self.assertEqual(second_start["result"]["live_habitats"], 1)

            # 5. Even if the 1st VM pauses in io-error, it still occupies the cleanup slot.
            first_vm = self.driver.launches[0]
            self.driver.processes[first_vm.start_id].update(state="unknown", reason="qemu_io_error", io_error=True)
            still_blocked = self.session.execute("habitats", self._request("start", member_id=second))
            self.assertEqual(still_blocked["status"], "rejected", still_blocked)
            self.assertEqual(still_blocked["reason"], "habitat_storage_threshold_exceeded")

            # 6. Once the 1st VM is stopped, the 2nd VM can claim the single emergency cleanup start slot.
            stopped = self.session.execute("habitats", self._request("stop", member_id=self.member, force=True))
            self.assertEqual(stopped["status"], "known", stopped)
            self.assertEqual(stopped["result"]["habitat"]["state"], "stopped")
            emergency_second = self.session.execute("habitats", self._request("start", member_id=second))
            self.assertEqual(emergency_second["status"], "known", emergency_second)
            self.assertEqual(emergency_second["result"]["habitat"]["state"], "running")

    def test_linux_driver_resume_qmp_cont_sequences(self):
        self.allocate()
        self.start()
        vm = self.driver.launches[0]
        io_vm = replace(vm, state="unknown", io_error=True)
        driver = LinuxQemuDriver(timeout_seconds=0.05)

        # 1. Happy path: query-status=io-error -> cont -> observe=running.
        commands = []
        state = {"status": "io-error", "running": False}

        @contextmanager
        def fake_qmp(_allocation, timeout=None):
            def on_cmd(name):
                commands.append(name)
                if name == "cont":
                    state.update(status="running", running=True)
            yield _FakeQmp(status=state, on_command=on_cmd)

        with patch.object(driver, "_qmp", fake_qmp):
            resumed = driver.resume(io_vm, authorize=lambda: True)
        self.assertEqual(resumed["state"], "running")
        self.assertEqual(commands, ["query-status", "cont", "query-status"])

        # 2. Non-io-error paused state refuses without sending cont.
        commands.clear()
        state.update(status="paused", running=False)
        with patch.object(driver, "_qmp", fake_qmp):
            with self.assertRaises(ValueError) as ctx:
                driver.resume(io_vm, authorize=lambda: True)
        self.assertEqual(str(ctx.exception), "habitat_not_io_error")
        self.assertEqual(commands, ["query-status"])

        # 3. Revoked authority raises PermissionError without sending cont.
        commands.clear()
        state.update(status="io-error", running=False)
        with patch.object(driver, "_qmp", fake_qmp):
            with self.assertRaises(PermissionError):
                driver.resume(io_vm, authorize=lambda: False)
        self.assertEqual(commands, ["query-status"])

        # 4. Immediate re-pause on ENOSPC returns io_error=True without waiting out timeout.
        commands.clear()

        @contextmanager
        def sticky_io_error_qmp(_allocation, timeout=None):
            yield _FakeQmp(status={"running": False, "status": "io-error"}, on_command=commands.append)

        with patch.object(driver, "_qmp", sticky_io_error_qmp):
            re_paused = driver.resume(io_vm, authorize=lambda: True)
        self.assertTrue(re_paused["io_error"])
        self.assertEqual(re_paused["reason"], "qemu_io_error")
        self.assertEqual(commands, ["query-status", "cont", "query-status"])

    def test_manager_resume_enforces_space_handles_re_pause_and_reconciles(self):
        self.allocate()
        self.start()
        vm = self.driver.launches[0]

        # Running VM cannot be resumed (rejected before reservation).
        not_paused = self.session.execute("habitats", self._request("resume"))
        self.assertEqual(not_paused["status"], "rejected")
        self.assertEqual(not_paused["reason"], "habitat_not_io_error")

        # Pause VM on io-error.
        self.driver.processes[vm.start_id].update(state="unknown", reason="qemu_io_error", io_error=True)

        # Above 95% storage blocks resume before reservation.
        full_96 = _DiskUsage(total=100 * 1024**3, used=96 * 1024**3, free=4 * 1024**3)
        with patch("shutil.disk_usage", return_value=full_96):
            over_threshold = self.session.execute("habitats", self._request("resume"))
        self.assertEqual(over_threshold["status"], "rejected")
        self.assertEqual(over_threshold["reason"], "habitat_storage_threshold_exceeded")

        # Below 95% but below default 256 MiB floor also blocks resume with shortfall_bytes.
        tiny_vol = _DiskUsage(total=1024 * 1024**2, used=900 * 1024**2, free=124 * 1024**2)
        with patch("shutil.disk_usage", return_value=tiny_vol):
            low_floor = self.session.execute("habitats", self._request("resume"))
        self.assertEqual(low_floor["status"], "rejected")
        self.assertEqual(low_floor["reason"], "habitat_disk_space_insufficient")
        self.assertEqual(low_floor["result"]["shortfall_bytes"], (256 - 124) * 1024**2)

        # Space reclaimed, but guest immediately re-trips ENOSPC -> settles failed cleanly.
        healthy = _DiskUsage(total=100 * 1024**3, used=50 * 1024**3, free=50 * 1024**3)
        self.driver.resume_re_pauses = True
        with patch("shutil.disk_usage", return_value=healthy):
            first_try = self._request("resume")
            failed = self.session.execute("habitats", first_try)
        self.assertEqual(failed["status"], "known", failed)
        self.assertEqual(failed["result"]["operation_state"], "failed")
        self.assertEqual(failed["result"]["reason"], "qemu_io_error")
        self.assertTrue(failed["result"]["habitat"]["io_error"])

        # Follow-up resume with fresh operation_id succeeds once disk is clear, and replays/reconciles cleanly.
        self.driver.resume_re_pauses = False
        with patch("shutil.disk_usage", return_value=healthy):
            second_try = self._request("resume")
            resumed = self.session.execute("habitats", second_try)
        self.assertEqual(resumed["status"], "known", resumed)
        self.assertEqual(resumed["result"]["operation_state"], "completed")
        self.assertEqual(resumed["result"]["habitat"]["state"], "running")
        self.assertFalse(resumed["result"]["habitat"]["io_error"])

        fresh = self.make_manager()
        fresh_session = self.make_session(fresh)
        self.assertEqual(fresh_session.execute("habitats", second_try), resumed)
        self.assertEqual(fresh_session.lookup(resumed["operation"]), resumed)
        reconciled = fresh.reconcile_change(self.context, self.member, second_try["operation_id"], "resume")
        self.assertEqual(reconciled.status, "known", reconciled)
        self.assertEqual(reconciled.result["request"], {"member_id": self.member})
        self.assertEqual(reconciled.result["outcome"]["operation_state"], "completed")

    def test_manager_resume_unsettled_intent_reconciles_and_rejects_unsupported_driver(self):
        self.allocate()
        self.start()
        vm = self.driver.launches[0]
        self.driver.processes[vm.start_id].update(state="unknown", reason="qemu_io_error", io_error=True)

        # Simulate a crash right after QMP cont succeeded (phase='intent', result=NULL, VM now running).
        def crash_after_dispatch(stage):
            if stage == "resume_dispatched":
                raise RuntimeError("Simulated crash before settling resume receipt")

        healthy = _DiskUsage(total=100 * 1024**3, used=40 * 1024**3, free=60 * 1024**3)
        crashing = self.make_manager(checkpoint=crash_after_dispatch)
        req = self._request("resume")
        with patch("shutil.disk_usage", return_value=healthy):
            outcome = self.make_session(crashing).execute("habitats", req)
        self.assertEqual(outcome["status"], "unknown", outcome)
        self.assertEqual(outcome["reason"], "resume_outcome_unconfirmed")

        # Reconcile on a fresh manager observes running state and settles the original intent.
        fresh = self.make_manager()
        reconciled = fresh.reconcile_change(self.context, self.member, req["operation_id"], "resume")
        self.assertEqual(reconciled.status, "known", reconciled)
        self.assertEqual(reconciled.result["outcome"]["operation_state"], "completed")
        self.assertEqual(reconciled.result["outcome"]["habitat"]["state"], "running")

        # A substitute driver without resume() cleanly rejects with resume_unsupported.
        class _NoResumeDriver:
            def observe(self, _allocation):
                return {"state": "unknown", "io_error": True, "reason": "qemu_io_error"}

        legacy_manager = self.make_manager(driver=_NoResumeDriver())
        refused = self.make_session(legacy_manager).execute("habitats", self._request("resume"))
        self.assertEqual(refused["status"], "rejected", refused)
        self.assertEqual(refused["reason"], "resume_unsupported")


if __name__ == "__main__":
    unittest.main()
