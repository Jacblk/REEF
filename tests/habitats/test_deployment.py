"""Deployment defaults, offline migration and independent rollback."""

from unittest.mock import patch

from reef.habitats._impl.qemu import LinuxQemuDriver
from tests.habitats.test_manager import HabitatFixture


class DeploymentTests(HabitatFixture):
    def action(self, manager, action, **settings):
        request = self.command(action)
        request["arguments"].update(settings)
        return self.make_session(manager).execute("habitats", request)

    def test_new_defaults_do_not_invalidate_old_hardware_guest_snapshot_or_program(self):
        guest = self.allocate()["result"]["habitat"]
        prior = self.action(self.manager, "configure", memory_mb=1536, vcpus=2, append_disk_mb=32)
        self.assertEqual(prior["status"], "known", prior)
        changes = ({"memory_mb": 2048}, {"vcpus": 4}, {"image_sha256": "e" * 64},
                   {"disk_mb": 64, "image_sha256": self.manager.image_sha256}, {"qemu_binary": "qemu-alternate"})
        for change in changes:
            with self.subTest(default=next(iter(change))):
                manager = self.make_manager(**change)
                for action, options in (("configure", {"vcpus": 2}), ("snapshot", {}), ("restore", {}),
                                        ("start", {}), ("stop", {})):
                    reply = self.action(manager, action, **options)
                    self.assertEqual(reply["status"], "known", reply)
                    value = reply["result"]["habitat"]
                    self.assertEqual((value["memory_mb"], value["vcpus"], value["data_disk_bytes"],
                                      value["disk_bytes"], value["host_port_start"]),
                                     (1536, 2, [32 * 1048576], 32 * 1048576, 31744))
                    self.assertEqual(value["deployment_version"], guest["deployment_version"])
                command = LinuxQemuDriver(qemu_binary="replacement").command(self.driver.launches[-1])
                self.assertEqual(command[0], str(self.program))
        updated = self.make_manager(memory_mb=2048)
        second = self.create_member()
        reply = self.make_session(updated).execute("habitats", self.command("allocate", second))
        self.assertEqual(reply["result"]["habitat"]["memory_mb"], 2048)
        self.assertNotEqual(reply["result"]["habitat"]["deployment_version"], guest["deployment_version"])

    def test_preview_explicit_upgrade_and_rollback_preserve_every_guest_file(self):
        original = self.allocate()["result"]["habitat"]
        self.action(self.manager, "configure", memory_mb=768, vcpus=3, append_disk_mb=32)
        guest = self.manager.allocation(self.context, self.member)
        with guest.disk_path.open("r+b") as stream:
            stream.write(b"chosen snapshot")
        self.action(self.manager, "snapshot")
        with guest.disk_path.open("r+b") as stream:
            stream.write(b"private changes")
        with guest.data_disks[0][0].open("r+b") as stream:
            stream.write(b"more data")
        before = {f.name: f.stat().st_ctime_ns for f in guest.runtime_dir.iterdir()}
        upgraded = self.make_manager(memory_mb=3072, image_sha256="a" * 64)
        plan = upgraded.preview_deployment(self.context)
        self.assertEqual(plan["additional_guest_bytes"], 0)
        self.assertEqual(len(plan["affected"]), 1)
        item = plan["affected"][0]
        self.assertEqual((item["member_id"], item["version"], item["state"]),
                         (self.member, original["deployment_version"], "ready"))
        self.assertEqual(item["compatibility"], "compatible")
        self.assertNotIn(str(self.root), str(plan))
        request = self.command("migrate_deployment")
        request["arguments"].update(expected_version=item["version"], target_version=plan["target_version"])
        result = self.make_session(upgraded).execute("habitats", request)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["habitat"]["deployment_version"], plan["target_version"])
        self.assertEqual(upgraded.preview_deployment(self.context)["affected"], [])
        self.assertEqual(self.make_session(upgraded).execute("habitats", request), result)
        current = upgraded.allocation(self.context, self.member)
        self.assertEqual((current.memory_mb, current.vcpus, current.data_disks, current.image_sha256,
                          current.host_port_start), (768, 3, guest.data_disks, guest.image_sha256, 31744))
        back = self.action(upgraded, "rollback_deployment", expected_version=plan["target_version"],
                           target_version=item["version"])
        self.assertEqual(back["status"], "known", back)
        self.assertEqual(back["result"]["habitat"]["deployment_version"], original["deployment_version"])
        self.assertEqual({f.name: f.stat().st_ctime_ns for f in guest.runtime_dir.iterdir()}, before)
        self.assertFalse(self.driver.launches)
        self.assertFalse(self.driver.stops)

    def test_migration_refuses_live_or_stale_guests_and_rolls_back_a_publication_failure(self):
        original = self.allocate()["result"]["habitat"]
        manager = self.make_manager(memory_mb=2048)
        plan = manager.preview_deployment(self.context)
        change = {"expected_version": original["deployment_version"], "target_version": plan["target_version"]}
        denied = self.action(manager, "migrate_deployment", **{**change, "expected_version": "0" * 64})
        self.assertEqual(denied["reason"], "habitat_deployment_changed")
        self.start()
        start = self.driver.launches[0].start_id
        for state in ("running", "unknown"):
            self.driver.processes[start]["state"] = state
            self.assertEqual(self.action(manager, "migrate_deployment", **change)["reason"], "stopped_habitat_required")
        self.driver.processes[start]["state"] = "stopped"

        def fail(event):
            if event == "migrate_deployment_publishing":
                raise RuntimeError("interrupted atomic commit")

        with patch.object(manager, "checkpoint", side_effect=fail):
            self.assertEqual(self.action(manager, "migrate_deployment", **change)["status"], "unknown")
        current = manager.allocation(self.context, self.member)
        self.assertEqual(current.deployment_version, original["deployment_version"])
        with (current.runtime_dir / "snapshot.raw").open("r+b") as slot:
            slot.write(b"tampered")
        self.assertEqual(self.action(manager, "migrate_deployment", **change)["reason"], "habitat_disk_unconfirmed")
        self.assertEqual(manager.allocation(self.context, self.member), current)
        self.assertEqual(self.driver.stops, [])

    def test_replacement_of_a_named_program_is_detected_without_executing_it(self):
        binary = self.root / "qemu-system-x86_64"
        binary.write_bytes(b"fixture-v1")
        binary.chmod(0o700)
        manager = self.make_manager(qemu_binary=str(binary))
        guest = self.action(manager, "allocate")["result"]["habitat"]
        self.action(manager, "start")
        self.action(manager, "stop")
        binary.write_bytes(b"fixture-v2")
        with self.assertRaisesRegex(ValueError, "^qemu_binary_changed$"):
            LinuxQemuDriver().command(self.driver.launches[-1])
        target = self.make_manager(qemu_binary=str(binary))
        plan = target.preview_deployment(self.context)
        self.assertEqual(plan["affected"][0]["compatibility"], "runtime_verification_required")
        change = {"expected_version": guest["deployment_version"], "target_version": plan["target_version"]}
        unverified = self.action(target, "migrate_deployment", **change)
        self.assertEqual(unverified["reason"], "habitat_runtime_unverified")
        approved = self.action(target, "migrate_deployment", **change, verified_runtime=plan["target_runtime_sha256"])
        self.assertEqual(approved["status"], "known", approved)
        reverted = self.action(target, "rollback_deployment", expected_version=plan["target_version"],
                               target_version=guest["deployment_version"])
        self.assertEqual(reverted["reason"], "habitat_runtime_unverified")

    def test_matching_legacy_defaults_can_still_be_proved_after_a_mismatched_reopen(self):
        import json

        from reef._foundation import canonical, digest

        self.allocate()
        with self.manager._db(write=True) as db:
            profile = json.loads(db.execute("SELECT profile FROM allocations").fetchone()[0])
            profile.pop("deployment")
            signature = digest({"image_sha256": self.manager.image_sha256, "memory_mb": 1024, "vcpus": 1,
                                "disk_bytes": 32 * 1048576, "qemu_binary": "qemu-system-x86_64"})
            db.execute("UPDATE allocations SET profile=?,configuration=?", (canonical(profile), signature))
        wrong = self.make_manager(memory_mb=2048)
        self.assertEqual(self.action(wrong, "start")["reason"], "habitat_configuration_changed")
        self.assertFalse(self.driver.launches)
        verified = self.make_manager()
        self.assertEqual(self.action(verified, "start")["status"], "known")
        self.assertEqual(len(self.driver.launches), 1)

    def test_a_missing_install_time_program_requires_verified_binding_before_native_use(self):
        program = self.root / "qemu-system-x86_64-later"
        original = self.make_manager(qemu_binary=str(program))
        guest = self.action(original, "allocate")["result"]["habitat"]
        self.action(original, "start")
        self.action(original, "stop")
        program.write_bytes(b"newly installed runtime")
        program.chmod(0o700)
        with self.assertRaisesRegex(ValueError, "^qemu_binary_unverified$"):
            LinuxQemuDriver().command(self.driver.launches[-1])
        target = self.make_manager(qemu_binary=str(program))
        plan = target.preview_deployment(self.context)
        change = {"expected_version": guest["deployment_version"], "target_version": plan["target_version"],
                  "verified_runtime": plan["target_runtime_sha256"]}
        program.write_bytes(b"changed after approval")
        denied = self.action(target, "migrate_deployment", **change)
        self.assertEqual(denied["reason"], "habitat_runtime_unverified")
        program.write_bytes(b"newly installed runtime")
        self.assertEqual(self.action(target, "migrate_deployment", **change)["status"], "known")
        self.action(target, "start")
        self.assertEqual(LinuxQemuDriver().command(self.driver.launches[-1])[0], str(program))
