"""Core integration and unit tests for per-VM cgroup v2 telemetry, storage capacity, and habitat resume."""

from collections import namedtuple
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core._impl.measurements import observe_guest_cgroup
from reef.core._impl.operator import parser
from reef.core._impl.service import CoreService
from tests.core import test_runtime as fixtures


_DiskUsage = namedtuple("_DiskUsage", ("total", "used", "free"))


def _member_command(action, **arguments):
    value = {"version": 1, "action": action, "arguments": arguments}
    if action != "read":
        value["operation_id"] = uuid4().hex
    return value


class _ResumableRuntimeDriver(fixtures.QemuIO):
    def __init__(self):
        super().__init__()
        self.resumes = []

    def resume(self, allocation, *, authorize):
        if authorize() is not True:
            raise PermissionError("Resume authorization denied")
        self.resumes.append(allocation.start_id)
        current = dict(self.runtimes.get(allocation.start_id, {"state": "unknown"}))
        if not current.get("io_error"):
            raise ValueError("habitat_not_io_error")
        resumed = {k: v for k, v in current.items() if k not in {"reason", "io_error"}}
        resumed["state"] = "running"
        self.runtimes[allocation.start_id] = resumed
        return dict(resumed)


class GuestCgroupTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.cgroup_root = self.base / "cgroup"
        self.proc_root = self.base / "proc"
        self.cgroup_root.mkdir()
        self.proc_root.mkdir()

    def test_observe_guest_cgroup_reads_working_set_oom_kill_and_cpu_psi_via_proc_pid(self):
        start_id = uuid4().hex
        rel = f"user.slice/user-1000.slice/user@1000.service/app.slice/reef-guest-{start_id}.service"
        cg = self.cgroup_root / rel
        cg.mkdir(parents=True)
        (cg / "memory.current").write_text("536870912\n", encoding="ascii")
        (cg / "memory.stat").write_text("anon 268435456\ninactive_file 134217728\n", encoding="ascii")
        (cg / "memory.events").write_text("low 0\nhigh 1\noom 2\noom_kill 3\n", encoding="ascii")
        (cg / "cpu.pressure").write_text(
            "some avg10=12.50 avg60=4.25 avg300=1.00 total=98765\n"
            "full avg10=0.00 avg60=0.00 avg300=0.00 total=0\n",
            encoding="ascii",
        )
        proc_pid = self.proc_root / "4321"
        proc_pid.mkdir()
        (proc_pid / "cgroup").write_text(f"0::/{rel}\n", encoding="utf-8")

        reading = observe_guest_cgroup(4321, start_id=start_id, cgroup_root=self.cgroup_root, proc_root=self.proc_root)
        self.assertTrue(reading["available"])
        self.assertEqual(reading["source"], "cgroup_v2")
        self.assertEqual(reading["cgroup_path"], "/" + rel)
        self.assertEqual(reading["memory_current_bytes"], 536870912)
        self.assertEqual(reading["inactive_file_bytes"], 134217728)
        self.assertEqual(reading["working_set_bytes"], 402653184)
        self.assertEqual(reading["oom_kill_count"], 3)
        self.assertEqual(reading["cpu_pressure"], {"some_avg10": 12.5, "some_avg60": 4.25})

    def test_observe_guest_cgroup_clamps_working_set_and_falls_back_to_unit_after_oom_exit(self):
        start_id = uuid4().hex
        rel = f"user.slice/user-2000.slice/user@2000.service/app.slice/reef-guest-{start_id}.service"
        cg = self.cgroup_root / rel
        cg.mkdir(parents=True)
        (cg / "memory.current").write_text("1000\n", encoding="ascii")
        (cg / "memory.stat").write_text("inactive_file 2500\n", encoding="ascii")
        (cg / "memory.events").write_text("oom_kill 1\n", encoding="ascii")
        # /proc/9999/cgroup is absent because the kernel OOM-killed the guest process.
        reading = observe_guest_cgroup(
            9999, start_id=start_id, cgroup_root=self.cgroup_root, proc_root=self.proc_root, uid=2000
        )
        self.assertTrue(reading["available"])
        self.assertEqual(reading["working_set_bytes"], 0)
        self.assertEqual(reading["oom_kill_count"], 1)
        self.assertIsNone(reading["cpu_pressure"])

    def test_observe_guest_cgroup_returns_unavailable_never_fabricating_zeros(self):
        missing = observe_guest_cgroup(
            None, start_id=None, cgroup_root=self.base / "nonexistent", proc_root=self.proc_root
        )
        self.assertFalse(missing["available"])
        self.assertEqual(missing["source"], "unavailable")
        for field in ("cgroup_path", "memory_current_bytes", "inactive_file_bytes",
                      "working_set_bytes", "oom_kill_count", "cpu_pressure"):
            self.assertIsNone(missing[field])

        # Reject path traversal and symlinks escaping cgroup_root.
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "memory.current").write_text("4096\n", encoding="ascii")
        os.symlink(outside, self.cgroup_root / "escape")
        proc_pid = self.proc_root / "5555"
        proc_pid.mkdir()
        (proc_pid / "cgroup").write_text("0::/escape\n", encoding="utf-8")
        escaped = observe_guest_cgroup(5555, cgroup_root=self.cgroup_root, proc_root=self.proc_root)
        self.assertFalse(escaped["available"])
        self.assertEqual(escaped["source"], "unavailable")

        # Reject intermediate symlinks inside cgroup_root and NUL bytes in /proc/<pid>/cgroup.
        real_dir = self.cgroup_root / "real" / "child"
        real_dir.mkdir(parents=True)
        (real_dir / "memory.current").write_text("4096\n", encoding="ascii")
        os.symlink(self.cgroup_root / "real", self.cgroup_root / "alias")
        (proc_pid / "cgroup").write_text("0::/alias/child\n", encoding="utf-8")
        aliased = observe_guest_cgroup(5555, cgroup_root=self.cgroup_root, proc_root=self.proc_root)
        self.assertFalse(aliased["available"])
        self.assertEqual(aliased["source"], "unavailable")

        (proc_pid / "cgroup").write_text("0::/real/ch\x00ild\n", encoding="utf-8")
        nul_path = observe_guest_cgroup(5555, cgroup_root=self.cgroup_root, proc_root=self.proc_root)
        self.assertFalse(nul_path["available"])
        self.assertEqual(nul_path["source"], "unavailable")


class CoreHabitatTelemetryAndResumeTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member

    def _use_resumable_driver(self):
        on_launch = getattr(self.driver, "on_launch", lambda _allocation: None)
        self.driver = _ResumableRuntimeDriver()
        self.driver.on_launch = on_launch
        self.core = self.reopen()

    def test_core_capacity_and_service_habitat_read_surface_storage_and_cgroup_telemetry(self):
        member = self.member()
        vm = self.driver.launches[0]
        healthy = _DiskUsage(total=100 * 1024**3, used=45 * 1024**3, free=55 * 1024**3)
        fake_cgroup = {
            "observed_at_ns": 123456789,
            "available": True,
            "source": "cgroup_v2",
            "cgroup_path": "/user.slice/reef-guest-test.service",
            "memory_current_bytes": 268435456,
            "inactive_file_bytes": 67108864,
            "working_set_bytes": 201326592,
            "oom_kill_count": 0,
            "cpu_pressure": {"some_avg10": 1.25, "some_avg60": 0.5},
        }
        with patch("shutil.disk_usage", return_value=healthy), \
                patch("reef.core._impl.measurements.observe_guest_cgroup", return_value=fake_cgroup) as mock_cg:
            capacity = self.core.habitat_capacity()
            self.assertEqual(capacity["storage"]["filesystem_total_bytes"], 100 * 1024**3)
            self.assertEqual(capacity["storage"]["filesystem_free_bytes"], 55 * 1024**3)
            self.assertAlmostEqual(capacity["storage"]["filesystem_used_ratio"], 0.45, places=6)
            self.assertFalse(capacity["storage"]["storage_threshold_exceeded"])
            self.assertIsInstance(capacity["storage"]["habitats_allocated_bytes"], int)
            budget = capacity["storage"]["default_birth_copy"]
            self.assertEqual(budget["staging_bytes"], 2 * self.core.profile["disk_mb"] * 1048576)
            self.assertGreater(budget["control_floor_bytes"], 0)
            self.assertTrue(budget["requires_live_reservation"])

            with CoreService(self.core) as service:
                view = service.request("habitat", member_id=member)
                self.assertEqual(view["status"], "known", view)
                self.assertEqual(view["result"]["cgroup"], fake_cgroup)
            self.assertIsNotNone(mock_cg.call_args.args[0])

            # Once stopped, telemetry must not query /proc/<historical_pid> (avoids PID recycling).
            self.driver.runtimes[vm.start_id] = {"state": "stopped"}
            mock_cg.reset_mock()
            self.core.habitat_telemetry(member)
            self.assertIsNone(mock_cg.call_args.args[0])
            self.assertEqual(mock_cg.call_args.kwargs["start_id"], vm.start_id)

    def test_member_habitat_resume_recovers_io_error_and_hides_host_disk_totals(self):
        self._use_resumable_driver()
        member = self.member()
        vm = self.driver.launches[0]
        session = self.core.workspace(member)

        # Pause VM on io-error.
        self.driver.runtimes[vm.start_id].update(state="unknown", reason="qemu_io_error", io_error=True)

        # At 96% host storage, member resume is rejected without leaking host filesystem sizes.
        full_96 = _DiskUsage(total=100 * 1024**3, used=96 * 1024**3, free=4 * 1024**3)
        with patch("shutil.disk_usage", return_value=full_96):
            refused = session.execute("habitat", _member_command("resume"))
        self.assertEqual(refused["status"], "rejected", refused)
        self.assertEqual(refused["reason"], "habitat_storage_threshold_exceeded")
        self.assertIsNone(refused.get("result"))

        # Once host disk space is reclaimed, member habitat.resume succeeds via QMP cont.
        healthy = _DiskUsage(total=100 * 1024**3, used=40 * 1024**3, free=60 * 1024**3)
        with patch("shutil.disk_usage", return_value=healthy):
            resumed = session.execute("habitat", _member_command("resume"))
        self.assertEqual(resumed["status"], "known", resumed)
        self.assertEqual(resumed["result"]["operation_state"], "completed")
        self.assertEqual(resumed["result"]["habitat"]["state"], "running")
        self.assertFalse(resumed["result"]["habitat"]["io_error"])
        self.assertEqual(self.driver.resumes, [vm.start_id])

    def test_service_habitat_resume_permissions_and_frozen_host_gate(self):
        self._use_resumable_driver()
        member = self.member()
        vm = self.driver.launches[0]
        self.driver.runtimes[vm.start_id].update(state="unknown", reason="qemu_io_error", io_error=True)

        healthy = _DiskUsage(total=100 * 1024**3, used=40 * 1024**3, free=60 * 1024**3)
        with CoreService(self.core) as service:
            added = service.request("human_add", display_name="Other", linux_uid=20001, operation_id=uuid4().hex)
            self.assertEqual(added["status"], "known", added)
            other_human = added["result"]["human"]["human_id"]

            # Unrelated non-admin human cannot resume another human's member.
            with patch("shutil.disk_usage", return_value=healthy):
                denied = service.request_as(other_human, "habitat_resume", member_id=member, operation_id=uuid4().hex)
            self.assertEqual(denied["status"], "rejected", denied)
            self.assertEqual(denied["reason"], "member_creator_required")

            # Suspended human blocks habitat_resume until human_resume is granted.
            with patch.object(self.core.humans, "activity_paused", return_value=True):
                with patch("shutil.disk_usage", return_value=healthy):
                    suspended = service.request("habitat_resume", member_id=member, operation_id=uuid4().hex)
            self.assertEqual(suspended["status"], "rejected", suspended)
            self.assertEqual(suspended["reason"], "human_suspended")

            # Frozen host blocks habitat_resume admission.
            self.core._resources.freeze_admissions("host_collapse_resource_use", uuid4().hex)
            with patch("shutil.disk_usage", return_value=healthy):
                frozen = service.request("habitat_resume", member_id=member, operation_id=uuid4().hex)
            self.assertEqual(frozen["status"], "rejected", frozen)
            self.assertEqual(frozen["reason"], "host_exhaustion_admission_frozen")

            # Restore admissions, then admin/creator resumes the io-error VM cleanly.
            import time
            self.core._resources.restore_admissions(
                {"source": "test", "observed_at_ns": time.time_ns(), "safe_headroom": True}, uuid4().hex
            )
            with patch("shutil.disk_usage", return_value=healthy):
                op_id = uuid4().hex
                accepted = service.request("habitat_resume", member_id=member, operation_id=op_id)
                self.assertEqual(accepted["status"], "known", accepted)
                self.assertEqual(accepted["result"]["state"], "accepted")
                deadline = time.monotonic() + 5.0
                looked = accepted
                while time.monotonic() < deadline:
                    looked = service.request("lookup", operation_id=op_id)
                    if (looked.get("result") or {}).get("state") == "settled":
                        break
                    time.sleep(0.02)
            self.assertEqual(looked["status"], "known", looked)
            self.assertEqual(looked["result"]["state"], "settled", looked)
            self.assertEqual(looked["result"]["outcome"]["status"], "known", looked)
            self.assertEqual(looked["result"]["outcome"]["operation_state"], "completed", looked)
            self.assertEqual(looked["result"]["outcome"]["habitat_state"], "running", looked)
            self.assertEqual(self.driver.resumes, [vm.start_id])

    def test_operator_cli_parses_habitat_resume_commands(self):
        cli = parser()
        member_id, op_id = uuid4().hex, uuid4().hex
        svc = cli.parse_args(["--root", "/tmp/r", "service", "habitat_resume",
                              "--member", member_id, "--operation-id", op_id])
        self.assertEqual(svc.action, "service")
        self.assertEqual(svc.command, "habitat_resume")
        self.assertEqual(svc.member_id, member_id)
        self.assertEqual(svc.operation_id, op_id)

        direct = cli.parse_args(["--root", "/tmp/r", "resume-habitat",
                                 "--member", member_id, "--operation-id", op_id])
        self.assertEqual(direct.action, "resume-habitat")
        self.assertEqual(direct.member, member_id)
        self.assertEqual(direct.operation_id, op_id)


if __name__ == "__main__":
    unittest.main()
