"""Core-to-habitat lifecycle behavior, without launching a native hypervisor."""

from contextlib import contextmanager
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.members import MemberRegistry, MembersAdapter
from reef.habitats import HabitatsAdapter, QemuManager
from reef.habitats._impl.qemu import LinuxQemuDriver
from tests.habitats._image import raw_image
from tests.habitats._network import isolated_network


class Driver:
    def __init__(self):
        self.processes, self.launches, self.stops = {}, [], []
        self.host_boot = "fixture-boot"
        self.missing_runtime_observer = None

    def launch(self, allocation, *, authorize):
        if not authorize():
            raise PermissionError("revoked")
        self.launches.append(allocation)
        result = {"state": "running", "pid": 1000 + len(self.launches),
                  "process_start": str(len(self.launches)), "host_boot": self.host_boot}
        self.processes[allocation.start_id] = result
        return {key: result[key] for key in ("pid", "process_start", "host_boot")}

    def observe(self, allocation):
        if allocation.start_id not in self.processes and self.missing_runtime_observer is not None:
            return self.missing_runtime_observer.observe(allocation)
        result = self.processes.get(allocation.start_id, {"state": "unknown"})
        if allocation.pid is not None and result.get("state") == "running" and result["pid"] != allocation.pid:
            return {"state": "unknown"}
        return result

    def stop(self, allocation, *, authorize):
        if not authorize():
            raise PermissionError("revoked")
        self.stops.append(allocation)
        self.processes[allocation.start_id] = {"state": "stopped"}
        return {"state": "stopped"}


class HabitatFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-habitats-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.program = self.root / "bin" / "qemu-system-x86_64"
        self.program.parent.mkdir()
        self.program.write_bytes(b"inert test program")
        self.program.chmod(0o700)
        self.enterContext(patch.dict(os.environ, PATH=str(self.program.parent) + os.pathsep + os.environ["PATH"]))
        self.enterContext(isolated_network(self.root))
        self.image = raw_image(self.root)
        MemberRegistry.provision(self.root / "members")
        QemuManager.provision(self.root / "habitats")
        self.context = Context("core", "habitat-test", str(uuid4()))
        self.allowed = True
        self.authorize = lambda *args: self.allowed
        self.members = MemberRegistry(self.root / "members", authorize=self.authorize)
        self.member_session = Session(self.context, [MembersAdapter(self.context, self.members)],
                                      authorize=self.authorize)
        self.driver = Driver()
        self.manager = self.make_manager()
        self.session = self.make_session()
        self.member = self.create_member()

    def create_member(self):
        result = self.member_session.execute("members", {"version": 1, "action": "create",
            "operation_id": uuid4().hex, "arguments": {"name": "Fern", "initial_note": "Private seed",
            "storage_bytes": 1048576, "retention_seconds": 3600}})
        return result["result"]["member"]["member_id"]

    def make_manager(self, **changes):
        return QemuManager(self.root / "habitats", **{"members": self.members, "authorize": self.authorize,
            "image": self.image, "disk_mb": 32, "driver": self.driver, **changes})

    def make_session(self, manager=None, context=None):
        context = context or self.context
        return Session(context, [HabitatsAdapter(context, manager or self.manager)], authorize=self.authorize)

    def command(self, action, member=None, operation=None):
        value = {"version": 1, "action": action, "arguments": {"member_id": member or self.member}}
        if action != "read":
            value["operation_id"] = operation or uuid4().hex
        return value

    def allocate(self, member=None):
        result = self.session.execute("habitats", self.command("allocate", member))
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        return result

    def start(self, member=None):
        result = self.session.execute("habitats", self.command("start", member))
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        return result

    @contextmanager
    def linux_proc(self, boot, *, pid=None, process_start=None):
        read_text = Path.read_text

        def read_proc(path, *args, **kwargs):
            if path == Path("/proc/sys/kernel/random/boot_id"):
                if boot is None:
                    raise FileNotFoundError("Boot identity unavailable")
                return boot + "\n"
            if path.parent.parent == Path("/proc") and path.name == "stat":
                if path.parent.name != str(pid) or process_start is None:
                    raise FileNotFoundError("Original process absent")
                return str(pid) + " (qemu-system-x86_64) S " + "0 " * 18 + process_start + " 0\n"
            return read_text(path, *args, **kwargs)

        with patch("sys.platform", "linux"), patch.object(Path, "read_text", autospec=True, side_effect=read_proc):
            yield


