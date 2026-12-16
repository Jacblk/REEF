"""Offline launch admission and reconciliation of the original start."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import os
from pathlib import Path
import socket
import sys
import tempfile
import unittest
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from reef._foundation import unix_socket_address
from reef.habitats import QemuManager
from reef.habitats._impl.qemu import LinuxQemuDriver, SocketPathTooLong, check_socket_paths
from tests.habitats.test_manager import HabitatFixture


class StartPreflightTests(HabitatFixture):
    def test_incomplete_boot_identity_cannot_confirm_a_running_process(self):
        self.allocate()
        command = self.command("start")
        self.driver.host_boot = None
        result = self.session.execute("habitats", command)
        self.assertEqual(result["status"], "unknown")
        launched, = self.driver.launches
        fresh = self.make_manager()
        self.assertEqual(fresh.allocation(self.context, self.member).state, "unknown")
        self.assertEqual(self.session.execute("habitats", self.command("start"))["reason"],
                         "original_habitat_unresolved")
        for invalid in ("", " ", True, 7):
            self.driver.processes[launched.start_id]["host_boot"] = invalid
            self.assertEqual(fresh.allocation(self.context, self.member).state, "unknown")
        self.driver.processes[launched.start_id]["host_boot"] = "fixture-boot"
        repaired = fresh.reconcile_start(self.context, self.member, command["operation_id"])
        self.assertEqual(repaired.result["operation_state"], "completed")
        self.assertEqual(len(self.driver.launches), 1)

    def test_driver_socket_budget_is_checked_before_intent(self):
        self.allocate()
        command = self.command("start")
        self.driver.socket_path_limit = 1
        result = self.session.execute("habitats", command)
        self.assertEqual(self.driver.launches, [])
        self.assertEqual(result["status"], "rejected", result)
        self.assertEqual(result["reason"], "runtime_socket_path_too_long")
        self.assertEqual(self.manager.allocation(self.context, self.member).state, "ready")
        self.assertEqual(self.session.lookup(result["operation"])["reason"], "operation_not_found")
        self.driver.socket_path_limit = 200
        self.assertEqual(self.session.execute("habitats", command)["result"]["operation_state"], "completed")

    def test_revocation_before_dispatch_does_not_strand_the_habitat(self):
        self.allocate()

        def revoke(event):
            if event == "start_intent":
                self.allowed = False

        session = self.make_session(self.make_manager(checkpoint=revoke))
        result = session.execute("habitats", self.command("start"))
        self.assertFalse(self.driver.launches)
        self.allowed = True
        self.assertEqual(self.make_manager().allocation(self.context, self.member).state, "ready")
        self.start()

    def test_crash_before_dispatch_can_only_close_the_original_reservation(self):
        self.allocate()

        def crash(event):
            if event == "start_intent":
                raise RuntimeError("lost worker")

        command = self.command("start")
        result = self.make_session(self.make_manager(checkpoint=crash)).execute("habitats", command)
        self.assertEqual(result["status"], "unknown")
        original = command["operation_id"]
        fresh = self.make_manager()
        self.assertEqual(fresh.pending_starts(self.context), [(self.member, original)])
        self.assertEqual(self.make_session(fresh).execute("habitats", self.command("start"))["status"], "rejected")
        self.assertEqual(fresh.reconcile_start(self.context, self.create_member(), original).status, "rejected")
        self.allowed = False
        self.assertEqual(fresh.reconcile_start(self.context, self.member, original).status, "rejected")
        self.allowed = True
        resolved = fresh.reconcile_start(self.context, self.member, original)
        self.assertEqual(resolved.result["operation_state"], "failed")
        self.assertFalse(resolved.result["dispatched"])
        self.assertEqual(self.session.execute("habitats", command)["result"], resolved.result)
        self.assertEqual(fresh.runtime_commitments(self.context), [])
        self.assertFalse(self.driver.launches)
        self.start()

    def test_full_control_and_qmp_at_100_and_101_bytes_including_chinese(self):
        self.allocate()
        self.start()
        sample = self.driver.launches[0]
        suffix = os.fsencode(sample.control_path)[len(os.fsencode(self.manager.root)):]
        self.driver.socket_path_limit = 100
        for length in (100, 101):
            with self.subTest(length=length):
                # Use actual generated names, independent of the Core layout.
                folder = tempfile.TemporaryDirectory(prefix="h", dir="/tmp")
                self.addCleanup(folder.cleanup)
                prefix = Path(folder.name) / "海"
                root = Path(str(prefix) + "a" * (length - len(suffix) - len(os.fsencode(prefix))))
                QemuManager.provision(root)
                manager = QemuManager(root, members=self.members, authorize=self.authorize,
                                      image=self.image, disk_mb=32, driver=self.driver)
                session = self.make_session(manager)
                member = self.create_member()
                self.assertEqual(session.execute("habitats", self.command("allocate", member))["status"], "known")
                before = len(self.driver.launches)
                result = session.execute("habitats", self.command("start", member))
                if length == 100:
                    self.assertEqual(result["result"]["operation_state"], "completed")
                    self.assertEqual(len(self.driver.launches), before + 1)
                else:
                    self.assertEqual(result["reason"], "runtime_socket_path_too_long", result)
                    self.assertEqual(result["result"]["socket_path_bytes"], {"control": 101, "qmp": 101})
                    self.assertEqual(result["result"]["limit_bytes"], 100)
                    self.assertIn("shorter", result["result"]["remedy"])
                    self.assertNotIn(str(root), str(result))
                    self.assertEqual(len(self.driver.launches), before)
                    self.assertEqual(manager.runtime_commitments(self.context), [])
                    self.driver.socket_path_limit = 101
                    self.assertEqual(session.execute("habitats", self.command("start", member))["status"], "known")
                launched = self.driver.launches[-1]
                for path in (launched.control_path, launched.qmp_path):
                    self.assertEqual(len(os.fsencode(path)), length)
                    self.assertLess(len(str(path)), length)
                    self.assertEqual(path.parent, root / member)

    def test_changed_disk_permissions_after_reservation_keep_last_stopped_identity(self):
        self.allocate()
        old = self.start()
        self.session.execute("habitats", self.command("stop"))
        previous = self.manager.allocation(self.context, self.member)

        def expose(event):
            if event == "start_intent":
                previous.disk_path.chmod(0o644)

        session = self.make_session(self.make_manager(checkpoint=expose))
        failed = session.execute("habitats", self.command("start"))
        receipt = self.session.lookup(failed["operation"])
        self.assertEqual(receipt["result"]["operation_state"], "failed", receipt)
        self.assertEqual(len(self.driver.launches), 1)
        self.assertEqual(self.make_manager().allocation(self.context, self.member), previous)
        self.assertEqual(self.session.lookup(old["operation"]), old)
        previous.disk_path.chmod(0o600)
        self.start()
        self.assertEqual(len(self.driver.launches), 2)

    def test_concurrent_start_and_reconciliation_cannot_steal_a_live_reservation(self):
        self.allocate()
        entered, release = Event(), Event()

        def pause(event):
            if event == "start_intent":
                entered.set()
                release.wait(10)

        original = self.command("start")
        session = self.make_session(self.make_manager(checkpoint=pause))
        with ThreadPoolExecutor(max_workers=1) as work:
            first = work.submit(session.execute, "habitats", original)
            try:
                self.assertTrue(entered.wait(5))
                self.assertEqual(self.session.execute("habitats", self.command("start"))["status"], "rejected")
                self.assertEqual(self.session.execute("habitats", original)["result"]["operation_state"], "unknown")
                outcome = self.manager.reconcile_start(self.context, self.member, original["operation_id"])
                self.assertEqual(outcome.reason, "concurrent_habitat_operation")
                self.assertFalse(self.driver.launches)
            finally:
                release.set()
            self.assertEqual(first.result()["result"]["operation_state"], "completed")
        self.assertEqual(len(self.driver.launches), 1)

    def test_driver_exception_after_launch_requires_original_observation_and_pins_receipt(self):
        self.allocate()
        launch = self.driver.launch

        def lose_reply(allocation, *, authorize):
            launch(allocation, authorize=authorize)
            raise ValueError("lost reply")

        with patch.object(self.driver, "launch", side_effect=lose_reply):
            result = self.session.execute("habitats", self.command("start"))
        self.assertEqual(result["status"], "unknown")
        started, = self.driver.launches
        operation = result["operation"]["operation_id"]
        fresh = self.make_manager()
        with patch.object(self.driver, "observe", return_value={"state": "unknown"}):
            self.assertEqual(fresh.reconcile_start(self.context, self.member, operation).result["operation_state"],
                             "unknown")
            self.assertEqual(self.session.execute("habitats", self.command("start"))["reason"],
                             "original_habitat_unresolved")
            self.assertEqual(fresh.purge_member(self.context, self.member).status, "unknown")
            self.assertTrue(started.disk_path.exists())
        settled = fresh.reconcile_start(self.context, self.member, operation)
        self.assertEqual(settled.result["operation_state"], "completed")
        self.assertEqual(len(self.driver.launches), 1)
        identity = self.driver.processes[started.start_id]
        for field in ("host_boot", "process_start"):
            with patch.dict(identity, {field: "different"}):
                changed = fresh.allocation(self.context, self.member)
                self.assertEqual(changed.state, "unknown")
                self.assertFalse(fresh.verify(changed))
        self.assertEqual(self.session.execute("habitats", self.command("stop"))["status"], "known")
        self.start()
        self.assertEqual(self.make_manager().lookup(self.context, operation), settled)
        self.assertEqual(len(self.driver.launches), 2)

    def test_driver_preparation_failure_before_authorization_records_no_dispatch(self):
        self.allocate()
        command = self.command("start")
        self.driver.dispatch_on_authorize = True
        with patch.object(self.driver, "launch", side_effect=ValueError("late preparation failure")):
            result = self.session.execute("habitats", command)
        self.assertEqual(self.driver.launches, [])
        receipt = self.session.lookup(result["operation"])
        self.assertEqual(receipt["result"]["operation_state"], "failed")
        self.assertFalse(receipt["result"]["dispatched"])
        self.assertEqual(self.session.execute("habitats", command), receipt)
        self.assertFalse(self.manager.pending_starts(self.context))
        self.start()

    def test_lost_reply_requires_original_qmp_uuid_name_and_peer_before_reboot(self):
        self.allocate()

        def crash(event):
            if event == "qemu_dispatched":
                raise RuntimeError("lost reply")

        command = self.command("start")
        session = self.make_session(self.make_manager(checkpoint=crash))
        result = session.execute("habitats", command)
        start = self.driver.launches[0]
        operation = command["operation_id"]
        manager = self.make_manager(driver=LinuxQemuDriver())
        self.assertEqual(manager.pending_starts(self.context), [(self.member, operation)])
        peer = {"pid": 9283, "host_boot": str(uuid4()), "process_start": "17"}
        # Simulate a private socket and QMP responses. No hypervisor is started.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as endpoint:
            with unix_socket_address(start.qmp_path) as address:
                endpoint.bind(address)
            with self.linux_proc(peer["host_boot"], pid=peer["pid"], process_start="17"), \
                    patch("reef.habitats._impl.qemu.Qmp") as qmp:
                connection = qmp.return_value
                connection.identity = peer
                answers = {"query-uuid": {"UUID": start.vm_uuid}, "query-name": {"name": "reef-" + self.member},
                           "query-status": {"status": "running", "running": True}}
                connection.command.side_effect = answers.__getitem__
                for field in ("query-name", "query-uuid", "query-status"):
                    with self.subTest(field=field), patch.dict(answers, {field: {}}):
                        observed = manager.reconcile_start(self.context, self.member, operation)
                        self.assertEqual(observed.result["operation_state"], "unknown")
                with patch.dict(peer, process_start="18"):
                    self.assertEqual(manager.reconcile_start(self.context, self.member, operation)
                                     .result["operation_state"], "unknown")
                settled = manager.reconcile_start(self.context, self.member, operation)
                self.assertEqual(settled.result["operation_state"], "completed")
                self.assertEqual(settled.result["habitat"]["pid"], peer["pid"])
        self.assertEqual(manager.pending_starts(self.context), [])
        with self.linux_proc(str(uuid4())):
            self.assertEqual(manager.allocation(self.context, self.member).state, "stopped")
            self.assertEqual(self.session.lookup(result["operation"])["result"], settled.result)
        self.assertEqual(len(self.driver.launches), 1)

    def test_no_pid_or_socket_cannot_turn_a_possible_dispatch_into_a_nonlaunch(self):
        self.allocate()
        command = self.command("start")
        with patch.object(self.driver, "launch", side_effect=FileNotFoundError("missing reply")):
            result = self.session.execute("habitats", command)
        self.assertEqual(result["status"], "unknown")
        fresh = self.make_manager()
        with patch.object(self.driver, "observe", return_value={"state": "stopped"}):
            self.assertEqual(fresh.reconcile_start(self.context, self.member,
                                                   command["operation_id"]).result["operation_state"], "unknown")
            self.assertEqual(fresh.allocation(self.context, self.member).state, "unknown")
            self.assertEqual(self.session.execute("habitats", self.command("start"))["reason"],
                             "original_habitat_unresolved")
            self.assertEqual(self.session.execute("habitats", self.command("restore"))["reason"],
                             "original_habitat_unresolved")
        self.assertFalse(self.driver.launches)


    def test_missing_running_identity_does_not_verify_the_saved_process(self):
        self.allocate()
        self.start()
        original = self.manager.allocation(self.context, self.member)
        with patch.object(self.driver, "observe", return_value={"state": "running"}):
            self.assertFalse(self.manager.verify(original))

    def test_departure_interrupted_after_retirement_keeps_stop_and_release_evidence(self):
        self.allocate()

        def crash(event):
            if event == "qemu_dispatched":
                raise RuntimeError("lost receipt")

        session = self.make_session(self.make_manager(checkpoint=crash))
        self.assertEqual(session.execute("habitats", self.command("start"))["status"], "unknown")
        self.member_session.execute("members", self.command("remove"))
        disk = self.driver.launches[0].disk_path
        with patch("shutil.rmtree", side_effect=OSError("interrupted")):
            self.assertEqual(self.manager.purge_member(self.context, self.member).status, "unknown")
        self.assertTrue(disk.exists())
        fresh = self.make_manager()
        self.assertEqual(fresh.runtime_commitments(self.context), [])
        self.assertEqual(fresh.port_capacity(self.context)["assigned_blocks"], 0)
        self.assertEqual(fresh.purge_member(self.context, self.member).status, "known")
        self.assertEqual(len(self.driver.stops), 1)
        self.assertFalse(disk.exists())


class InstallationPreflightTests(HabitatFixture):
    def test_missing_template_does_not_claim_resources_or_consume_the_id(self):
        command = self.command("allocate")
        offline = self.image.rename(self.root / "offline")
        result = self.session.execute("habitats", command)
        self.assertEqual(result["reason"], "debian_image_unavailable")
        self.assertEqual(self.session.lookup(result["operation"])["reason"], "operation_not_found")
        self.assertFalse((self.manager.root / self.member).exists())
        self.assertFalse(self.manager.pending_allocations(self.context))
        offline.rename(self.image)
        self.assertEqual(self.session.execute("habitats", command)["result"]["operation_state"], "completed")

    def test_legacy_reservation_without_a_pinned_profile_stays_unconfirmed(self):
        def crash(event):
            if event == "allocation_intent":
                raise RuntimeError("interrupted before any files")

        session = self.make_session(self.make_manager(checkpoint=crash))
        command = self.command("allocate")
        result = session.execute("habitats", command)
        with self.manager._db(write=True) as db:
            db.execute("UPDATE allocations SET profile=NULL")
        fresh = self.make_manager()
        op = command["operation_id"]
        self.assertIn((self.member, op), fresh.pending_allocations(self.context))
        self.assertEqual(fresh.resume_allocation(self.context, self.member, op).reason,
                         "original_allocation_unconfirmed")
        self.assertEqual(self.session.lookup(result["operation"])["status"], "unknown")
        self.assertEqual(self.session.execute("habitats", self.command("allocate"))["reason"],
                         "habitat_already_allocated")
        self.assertFalse((fresh.root / self.member).exists())

    def test_failed_first_copy_resumes_same_installation_only_when_prefix_is_proven(self):
        for partial in (False, True):
            with self.subTest(partial=partial):
                member = self.create_member()
                command = self.command("allocate", member)

                def unavailable(source, disk, *args, **kwargs):
                    if partial:
                        with disk.open("xb") as stream:
                            disk.chmod(0o600)
                            stream.write(b"partial")
                    raise FileNotFoundError("image builder unavailable")

                with patch("reef.habitats._impl.snapshots.copy_disk", side_effect=unavailable):
                    result = self.session.execute("habitats", command)
                self.assertEqual(result["status"], "unknown")
                self.assertEqual(self.session.lookup(result["operation"])["status"], "unknown")
                fresh = self.make_manager()
                operation = command["operation_id"]
                self.assertIn((member, operation), fresh.pending_allocations(self.context))
                self.assertEqual(self.session.execute("habitats", self.command("allocate", member))["reason"],
                                 "habitat_already_allocated")
                disk = fresh.root / member / "state.raw"
                self.assertEqual(disk.exists(), partial)
                outcome = fresh.resume_allocation(self.context, member, operation)
                if partial:
                    self.assertEqual(outcome.status, "unknown")
                    self.assertEqual(fresh.purge_member(self.context, member).status, "unknown")
                    self.assertEqual(disk.read_bytes(), b"partial")
                    self.assertEqual(self.session.execute("habitats", self.command("start", member))["status"],
                                     "rejected")
                else:
                    self.assertEqual(outcome.result["operation_state"], "completed", outcome)
                    self.assertEqual(self.session.execute("habitats", command)["result"], outcome.result)
                    self.assertEqual(self.session.lookup(result["operation"])["result"], outcome.result)
        self.assertEqual(fresh.port_capacity(self.context)["assigned_blocks"], 2)
        self.assertFalse(self.driver.launches)


class SocketAddressTests(HabitatFixture):
    def test_control_and_qmp_are_budgeted_independently(self):
        self.allocate()
        self.start()
        allocation, = self.driver.launches
        self.driver.socket_path_limit = 100
        for name in ("control", "qmp"):
            with self.subTest(socket=name):
                folder = Path("/short")
                allocation = replace(allocation, runtime_dir=folder, control_path=folder / "control",
                                     qmp_path=folder / "qmp")
                leaf = "海" + "a" * (100 - len(os.fsencode(folder / "海")))
                vm = replace(allocation, **{name + "_path": folder / leaf})
                check_socket_paths(vm, self.driver)
                vm = replace(vm, **{name + "_path": folder / (leaf + "a")})
                with self.assertRaises(SocketPathTooLong) as error:
                    check_socket_paths(vm, self.driver)
                self.assertEqual(error.exception.details["socket_path_bytes"][name], 101)

    @unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0, "Non-root Linux contract")
    def test_managed_long_path_uses_same_private_directory_and_unchanged_identity(self):
        self.allocate()
        self.start()
        vm, = self.driver.launches
        directory = vm.runtime_dir.rename(vm.runtime_dir.with_name("长," * 32))
        moved = replace(vm, runtime_dir=directory, disk_path=directory / vm.disk_path.name,
                        control_path=directory / vm.control_path.name, qmp_path=directory / vm.qmp_path.name)
        managed = LinuxQemuDriver(managed_guests=True)
        identity = self.driver.processes[vm.start_id]
        with (patch("os.access", return_value=True), patch("subprocess.Popen", side_effect=AssertionError("No VM")),
              patch.object(managed, "_manager", side_effect=["254", "yes", "", str(identity["pid"])]) as manager,
              patch("reef.habitats._impl.qemu.process_identity", return_value=identity)):
            self.assertEqual(managed.launch(moved, authorize=lambda: True), identity)
        command = manager.call_args_list[2].args[0]
        self.assertIn("--working-directory=" + str(directory), command)
        self.assertIn("unix:" + vm.qmp_path.name + ",server=on,wait=off", command)
        self.assertIn("socket,id=reefctl,path=" + vm.control_path.name + ",server=on,wait=off", command)
        self.assertIn(vm.vm_uuid, command)
        self.assertIn("--property=UMask=0077", command)
