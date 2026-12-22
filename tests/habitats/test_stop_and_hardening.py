"""Two-stage graceful stop, werror=enospc io-error handling, and nested virtualization defaults."""

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from reef.habitats._impl.qemu import LinuxQemuDriver
from tests.habitats.test_manager import HabitatFixture


class _TwoStageDriver:
    """Substitute driver supporting graceful-timeout simulation and io-error state."""

    def __init__(self):
        self.launches = []
        self.stops = []
        self.processes = {}
        self.ignore_graceful = False

    def launch(self, allocation, *, authorize):
        if authorize() is not True:
            raise PermissionError("Launch authorization denied")
        self.launches.append(allocation)
        identity = {"pid": 3000 + len(self.launches), "process_start": str(len(self.launches)),
                    "host_boot": "fixture-boot"}
        self.processes[allocation.start_id] = {"state": "running", **identity}
        return identity

    def observe(self, allocation):
        return dict(self.processes.get(allocation.start_id, {"state": "unknown"}))

    def stop(self, allocation, *, authorize, force=False):
        if authorize() is not True:
            raise PermissionError("Stop authorization denied")
        self.stops.append((allocation.start_id, force))
        current = self.processes.get(allocation.start_id, {"state": "unknown"})
        if not force and (self.ignore_graceful or current.get("io_error") is True):
            return {"state": current["state"], "reason": "graceful_stop_timed_out"}
        self.processes[allocation.start_id] = {"state": "stopped"}
        return {"state": "stopped"}


class _FakeQmp:
    def __init__(self, *, status, on_command):
        self.identity = {"pid": 4242, "process_start": "10", "host_boot": "fixture-boot"}
        self._status = status
        self._on_command = on_command

    def command(self, name):
        self._on_command(name)
        if name == "query-status":
            return dict(self._status)
        return {}


