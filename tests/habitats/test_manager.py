"""Core-to-habitat lifecycle behavior, without launching a native hypervisor."""

from dataclasses import replace
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.members import MemberRegistry, MembersAdapter
from reef.habitats import HabitatsAdapter, QemuManager
from reef.habitats._impl.qemu import LinuxQemuDriver


class Driver:
    def __init__(self):
        self.processes, self.launches, self.stops = {}, [], []
        self.disks = []

    def create_disk(self, path, disk_bytes):
        path.write_bytes(b"fixture-volume")
        self.disks.append((path, disk_bytes))

    def launch(self, allocation, *, authorize):
        if not authorize():
            raise PermissionError("revoked")
        self.launches.append(allocation)
        result = {"state": "running", "pid": 1000 + len(self.launches),
                  "process_start": str(len(self.launches)), "host_boot": "fixture-boot"}
        self.processes[allocation.start_id] = result
        return {key: result[key] for key in ("pid", "process_start", "host_boot")}

    def observe(self, allocation):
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


class HabitatTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-habitats-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.kernel, self.initrd = self.root / "vmlinuz", self.root / "initramfs"
        self.kernel.write_bytes(b"trusted-kernel")
        self.initrd.write_bytes(b"trusted-member-image")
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
            "kernel": self.kernel, "initrd": self.initrd, "driver": self.driver, **changes})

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
        self.assertFalse(second["result"]["habitat"]["external_network"])
        self.assertFalse(second["result"]["habitat"]["host_filesystem_shared"])

    def test_member_cannot_provision_its_own_habitat(self):
        context = Context(self.member, self.context.scope, self.context.guest_boot)
        result = self.make_session(context=context).execute("habitats", self.command("allocate"))
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(self.driver.disks, [])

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
        self.assertEqual(len(self.driver.disks), 1)

    def test_member_image_factory_is_invoked_once_and_pinned(self):
        calls = []
        def image(context, member_id):
            calls.append((context, member_id))
            return self.initrd
        session = self.make_session(self.make_manager(initrd=image))
        command = self.command("allocate")
        self.assertEqual(session.execute("habitats", command)["status"], "known")
        self.assertEqual(session.execute("habitats", command)["status"], "known")
        self.assertEqual(calls, [(self.context, self.member)])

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

    def test_native_command_has_no_external_network_host_share_or_tcg_fallback(self):
        self.allocate()
        self.start()
        allocation = self.manager.allocation(self.context, self.member)
        with patch.object(LinuxQemuDriver, "_binary", return_value="qemu-system-x86_64"):
            command = LinuxQemuDriver().command(allocation)
        self.assertIn("q35,accel=kvm,dump-guest-core=off,mem-merge=off", command)
        self.assertEqual(command[command.index("-nic") + 1], "none")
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
