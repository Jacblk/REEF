"""QEMU hardware choices and append-only data disks, without native guests."""

from pathlib import Path
import stat
from unittest.mock import patch

from reef.capabilities import Context
from reef.habitats._impl.qemu import LinuxQemuDriver
from tests.habitats.test_manager import HabitatFixture


MIB = 1048576


class HardwareTests(HabitatFixture):
    def request(self, action, **choices):
        request = self.command(action)
        request["arguments"].update(choices)
        return request

    def test_birth_overrides_survive_reopen_and_restore_without_resizing_the_template(self):
        self.assertEqual(self.manager.configured_peaks(self.context), (0, 0))
        request = self.request("allocate", disk_mb=48, memory_mb=512, vcpus=4)
        birth = self.session.execute("habitats", request)
        self.assertEqual(birth["status"], "known", birth)
        manager = self.make_manager()
        self.assertEqual(manager.configured_peaks(self.context), (512, 4))
        vm = manager.allocation(self.context, self.member)
        self.assertEqual((vm.disk_bytes, vm.memory_mb, vm.vcpus), (48 * MIB, 512, 4))
        self.assertEqual(vm.disk_path.stat().st_size, 48 * MIB)
        self.assertEqual(self.image.stat().st_size, 32 * MIB)
        with vm.disk_path.open("r+b") as stream:
            stream.seek(-4, 2)
            stream.write(b"mine")
        result = self.make_session(manager).execute("habitats", self.command("restore"))
        self.assertEqual(result["status"], "known", result)
        with vm.disk_path.open("rb") as stream:
            self.assertEqual(stream.read(14), b"fixture-volume")
            stream.seek(-4, 2)
            self.assertEqual(stream.read(), bytes(4))
        other = self.allocate(self.create_member())["result"]["habitat"]
        self.assertEqual((other["disk_bytes"], other["vcpus"]), (32 * MIB, 1))
        self.assertEqual(manager.configured_peaks(self.context), (1024, 4))
        self.assertEqual(self.make_session(manager).execute("habitats", request), birth)
        request["arguments"]["disk_mb"] = 64
        self.assertEqual(self.session.execute("habitats", request)["reason"], "operation_conflict")

    def test_offline_edits_append_once_and_do_not_restore_or_replace_data_volumes(self):
        birth = self.allocate()
        request = self.request("configure", memory_mb=768, vcpus=3, append_disk_mb=64)
        updated = self.session.execute("habitats", request)
        self.assertEqual(updated["status"], "known", updated)
        current = self.manager.allocation(self.context, self.member)
        self.assertEqual(current.data_disk_bytes, (64 * MIB,))
        volume, size = current.data_disks[0]
        self.assertEqual(volume.stat().st_size, size)
        self.assertEqual(stat.S_IMODE(volume.stat().st_mode), 0o600)
        self.assertNotIn(str(volume), str(updated))
        with volume.open("r+b") as stream:
            stream.write(b"personal")
        extra = self.request("configure", append_disk_mb=32)
        self.assertEqual(self.session.execute("habitats", extra)["status"], "known")
        fresh = self.make_session(self.make_manager())
        self.assertEqual(fresh.execute("habitats", request), updated)
        self.assertEqual(fresh.lookup(birth["operation"]), birth)
        request["arguments"]["append_disk_mb"] = 40
        self.assertEqual(fresh.execute("habitats", request)["reason"], "operation_conflict")
        self.assertEqual(fresh.execute("habitats", self.command("restore"))["status"], "known")
        with volume.open("rb") as stream:
            self.assertEqual(stream.read(8), b"personal")
        started = self.start()["result"]["habitat"]
        self.assertEqual(started["data_disk_bytes"], [64 * MIB, 32 * MIB])
        self.assertEqual(started["disk_bytes"], 32 * MIB)
        vm = self.driver.launches[0]
        command = LinuxQemuDriver().command(vm)
        self.assertEqual(command[command.index("-m") + 1], "768")
        self.assertEqual(command[command.index("-smp") + 1], "3")
        drives = [command[i + 1] for i, flag in enumerate(command) if flag == "-drive"]
        self.assertEqual(len(drives), 3)
        # Long Unix socket paths select a runtime-relative launch. Verify the
        # exact disk identity and ordering for both command representations.
        for drive, expected in zip(drives, [vm.disk_path, volume, vm.data_disks[1][0]], strict=True):
            self.assertTrue(drive.startswith("file="))
            supplied = Path(drive.split(",", 1)[0].removeprefix("file="))
            self.assertEqual(vm.runtime_dir / supplied, expected)
        self.assertEqual(sum("bootindex=" in item for item in command), 1)
        for drive in drives[1:]:
            self.assertIn("discard=unmap", drive)
        operator = Context("core", "members:" + self.members.config["registry_id"], self.context.guest_boot)
        with self.manager.recovery_snapshot(operator) as snapshot:
            metadata = snapshot["allocations"][0]["profile"]
            self.assertEqual(metadata["data_disk_bytes"], started["data_disk_bytes"])
            self.assertNotIn(volume.name, str(snapshot))
            self.assertIn("guest_disks", snapshot["uncovered"])

    def test_prepared_template_cannot_be_truncated_or_an_existing_disk_resized(self):
        with self.image.open("r+b") as stream:
            stream.truncate(48 * MIB)
        session = self.make_session(self.make_manager(disk_mb=48))
        request = self.request("allocate", disk_mb=32)
        self.assertEqual(session.execute("habitats", request)["reason"], "birth_disk_smaller_than_template")
        self.assertEqual(session.execute("habitats", self.command("allocate"))["status"], "known")
        for changes in ({}, {"memory_mb": 16}, {"vcpus": True}, {"append_disk_mb": 0},
                        {"disk_mb": 128}, {"data_disk_bytes": []}, {"delete_disk": 1}):
            with self.subTest(changes=changes):
                refused = session.execute("habitats", self.request("configure", **changes))
                self.assertEqual(refused["status"], "rejected", refused)
        current = session.execute("habitats", self.command("read"))["result"]["habitat"]
        self.assertEqual(current["disk_bytes"], 48 * MIB)
        self.assertEqual(current["data_disk_bytes"], [])

    def test_allow_unallocated_does_not_relax_membership_or_scope_checks(self):
        self.assertIsNone(self.manager.allocation(self.context, self.member, allow_unallocated=True))
        with self.assertRaises(ValueError):
            self.manager.allocation(self.context, self.member)
        with self.assertRaises(PermissionError):
            self.manager.allocation(self.context, "f" * 32, allow_unallocated=True)
        self.allocate()
        other = Context("core", "other", self.context.guest_boot)
        with self.assertRaises(PermissionError):
            self.manager.allocation(other, self.member, allow_unallocated=True)

    def test_member_foreign_scope_and_unconfirmed_or_running_vm_cannot_change_hardware(self):
        self.allocate()
        change = self.request("configure", append_disk_mb=32, vcpus=2)
        for context in (Context(self.member, self.context.scope, self.context.guest_boot),
                        Context("core", "other", self.context.guest_boot)):
            refused = self.make_session(context=context).execute("habitats", change)
            self.assertEqual(refused["status"], "rejected")
        self.start()
        for state in ("running", "unknown"):
            self.driver.processes[self.driver.launches[0].start_id]["state"] = state
            refused = self.session.execute("habitats", change)
            self.assertEqual(refused["reason"], "stopped_habitat_required")
            self.assertEqual(self.driver.stops, [])
        self.driver.processes[self.driver.launches[0].start_id]["state"] = "stopped"
        changed = self.session.execute("habitats", change)
        self.assertEqual(changed["status"], "known")
        self.assertEqual(changed["result"]["habitat"]["state"], "stopped")
        self.assertEqual(self.start()["result"]["habitat"]["vcpus"], 2)

    def test_lost_reply_observes_one_append_and_configuration_excludes_start(self):
        self.allocate()
        attempts = []

        def crash(event):
            if event == "configure_intent":
                for request in (self.command("start"), self.request("configure", vcpus=3),
                                self.command("restore")):
                    attempts.append(self.session.execute("habitats", request)["reason"])
            if event == "configure_published":
                raise RuntimeError("lost reply")

        change = self.request("configure", append_disk_mb=32)
        interrupted = self.make_session(self.make_manager(checkpoint=crash)).execute("habitats", change)
        self.assertEqual(interrupted["status"], "unknown")
        self.assertEqual(attempts, ["concurrent_habitat_operation"] * 3)
        replay = self.make_session(self.make_manager()).execute("habitats", change)
        self.assertEqual(replay["status"], "known", replay)
        self.assertEqual(replay, self.session.lookup(interrupted["operation"]))
        self.assertEqual(self.manager.allocation(self.context, self.member).data_disk_bytes, (32 * MIB,))
        self.assertFalse(self.driver.launches)

    def test_revocation_after_intent_does_not_replay_a_configuration(self):
        self.allocate()

        def revoke(event):
            if event == "configure_intent":
                self.allowed = False

        change = self.request("configure", memory_mb=4096, append_disk_mb=64)
        refused = self.make_session(self.make_manager(checkpoint=revoke)).execute("habitats", change)
        self.assertEqual(refused["status"], "unknown")
        self.allowed = True
        self.assertEqual(self.session.execute("habitats", change)["status"], "unknown")
        vm = self.manager.allocation(self.context, self.member)
        self.assertEqual(vm.memory_mb, 1024)
        self.assertFalse(vm.data_disks)
        self.assertFalse(list(vm.runtime_dir.glob("data-*.raw")))

    def test_launch_checks_current_capacity_and_fences_concurrent_configuration(self):
        self.allocate()
        request = self.command("start")

        def check(vm):
            if vm.vcpus == 1:
                self.session.execute("habitats", self.request("configure", vcpus=3))
            else:
                raise ValueError("host_cpu_capacity")

        guarded = self.make_session(self.make_manager(launch_check=check))
        self.assertEqual(guarded.execute("habitats", request)["reason"], "concurrent_habitat_operation")
        self.assertEqual(guarded.execute("habitats", request)["reason"], "host_cpu_capacity")
        self.assertFalse(self.driver.launches)
        start = self.session.execute("habitats", request)
        self.assertEqual(guarded.execute("habitats", request), start)
        self.assertEqual(len(self.driver.launches), 1)

    def test_missing_data_disk_cannot_be_silently_dropped_or_replaced(self):
        self.allocate()
        change = self.request("configure", append_disk_mb=32)
        self.assertEqual(self.session.execute("habitats", change)["status"], "known")
        vm = self.manager.allocation(self.context, self.member)
        volume, _ = vm.data_disks[0]
        volume.rename(volume.with_suffix(".offline"))
        extra = self.request("configure", append_disk_mb=32)
        self.assertEqual(self.session.execute("habitats", extra)["reason"], "habitat_disk_unavailable")
        self.assertEqual(self.session.execute("habitats", self.command("start"))["reason"], "habitat_disk_changed")
        self.assertFalse(self.driver.launches)
        self.assertFalse(volume.exists())
        self.assertEqual(self.manager.allocation(self.context, self.member).data_disks, vm.data_disks)

    def test_removed_member_ceases_to_set_peak_only_when_original_runtime_is_stopped(self):
        self.allocate()
        self.allocate(self.create_member())
        self.start()
        self.session.execute("habitats", self.command("stop"))
        changed = self.session.execute("habitats", self.request("configure", memory_mb=8192, vcpus=16))
        self.assertEqual(changed["status"], "known")
        self.assertEqual(self.manager.configured_peaks(self.context), (8192, 16))
        removed = self.member_session.execute("members", self.command("remove"))
        self.assertEqual(removed["result"]["member"]["identity_state"], "removed")
        self.assertEqual(self.make_manager().configured_peaks(self.context), (1024, 1))
        self.assertTrue(self.manager.release_confirmed(self.context, self.member, self.driver.launches[0].start_id))
        self.assertTrue(self.driver.launches[0].disk_path.exists())

    def test_release_must_match_the_original_runtime_even_after_a_second_stop(self):
        def released(start_id=None):
            return self.manager.release_confirmed(self.context, self.member, start_id)

        self.assertTrue(released())
        self.assertFalse(released("b" * 32))
        self.allocate()
        self.assertTrue(released())
        self.assertFalse(released("b" * 32))
        first = self.start()["result"]["habitat"]["start_id"]
        self.assertFalse(released())
        self.assertFalse(released(first))
        self.session.execute("habitats", self.command("stop"))
        self.assertTrue(released(first))
        self.assertTrue(released())
        second = self.start()["result"]["habitat"]["start_id"]
        self.session.execute("habitats", self.command("stop"))
        self.assertFalse(released(first))
        self.assertTrue(released(second))
        self.driver.processes.clear()
        self.assertFalse(released(second))
        self.assertFalse(released())

    def test_registry_removal_alone_cannot_establish_release_of_a_running_or_unknown_vm(self):
        self.allocate()
        self.start()
        removed = self.member_session.execute("members", self.command("remove"))
        self.assertEqual(removed["result"]["member"]["identity_state"], "removed")
        with self.assertRaises(ValueError):
            self.manager.configured_peaks(self.context)
        self.driver.processes.clear()
        with self.assertRaises(ValueError):
            self.manager.configured_peaks(self.context)

    def test_restart_during_observation_cannot_release_the_previous_vm(self):
        self.allocate()
        first = self.start()["result"]["habitat"]["start_id"]
        self.session.execute("habitats", self.command("stop"))
        observe = self.driver.observe

        def restart(vm):
            original = observe(vm)
            self.driver.observe = observe
            self.start()
            return original

        self.driver.observe = restart
        self.assertFalse(self.manager.release_confirmed(self.context, self.member, first))
        self.assertEqual(len(self.driver.launches), 2)

    def test_inventory_failure_cannot_manufacture_spare_capacity(self):
        self.allocate()
        self.members.authorize = lambda *args: False
        with self.assertRaises(ValueError):
            self.manager.configured_peaks(self.context)

    def test_pending_allocation_is_distinct_from_an_unallocated_member(self):
        def interrupt(event):
            if event == "allocation_intent":
                raise RuntimeError("lost allocation")

        def state():
            return self.session.execute("habitats", self.command("read"))["result"]["habitat"]["state"]

        self.assertEqual(state(), "unavailable")
        interrupted = self.make_session(self.make_manager(checkpoint=interrupt))
        self.assertEqual(interrupted.execute("habitats", self.command("allocate"))["status"], "unknown")
        self.assertEqual(state(), "preparing")
        self.assertFalse(self.manager.release_confirmed(self.context, self.member, None))
        self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 1)