class StopAndHardeningTests(HabitatFixture):
    def setUp(self):
        super().setUp()
        self.driver = _TwoStageDriver()
        self.manager = self.make_manager()
        self.session = self.make_session(self.manager)

    def _request(self, action, **arguments):
        req = self.command(action)
        req["arguments"].update(arguments)
        return req

    def test_qemu_command_masks_nested_virt_by_default_and_sets_werror_enospc(self):
        self.allocate()
        self.assertEqual(self.session.execute("habitats", self._request("configure", append_disk_mb=32))["status"], "known")
        self.start()
        vm = self.driver.launches[0]
        self.assertFalse(vm.nested_virtualization)
        cmd = LinuxQemuDriver().command(vm)
        self.assertEqual(cmd[cmd.index("-cpu") + 1], "host,-vmx,-svm")
        drives = [cmd[i + 1] for i, flag in enumerate(cmd) if flag == "-drive"]
        self.assertEqual(len(drives), 2)
        for drive in drives:
            self.assertIn("werror=enospc", drive)

    def test_nested_virtualization_is_offline_only_and_persists_across_reopen(self):
        refused_birth = self.session.execute("habitats", self._request("allocate", nested_virtualization=True))
        self.assertEqual(refused_birth["status"], "rejected", refused_birth)
        self.assertEqual(refused_birth["reason"], "invalid_command")

        self.allocate()
        enable = self._request("configure", nested_virtualization=True)
        enabled = self.session.execute("habitats", enable)
        self.assertEqual(enabled["status"], "known", enabled)
        self.assertTrue(enabled["result"]["habitat"]["nested_virtualization"])

        fresh = self.make_manager()
        reconciled = fresh.reconcile_change(self.context, self.member, enable["operation_id"], "configure")
        self.assertEqual(reconciled.status, "known", reconciled)
        self.assertEqual(reconciled.result["request"], {"member_id": self.member, "nested_virtualization": True})

        started = self.make_session(fresh).execute("habitats", self.command("start"))
        self.assertEqual(started["status"], "known", started)
        vm = self.driver.launches[-1]
        self.assertTrue(vm.nested_virtualization)
        cmd = LinuxQemuDriver().command(vm)
        self.assertEqual(cmd[cmd.index("-cpu") + 1], "host")

        refused_online = self.make_session(fresh).execute("habitats", self._request("configure", nested_virtualization=False))
        self.assertEqual(refused_online["status"], "rejected")
        self.assertEqual(refused_online["reason"], "stopped_habitat_required")

    def test_qmp_observe_surfaces_io_error_and_only_force_stop_recovers(self):
        self.allocate()
        self.start()
        vm = self.driver.launches[0]

        commands = []
        driver = LinuxQemuDriver(timeout_seconds=0.05, graceful_stop_seconds=0.05)

        @contextmanager
        def fake_qmp(_allocation, timeout=None):
            yield _FakeQmp(status={"running": False, "status": "io-error"}, on_command=commands.append)

        with patch.object(driver, "_qmp", fake_qmp):
            observed = driver.observe(vm)
        self.assertEqual(observed["state"], "unknown")
        self.assertEqual(observed["reason"], "qemu_io_error")
        self.assertTrue(observed["io_error"])

        self.driver.processes[vm.start_id].update(state="unknown", reason="qemu_io_error", io_error=True)
        read = self.session.execute("habitats", self.command("read"))
        self.assertEqual(read["result"]["habitat"]["state"], "unknown")
        self.assertTrue(read["result"]["habitat"]["io_error"])

        graceful = self.session.execute("habitats", self._request("stop", force=False))
        self.assertEqual(graceful["status"], "rejected")
        self.assertEqual(graceful["reason"], "io_error_requires_force_stop")

        forced = self.session.execute("habitats", self._request("stop", force=True))
        self.assertEqual(forced["status"], "known", forced)
        self.assertEqual(forced["result"]["operation_state"], "completed")
        self.assertEqual(forced["result"]["habitat"]["state"], "stopped")

    def test_linux_driver_two_stage_stop_sequences(self):
        self.allocate()
        self.start()
        vm = self.driver.launches[0]
        driver = LinuxQemuDriver(timeout_seconds=0.05, graceful_stop_seconds=0.05)

        # 1. Guest exits gracefully after system_powerdown: quit is never sent.
        commands = []
        state = {"current": "running"}

        @contextmanager
        def fake_qmp(_allocation, timeout=None):
            def on_cmd(name):
                commands.append(name)
                if name == "system_powerdown":
                    state["current"] = "stopped"
            yield _FakeQmp(status={"running": True, "status": "running"}, on_command=on_cmd)

        with patch.object(driver, "_qmp", fake_qmp), \
                patch.object(driver, "observe", lambda _a, timeout=None: {"state": state["current"]}):
            res = driver.stop(vm, authorize=lambda: True, force=False)
        self.assertEqual(res["state"], "stopped")
        self.assertEqual(commands, ["system_powerdown"])

        # 2. Guest ignores system_powerdown with force=False: returns timeout without quit.
        commands.clear()
        with patch.object(driver, "_qmp", lambda _a, timeout=None: _qmp_ctx(commands)), \
                patch.object(driver, "observe", lambda _a, timeout=None: {"state": "running"}):
            res = driver.stop(vm, authorize=lambda: True, force=False)
        self.assertEqual(res, {"state": "running", "reason": "graceful_stop_timed_out"})
        self.assertEqual(commands, ["system_powerdown"])

        # 3. Guest ignores system_powerdown with force=True: falls back to quit after re-checking authority.
        commands.clear()
        state["current"] = "running"

        @contextmanager
        def fallback_qmp(_allocation, timeout=None):
            def on_cmd(name):
                commands.append(name)
                if name == "quit":
                    state["current"] = "stopped"
            yield _FakeQmp(status={"running": True, "status": "running"}, on_command=on_cmd)

        checks = []
        with patch.object(driver, "_qmp", fallback_qmp), \
                patch.object(driver, "observe", lambda _a, timeout=None: {"state": state["current"]}):
            res = driver.stop(vm, authorize=lambda: checks.append(1) or True, force=True)
        self.assertEqual(res["state"], "stopped")
        self.assertEqual(commands, ["system_powerdown", "quit"])
        self.assertEqual(len(checks), 2)

        # 4. Authority revoked before fallback quit: raises PermissionError without sending quit.
        commands.clear()
        auth_calls = iter([True, False])
        with patch.object(driver, "_qmp", lambda _a, timeout=None: _qmp_ctx(commands)), \
                patch.object(driver, "observe", lambda _a, timeout=None: {"state": "running"}):
            with self.assertRaises(PermissionError):
                driver.stop(vm, authorize=lambda: next(auth_calls), force=True)
        self.assertEqual(commands, ["system_powerdown"])

        # 5. io_error allocation with force=False does not send quit; force=True sends quit directly.
        commands.clear()
        io_vm = replace(vm, state="unknown", io_error=True)
        res = driver.stop(io_vm, authorize=lambda: True, force=False)
        self.assertEqual(res, {"state": "unknown", "reason": "graceful_stop_timed_out"})
        self.assertEqual(commands, [])
        state["current"] = "unknown"
        with patch.object(driver, "_qmp", fallback_qmp), \
                patch.object(driver, "observe", lambda _a, timeout=None: {"state": state["current"]}):
            res = driver.stop(io_vm, authorize=lambda: True, force=True)
        self.assertEqual(res["state"], "stopped")
        self.assertEqual(commands, ["quit"])

    def test_manager_graceful_timeout_settles_failed_and_allows_followup_force_stop(self):
        self.allocate()
        self.start()
        self.driver.ignore_graceful = True

        graceful = self._request("stop", force=False)
        first = self.session.execute("habitats", graceful)
        self.assertEqual(first["status"], "known", first)
        self.assertEqual(first["result"]["operation_state"], "failed")
        self.assertEqual(first["result"]["reason"], "graceful_stop_timed_out")
        self.assertEqual(first["result"]["habitat"]["state"], "running")

        # Exact replay returns the original failed receipt; conflicting force value is rejected.
        fresh = self.make_session(self.make_manager())
        self.assertEqual(fresh.execute("habitats", graceful), first)
        self.assertEqual(fresh.lookup(first["operation"]), first)
        conflict = dict(graceful, arguments={**graceful["arguments"], "force": True})
        self.assertEqual(fresh.execute("habitats", conflict)["reason"], "operation_conflict")

        # Follow-up stop with fresh operation_id and force=True succeeds (no dangling intent).
        forced = self._request("stop", force=True)
        second = fresh.execute("habitats", forced)
        self.assertEqual(second["status"], "known", second)
        self.assertEqual(second["result"]["operation_state"], "completed")
        self.assertEqual(second["result"]["habitat"]["state"], "stopped")
        self.assertEqual(self.driver.stops, [(self.driver.launches[0].start_id, False),
                                             (self.driver.launches[0].start_id, True)])

    def test_omitted_force_does_not_authorize_quit_after_graceful_timeout(self):
        self.allocate()
        self.start()
        self.driver.ignore_graceful = True
        omitted = self.session.execute("habitats", self.command("stop"))
        self.assertEqual(omitted["status"], "known", omitted)
        self.assertEqual(omitted["result"]["operation_state"], "failed")
        self.assertEqual(omitted["result"]["reason"], "graceful_stop_timed_out")
        self.assertEqual(omitted["result"]["habitat"]["state"], "running")
        self.assertEqual(self.driver.stops, [(self.driver.launches[0].start_id, False)])

    def test_fallback_quit_confirms_stopped_if_guest_exits_between_graceful_timeout_and_quit(self):
        self.allocate()
        self.start()
        vm = self.driver.launches[0]
        driver = LinuxQemuDriver(timeout_seconds=0.05, graceful_stop_seconds=0.05)

        calls = {"qmp": 0}
        state = {"current": "running"}

        @contextmanager
        def racing_qmp(_allocation, timeout=None):
            calls["qmp"] += 1
            if calls["qmp"] == 1:
                yield _FakeQmp(status={"running": True, "status": "running"}, on_command=lambda _n: None)
                return
            # Guest finishes shutting down just as the fallback QMP connect runs.
            state["current"] = "stopped"
            raise ValueError("Original QMP socket unavailable")

        with patch.object(driver, "_qmp", racing_qmp), \
                patch.object(driver, "observe", lambda _a, timeout=None: {"state": state["current"]}):
            res = driver.stop(vm, authorize=lambda: True, force=True)
        self.assertEqual(res["state"], "stopped")
        self.assertEqual(calls["qmp"], 2)

    def test_unpinned_io_error_vm_pins_pid_and_settles_stopped_on_force_stop(self):
        self.allocate()
        self.start()
        vm = self.driver.launches[0]
        with self.manager._db(write=True) as db:
            db.execute("UPDATE instances SET pid=NULL,process_start=NULL,host_boot=NULL WHERE start_id=?",
                       (vm.start_id,))
        self.driver.processes[vm.start_id].update(state="unknown", reason="qemu_io_error", io_error=True)
        forced = self.session.execute("habitats", self._request("stop", force=True))
        self.assertEqual(forced["status"], "known", forced)
        self.assertEqual(forced["result"]["operation_state"], "completed")
        self.assertEqual(forced["result"]["habitat"]["state"], "stopped")
        self.assertEqual(forced["result"]["habitat"]["pid"], 3001)


class QmpWaitDeadlineTests(unittest.TestCase):
    def test_wait_stopped_caps_each_qmp_observation_to_the_remaining_deadline(self):
        vm = SimpleNamespace(start_id="a" * 32, pid=None, process_start=None, host_boot=None)
        driver = LinuxQemuDriver(timeout_seconds=1.0, graceful_stop_seconds=0.2)
        budgets = []

        @contextmanager
        def slow_qmp(_allocation, timeout=None):
            budgets.append(driver.timeout if timeout is None else timeout)
            time.sleep(0.05)
            yield _FakeQmp(status={"running": True, "status": "running"}, on_command=lambda _n: None)

        started = time.monotonic()
        with patch.object(driver, "_qmp", slow_qmp):
            result = driver._wait_stopped(vm, 0.2)
        elapsed = time.monotonic() - started
        self.assertEqual(result["state"], "running")
        self.assertTrue(budgets)
        self.assertTrue(all(budget <= 0.2 + 1e-6 for budget in budgets), budgets)
        self.assertLess(elapsed, 0.6)


@contextmanager
def _qmp_ctx(commands):
    yield _FakeQmp(status={"running": True, "status": "running"}, on_command=commands.append)
