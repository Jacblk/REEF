"""Two-stage graceful stop, werror=enospc io-error handling, and nested virtualization defaults."""

from contextlib import contextmanager
from dataclasses import replace
import os
import signal
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, call, patch

from reef._foundation import status_reads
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

    def test_only_current_anonymous_residency_offsets_a_running_commitment(self):
        self.allocate()
        self.start()
        vm = self.driver.launches[0]
        identity = dict(pid=3001, process_start="1", host_boot="fixture-boot")
        driver = LinuxQemuDriver()
        allocation = replace(vm, **identity)
        with patch("reef.habitats._impl.qemu.process_identity", return_value=identity) as observe, \
                patch("pathlib.Path.read_text", return_value="Pss_File: 9999 kB\nPss_Anon: 2047 kB\n") as read:
            self.assertEqual(driver.resident_memory_mb(allocation), 1)
            read.return_value = "Pss_File: 9999 kB\n"
            self.assertEqual(driver.resident_memory_mb(allocation), 0)
            read.return_value = "Pss_Anon: 999999999 kB\n"
            self.assertEqual(driver.resident_memory_mb(allocation), allocation.memory_mb)
            observe.side_effect = [identity, {**identity, "process_start": "2"}]
            self.assertEqual(driver.resident_memory_mb(allocation), 0)

        with patch.object(self.driver, "resident_memory_mb", create=True, return_value=17) as probe:
            def inventory():
                return self.manager.runtime_commitments(self.context, with_residency=True)
            self.assertEqual(inventory(), [(vm.memory_mb, vm.vcpus, 17)])
            self.driver.processes[vm.start_id]["state"] = "unknown"
            self.assertEqual(inventory(), [(vm.memory_mb, vm.vcpus, 0)])
            self.driver.processes[vm.start_id]["state"] = "stopped"
            self.assertEqual(inventory(), [])
            probe.assert_called_once()

    @unittest.skipUnless(hasattr(signal, "pidfd_send_signal"), "Linux pidfd support required")
    def test_force_after_qmp_loss_is_bound_to_a_pidfd_and_rechecks_authority(self):
        self.allocate()
        self.start()
        vm = self.manager.allocation(self.context, self.member)
        driver = LinuxQemuDriver(timeout_seconds=.1)
        closed = Mock()
        send = Mock()
        with (patch.object(driver, "_qmp", side_effect=TimeoutError),
              patch.object(driver, "_wait_stopped", return_value={"state": "unknown"}),
              patch.object(driver, "matches_process", return_value=True) as matches,
              patch("os.pidfd_open", return_value=77) as opened, patch("os.close", closed),
              patch("signal.pidfd_send_signal", send), patch.object(driver, "_exited", side_effect=[False, True])):
            driver.stop(vm, authorize=lambda: True)
            opened.assert_not_called()
            checked = Mock(return_value=True)
            self.assertEqual(driver.stop(vm, authorize=checked, force=True)["state"], "stopped")
            opened.assert_called_once_with(vm.pid)
            self.assertEqual(send.call_args_list, [call(77, signal.SIGTERM), call(77, signal.SIGKILL)])
            self.assertEqual(checked.call_count, 2)
            closed.assert_called_once_with(77)
            send.reset_mock()
            matches.return_value = False
            self.assertEqual(driver.stop(vm, authorize=checked, force=True)["state"], "unknown")
            send.assert_not_called()
            matches.return_value = True
            with self.assertRaises(PermissionError):
                driver.stop(vm, authorize=lambda: False, force=True)
            send.assert_not_called()
            self.assertEqual(closed.call_count, 3)

    @unittest.skipUnless(hasattr(signal, "pidfd_send_signal"), "Linux pidfd support required")
    def test_force_never_escalates_after_revocation_or_targets_an_invalid_pid(self):
        self.allocate()
        self.start()
        vm = self.manager.allocation(self.context, self.member)
        driver = LinuxQemuDriver()
        with (patch.object(driver, "matches_process", return_value=True),
              patch("os.pidfd_open", return_value=77) as opened,
              patch("os.close") as closed, patch("signal.pidfd_send_signal") as send,
              patch.object(driver, "_exited", return_value=False)):
            authorize = Mock(side_effect=[True, False])
            with self.assertRaises(PermissionError):
                driver._contain_original(vm, authorize, time.monotonic() + 1)
            send.assert_called_once_with(77, signal.SIGTERM)
            closed.assert_called_once_with(77)
            opened.reset_mock()
            for pid in (None, -1, 0, 1, True, os.getpid()):
                self.assertFalse(driver._contain_original(replace(vm, pid=pid), lambda: True,
                                                          time.monotonic() + 1))
            self.assertFalse(driver._contain_original(vm, lambda: True, time.monotonic() - 1))
            opened.assert_not_called()
            send.assert_called_once_with(77, signal.SIGTERM)

    @unittest.skipUnless(hasattr(signal, "pidfd_send_signal"), "Linux pidfd support required")
    def test_native_identity_refuses_reused_process_and_foreign_guest(self):
        self.allocate()
        self.start()
        vm = self.manager.allocation(self.context, self.member)
        driver = LinuxQemuDriver()
        identity = {"pid": vm.pid, "process_start": vm.process_start, "host_boot": vm.host_boot}
        proc = self.root / "proc"
        folder = proc / str(vm.pid)
        folder.mkdir(parents=True)
        (folder / "exe").symlink_to(self.program)
        def command(member):
            return os.fsencode(str(self.program) + "\x00-name\x00reef-" + member + "\x00-uuid\x00" + vm.vm_uuid + "\x00")
        with patch("reef.habitats._impl.qemu.process_identity", return_value=identity) as observe:
            (folder / "cmdline").write_bytes(command(vm.member_id))
            self.assertTrue(driver.matches_process(vm, proc=proc))
            self.assertFalse(driver.matches_process(replace(vm, pid=None), proc=proc))
            self.assertFalse(driver.matches_process(replace(vm, host_boot="other"), proc=proc))
            (folder / "cmdline").write_bytes(command("b" * 32))
            self.assertFalse(driver.matches_process(vm, proc=proc))
            (folder / "cmdline").write_bytes(command(vm.member_id))
            observe.side_effect = [identity, {**identity, "process_start": "83"}]
            self.assertFalse(driver.matches_process(vm, proc=proc))

    def test_force_uses_original_process_when_qmp_is_unreachable_at_admission(self):
        self.allocate()
        self.start()
        driver = LinuxQemuDriver()
        native = self.make_session(self.make_manager(driver=driver))
        state = {"state": "unknown"}
        def stop(allocation, *, authorize, force):
            self.assertTrue(force and authorize())
            state["state"] = "stopped"
            return dict(state)
        with (patch.object(driver, "observe", side_effect=lambda *a: dict(state)),
              patch.object(driver, "matches_process", return_value=True),
              patch.object(driver, "stop", side_effect=stop) as called):
            command = self._request("stop", force=True)
            result = native.execute("habitats", command)
            self.assertEqual(result["result"]["operation_state"], "completed", result)
            self.assertEqual(native.execute("habitats", command), result)
            called.assert_called_once()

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
    def test_status_read_limits_the_qmp_wait_and_skips_an_expired_observation(self):
        vm = SimpleNamespace(start_id="a" * 32, pid=None, process_start=None, host_boot=None)
        driver = LinuxQemuDriver(timeout_seconds=5)
        budgets = []

        @contextmanager
        def qmp(allocation, timeout=None):
            budgets.append(timeout if timeout is not None else driver.timeout)
            yield _FakeQmp(status={"running": True, "status": "running"}, on_command=lambda name: None)

        with patch.object(driver, "_qmp", qmp):
            with status_reads(time.monotonic() + .25):
                self.assertEqual(driver.observe(vm)["state"], "running")
            with status_reads(time.monotonic() - 1):
                self.assertEqual(driver.observe(vm)["state"], "unknown")
        self.assertEqual(len(budgets), 1)
        self.assertTrue(0 < budgets[0] <= .25)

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