class HabitatTests(HabitatFixture):
    def test_two_members_get_independent_disks_processes_and_control_paths(self):
        other = self.create_member()
        self.allocate()
        self.allocate(other)
        first, second = self.start(), self.start(other)
        one, two = self.manager.allocation(self.context, self.member), self.manager.allocation(self.context, other)
        self.assertNotEqual(one.pid, two.pid)
        self.assertNotEqual(one.disk_path, two.disk_path)
        self.assertNotEqual(one.control_path, two.control_path)
        self.assertNotEqual(one.vm_uuid, two.vm_uuid)
        self.assertTrue(self.manager.verify(one))
        self.assertTrue(self.session.operation_complete(first["operation"], first))
        self.assertTrue(second["result"]["habitat"]["external_network"])
        self.assertEqual((one.host_port_start, two.host_port_start), (32640, 32512))
        self.assertEqual(two.public()["host_port_end"], 32639)
        self.assertEqual(one.memory_mb, 1024)
        self.assertEqual(one.disk_path.stat().st_size, 32 * 1048576)
        self.assertFalse(second["result"]["habitat"]["host_filesystem_shared"])

    def test_member_cannot_provision_its_own_habitat(self):
        context = Context(self.member, self.context.scope, self.context.guest_boot)
        result = self.make_session(context=context).execute("habitats", self.command("allocate"))
        self.assertEqual(result["status"], "rejected")
        self.assertFalse((self.manager.root / self.member).exists())

    def test_only_registered_members_and_current_scope_can_allocate_or_read(self):
        self.assertEqual(self.session.execute("habitats", self.command("allocate", "f" * 32))["status"], "rejected")
        self.allocate()
        foreign = Context("core", "foreign", self.context.guest_boot)
        self.assertEqual(self.make_session(context=foreign).execute("habitats", self.command("read"))["status"], "rejected")

    def test_capacity_is_retained_for_original_allocations(self):
        limited = self.make_session(self.make_manager(max_habitats=1))
        self.assertEqual(limited.execute("habitats", self.command("allocate"))["status"], "known")
        other = self.create_member()
        denied = limited.execute("habitats", self.command("allocate", other))
        self.assertEqual(denied["reason"], "habitat_capacity_unavailable")
        self.assertEqual(len(list(self.manager.root.glob("*/state.raw"))), 1)

    def test_changed_template_is_rejected_before_reserving_any_resources(self):
        command = self.command("allocate")
        self.image.chmod(0o644)
        with self.image.open("r+b") as stream:
            first = stream.read(1)
            stream.seek(0)
            stream.write(b"X")
        result = self.session.execute("habitats", command)
        self.assertEqual((result["status"], result["reason"]), ("rejected", "debian_image_changed"))
        self.assertFalse((self.manager.root / self.member).exists())
        with self.image.open("r+b") as stream:
            stream.write(first)
        retry = self.session.execute("habitats", command)
        self.assertEqual(retry["result"]["habitat"]["host_port_start"], 32640)

    def test_allocation_replay_does_not_reinstall_the_image_or_change_the_network(self):
        command = self.command("allocate")
        original = self.session.execute("habitats", command)
        disk = self.manager.allocation(self.context, self.member).disk_path
        with disk.open("r+b") as stream:
            stream.write(b"mine")
        self.assertEqual(self.make_session(self.make_manager()).execute("habitats", command), original)
        with disk.open("rb") as stream:
            self.assertEqual(stream.read(4), b"mine")

    def test_port_policy_changes_block_start_without_losing_the_original_binding(self):
        self.allocate()
        command = self.command("start")
        with patch("reef.habitats._impl.network._ephemeral_range", return_value=(2047, 61000)):
            refused = self.session.execute("habitats", command)
            self.assertEqual(refused["reason"], "habitat_ports_unavailable")
            self.assertEqual(self.driver.launches, [])
        self.assertEqual(self.session.execute("habitats", command)["result"]["habitat"]["host_port_start"], 32640)

    def test_lost_start_receipt_reconciles_original_without_second_launch(self):
        self.allocate()
        def crash(event):
            if event == "qemu_dispatched":
                raise RuntimeError("lost dispatch reply")
        session = self.make_session(self.make_manager(checkpoint=crash))
        command = self.command("start")
        result = session.execute("habitats", command)
        self.assertEqual(result["status"], "unknown")
        fresh = self.make_session(self.make_manager())
        reconciled = fresh.lookup(result["operation"])
        self.assertEqual(reconciled["result"]["operation_state"], "completed")
        self.assertEqual(fresh.execute("habitats", command)["result"]["operation_state"], "completed")
        self.assertEqual(len(self.driver.launches), 1)
        denied = fresh.execute("habitats", self.command("start"))
        self.assertEqual(denied["reason"], "original_habitat_unresolved")

    def test_dispatch_intent_loss_never_launches_a_replacement(self):
        self.allocate()
        def crash(event):
            if event == "start_intent":
                raise RuntimeError("crash before subprocess")
        session = self.make_session(self.make_manager(checkpoint=crash))
        command = self.command("start")
        result = session.execute("habitats", command)
        self.assertEqual(result["status"], "unknown")
        fresh = self.make_session(self.make_manager())
        self.assertEqual(fresh.lookup(result["operation"])["result"]["operation_state"], "unknown")
        self.assertEqual(fresh.execute("habitats", command)["result"]["operation_state"], "unknown")
        self.assertEqual(self.driver.launches, [])

    def test_revocation_after_start_reservation_blocks_launch(self):
        self.allocate()
        def revoke(event):
            if event == "start_intent":
                self.allowed = False
        result = self.make_session(self.make_manager(checkpoint=revoke)).execute("habitats", self.command("start"))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(self.driver.launches, [])

    def test_stop_and_explicit_restart_keep_disk_but_change_runtime_identity(self):
        self.allocate()
        started = self.start()
        one = self.manager.allocation(self.context, self.member)
        stopped = self.session.execute("habitats", self.command("stop"))
        self.assertEqual(stopped["result"]["operation_state"], "completed")
        restarted = self.start()
        two = self.manager.allocation(self.context, self.member)
        self.assertEqual(one.disk_path, two.disk_path)
        self.assertNotEqual(one.vm_uuid, two.vm_uuid)
        self.assertNotEqual(one.control_path, two.control_path)
        self.assertEqual(self.session.lookup(started["operation"])["result"]["habitat"]["vm_uuid"], one.vm_uuid)
        self.assertEqual(self.session.lookup(stopped["operation"])["result"]["habitat"]["state"], "stopped")
        self.assertEqual(restarted["result"]["habitat"]["state"], "running")

    def test_host_reboot_observes_original_habitat_as_stopped_without_launching(self):
        self.driver.host_boot = "12345678-1234-4234-8234-123456789abc"
        self.allocate()
        started = self.start()
        original = self.manager.allocation(self.context, self.member)
        native = self.make_session(self.make_manager(driver=LinuxQemuDriver()))
        with self.linux_proc("87654321-4321-4321-8321-cba987654321"):
            observed = native.execute("habitats", self.command("read"))
            self.assertEqual(observed["result"]["habitat"]["state"], "stopped", observed)
            historical = native.lookup(started["operation"])
            self.assertEqual(historical["result"]["habitat"]["start_id"], original.start_id)
        self.assertEqual(len(self.driver.launches), 1)
        with original.disk_path.open("rb") as stream:
            self.assertEqual(stream.read(14), b"fixture-volume")

    def test_missing_or_invalid_boot_identity_does_not_confirm_stop(self):
        native = self.make_session(self.make_manager(driver=LinuxQemuDriver()))
        valid = "12345678-1234-4234-8234-123456789abc"
        cases = ((None, None), ("", ""), ("invalid-boot-id", "invalid-boot-id"),
                 ("00000000-0000-0000-0000-000000000000", "00000000-0000-0000-0000-000000000000"),
                 (valid, None), (valid, "invalid-boot-id"), (None, valid))
        for recorded, current in cases:
            with self.subTest(recorded=recorded, current=current):
                # Simulate a persisted legacy identity. A current start
                # rejects incomplete evidence before it can become a pin.
                self.driver.host_boot = valid
                member = self.create_member()
                self.allocate(member)
                self.start(member)
                with self.manager._db(write=True) as db:
                    db.execute("UPDATE instances SET host_boot=? WHERE member_id=?", (recorded, member))
                with self.linux_proc(current):
                    observed = native.execute("habitats", self.command("read", member))
                    self.assertEqual(observed["result"]["habitat"]["state"], "unknown", observed)

    def test_same_boot_live_process_with_unavailable_qmp_stays_unknown(self):
        self.driver.host_boot = "12345678-1234-4234-8234-123456789abc"
        self.allocate()
        self.start()
        original = self.manager.allocation(self.context, self.member)
        native = self.make_session(self.make_manager(driver=LinuxQemuDriver()))
        with self.linux_proc(original.host_boot, pid=original.pid, process_start=original.process_start):
            observed = native.execute("habitats", self.command("read"))
            self.assertEqual(observed["result"]["habitat"]["state"], "unknown", observed)
            rejected = native.execute("habitats", self.command("start"))
            self.assertEqual(rejected["reason"], "original_habitat_unresolved", rejected)

    def test_same_boot_missing_original_process_confirms_stop(self):
        self.driver.host_boot = "12345678-1234-4234-8234-123456789abc"
        self.allocate()
        self.start()
        original = self.manager.allocation(self.context, self.member)
        native = self.make_session(self.make_manager(driver=LinuxQemuDriver()))
        with self.linux_proc(original.host_boot):
            observed = native.execute("habitats", self.command("read"))
            self.assertEqual(observed["result"]["habitat"]["state"], "stopped", observed)

    def test_unreadable_process_state_cannot_authorize_disk_replacement(self):
        self.driver.host_boot = str(uuid4())
        self.allocate()
        self.start()
        original = self.manager.allocation(self.context, self.member)
        native = self.make_session(self.make_manager(driver=LinuxQemuDriver()))
        with original.disk_path.open("r+b") as stream:
            stream.write(b"live")
        for failure in (PermissionError(), OSError(), "malformed", f"{original.pid} (qemu) S 1"):
            def read_proc(path, **kwargs):
                if path.name == "boot_id":
                    return self.driver.host_boot
                if isinstance(failure, Exception):
                    raise failure
                return failure

            with self.subTest(failure=failure), patch.object(Path, "read_text", autospec=True, side_effect=read_proc):
                for action in ("snapshot", "restore"):
                    result = native.execute("habitats", self.command(action))
                    self.assertEqual(result["reason"], "original_habitat_unresolved", result)
                with original.disk_path.open("rb") as stream:
                    self.assertEqual(stream.read(4), b"live")

    def test_host_reboot_with_reused_pid_does_not_terminate_current_process(self):
        self.driver.host_boot = "12345678-1234-4234-8234-123456789abc"
        self.allocate()
        self.start()
        original = self.manager.allocation(self.context, self.member)
        native = self.make_session(self.make_manager(driver=LinuxQemuDriver()))
        current_boot = "87654321-4321-4321-8321-cba987654321"
        with self.linux_proc(current_boot, pid=original.pid, process_start=original.process_start), \
                patch("os.kill", side_effect=AssertionError("Unrelated process must not be signalled")) as kill, \
                patch("socket.socket", side_effect=AssertionError("Old QMP must not receive a quit request")) as socket:
            stopped = native.execute("habitats", self.command("stop"))
            self.assertEqual(stopped["result"]["operation_state"], "completed", stopped)
            self.assertEqual(stopped["result"]["habitat"]["state"], "stopped", stopped)
            kill.assert_not_called()
            socket.assert_not_called()

    def test_host_reboot_without_launch_receipt_stays_unknown(self):
        self.driver.host_boot = "12345678-1234-4234-8234-123456789abc"
        self.allocate()

        def crash(event):
            if event == "qemu_dispatched":
                raise RuntimeError("Lost launch receipt before it was recorded")

        interrupted = self.make_session(self.make_manager(checkpoint=crash))
        start = self.command("start")
        result = interrupted.execute("habitats", start)
        self.assertEqual(result["status"], "unknown", result)
        native = self.make_session(self.make_manager(driver=LinuxQemuDriver()))
        with self.linux_proc("87654321-4321-4321-8321-cba987654321"):
            observed = native.execute("habitats", self.command("read"))
            self.assertEqual(observed["result"]["habitat"]["state"], "unknown", observed)
            replay = native.execute("habitats", start)
            self.assertEqual(replay["result"]["operation_state"], "unknown", replay)
            rejected = native.execute("habitats", self.command("start"))
            self.assertEqual(rejected["reason"], "original_habitat_unresolved", rejected)
        self.assertEqual(len(self.driver.launches), 1)

    def test_explicit_start_after_host_reboot_preserves_disk_and_original_receipt(self):
        self.driver.host_boot = "12345678-1234-4234-8234-123456789abc"
        self.allocate()
        started = self.start()
        original = self.manager.allocation(self.context, self.member)
        self.driver.processes.clear()
        self.driver.missing_runtime_observer = LinuxQemuDriver()
        self.driver.host_boot = "87654321-4321-4321-8321-cba987654321"
        with self.linux_proc(self.driver.host_boot):
            observed = self.session.execute("habitats", self.command("read"))
            self.assertEqual(observed["result"]["habitat"]["state"], "stopped", observed)
            restarted = self.start()
            current = self.manager.allocation(self.context, self.member)
            self.assertEqual(self.session.lookup(started["operation"]), started)
        self.assertEqual(restarted["result"]["habitat"]["state"], "running", restarted)
        self.assertNotEqual(current.start_id, original.start_id)
        self.assertNotEqual(current.vm_uuid, original.vm_uuid)
        self.assertEqual(current.disk_path, original.disk_path)
        with current.disk_path.open("rb") as stream:
            self.assertEqual(stream.read(14), b"fixture-volume")
        self.assertEqual(len(list(self.manager.root.glob("*/state.raw"))), 1)
        self.assertEqual(len(self.driver.launches), 2)

    def test_lost_stop_reply_reconciles_without_reissuing_quit(self):
        self.allocate()
        self.start()
        def crash(event):
            if event == "stop_dispatched":
                raise RuntimeError("lost quit reply")
        session = self.make_session(self.make_manager(checkpoint=crash))
        command = self.command("stop")
        result = session.execute("habitats", command)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(self.session.lookup(result["operation"])["result"]["operation_state"], "completed")
        self.assertEqual(session.execute("habitats", command)["result"]["operation_state"], "completed")
        self.assertEqual(len(self.driver.stops), 1)

    def test_pid_reuse_never_authorizes_a_foreign_process(self):
        self.allocate()
        self.start()
        original = self.manager.allocation(self.context, self.member)
        self.driver.processes[original.start_id] = {"state": "running", "pid": 9999,
            "process_start": "foreign", "host_boot": "fixture-boot"}
        self.assertFalse(self.manager.verify(original))
        result = self.session.execute("habitats", self.command("stop"))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(self.driver.stops, [])

    def test_native_command_has_nat_and_no_host_share_or_tcg_fallback(self):
        self.allocate()
        self.start()
        allocation = self.manager.allocation(self.context, self.member)
        command = LinuxQemuDriver().command(allocation)
        self.assertIn("q35,accel=kvm,dump-guest-core=off,mem-merge=off", command)
        self.assertTrue(command[command.index("-netdev") + 1].startswith("user,"))
        self.assertNotIn("-kernel", command)
        self.assertNotIn("-initrd", command)
        self.assertIn("-fw_cfg", command)
        self.assertIn("-nodefaults", command)
        self.assertIn("-no-user-config", command)
        self.assertNotIn("-virtfs", command)
        self.assertNotIn("-fsdev", command)
        self.assertNotIn("tcg", " ".join(command))
        self.assertEqual(command.count("-serial"), 2)

    def test_stop_intent_before_launch_prevents_later_process_dispatch(self):
        self.allocate()
        stops = []
        def stop_at_intent(event):
            if event == "start_intent":
                stops.append(self.session.execute("habitats", self.command("stop")))
        result = self.make_session(self.make_manager(checkpoint=stop_at_intent)).execute(
            "habitats", self.command("start"))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(stops[0]["status"], "unknown")
        self.assertEqual(self.driver.launches, [])
        self.assertEqual(self.driver.stops, [])

    def test_unknown_stop_cannot_dispatch_a_second_stop_operation(self):
        self.allocate()
        self.start()
        def crash(event):
            if event == "stop_intent":
                raise RuntimeError("lost coordinator before quit")
        result = self.make_session(self.make_manager(checkpoint=crash)).execute(
            "habitats", self.command("stop"))
        self.assertEqual(result["status"], "unknown")
        second = self.session.execute("habitats", self.command("stop"))
        self.assertEqual(second["reason"], "original_stop_unresolved")
        self.assertEqual(self.driver.stops, [])


if __name__ == "__main__":
    unittest.main()
