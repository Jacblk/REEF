"""Offline operator commands for the Debian habitat and its boot disk snapshot."""

from functools import partial
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import Core, CoreService
from reef.habitats import QemuManager
from tests.core import test_optional_model, test_runtime, test_service_recovery
from tests.habitats import test_network
from tests.habitats._image import raw_image


class HabitatCommandTests(unittest.TestCase):
    module = "tests.habitats._network"
    invoke = test_optional_model.OptionalModelCommandTests.invoke

    def test_provision_rejects_a_size_matched_blank_disk_before_creating_a_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "uninstalled.raw"
            with image.open("xb") as stream:
                image.chmod(0o600)
                stream.truncate(32 * 1048576)
            root = Path(folder) / "core"
            with self.assertRaisesRegex(ValueError, "MBR"):
                Core.provision(root, image=image, principal="operator", disk_mb=32)
            self.assertFalse(root.exists())

    @unittest.skipUnless(os.name == "posix", "Group write permissions require POSIX file modes")
    def test_provision_rejects_a_group_writable_boot_image_before_creating_a_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            image = raw_image(folder)
            image.chmod(0o664)
            root = Path(folder) / "core"
            with self.assertRaisesRegex(ValueError, "Invalid habitat file binding"):
                Core.provision(root, image=image, principal="operator", disk_mb=32)
            self.assertFalse(root.exists())

    def test_open_cannot_silently_repin_a_template_when_the_saved_digest_is_lost(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Core.provision(Path(folder) / "core", image=raw_image(folder),
                                  principal="operator", disk_mb=32)
            saved = root / "core.json"
            profile = json.loads(saved.read_text(encoding="ascii"))
            del profile["image_sha256"]
            saved.write_text(json.dumps(profile), encoding="ascii")
            with self.assertRaisesRegex(ValueError, "template"):
                Core(root, principal="operator", host_boot=str(uuid4()))

    def test_debian_defaults_include_the_os_in_the_single_disk_budget(self):
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "trixie.raw"
            with patch.object(QemuManager, "pin_image", return_value=(image, "a" * 64)) as pin:
                root = Core.provision(Path(folder) / "core", image=image, principal="operator")
            pin.assert_called_once_with(image, 20480)
            profile = json.loads((root / "core.json").read_text(encoding="ascii"))
            self.assertEqual((profile["memory_mb"], profile["disk_mb"]), (1024, 20480))

    def test_linux_acceptance_can_restrict_one_foreground_launcher_without_a_service(self):
        guide = Path(__file__).resolve().parents[2] / "docs/linux-acceptance.md"
        steps = guide.read_text(encoding="utf-8").partition("## Member QEMU boot")[2].partition("\n## ")[0]
        self.assertIn("partial(QemuManager,restrict_network=True)", "".join(steps.split()))
        with tempfile.TemporaryDirectory() as folder:
            root = Core.provision(Path(folder) / "core", image=raw_image(folder),
                                  principal="operator", disk_mb=32)
            with patch("reef.core._impl.runtime.linux_identity", return_value=("operator", str(uuid4()))):
                core = Core(root, habitat_factory=partial(QemuManager, restrict_network=True))
                ordinary = Core(root)
            guest = test_network._allocation(root)
            with (patch("shutil.which", return_value="qemu-system-x86_64"),
                  patch.object(Path, "read_text", return_value="32768 60999")):
                for instance, restricted in ((core, True), (ordinary, False)):
                    driver = instance.habitats.driver
                    self.assertFalse(driver.managed_guests)
                    command = driver.command(guest)
                    network = command[command.index("-netdev") + 1]
                    self.assertEqual("restrict=on" in network.split(","), restricted)

    @unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0,
                         "The Core operator requires non-root Linux")
    def test_hardware_commands_allocate_and_append_once_without_powering_on(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "core"
            self.invoke(root, "init", "--image", str(raw_image(folder)), "--disk-mb", "32")
            self.invoke(root, "register-deepseek")
            created = self.invoke(root, "create", "--name", "Fern", "--connection", "deepseek-flash",
                                  "--operation-id", uuid4().hex)
            member = created["result"]["member"]["member_id"]
            initial = self.invoke(root, "allocate", "--member", member, "--operation-id", uuid4().hex,
                                  "--vcpus", "2", "--memory-mb", "768", "--disk-mb", "48")
            vm = initial["result"]["habitat"]
            self.assertEqual((vm["state"], vm["vcpus"], vm["memory_mb"]), ("ready", 2, 768))
            edit = ("configure-habitat", "--member", member, "--operation-id", uuid4().hex,
                    "--vcpus", "1", "--memory-mb", "512", "--append-disk-mb", "32")
            changed = self.invoke(root, *edit)
            self.assertEqual(self.invoke(root, *edit)["result"], changed["result"])
            vm = self.invoke(root, "habitat", "--member", member)["result"]["habitat"]
            self.assertEqual((vm["state"], vm["vcpus"], vm["memory_mb"]), ("ready", 1, 512))
            self.assertEqual(vm["disk_bytes"], 48 * 1048576)
            self.assertEqual(vm["data_disk_bytes"], [32 * 1048576])
            reply = self.invoke(root, "habitat-capacity")["result"]
            self.assertEqual(reply["ports"]["available_blocks"], 247)
            self.assertEqual(reply["habitats"]["reserved_disk_bytes"], (48 * 2 + 32) * 1048576)
            self.assertGreater(reply["storage"]["habitats_allocated_bytes"], 0)
            self.assertNotIn(member, str(reply))
            change = self.invoke(root, "migrate-ports", "--member", member, "--operation-id", uuid4().hex,
                                 "--expected-first", "32640", "--target-first", "2048")
            self.assertEqual(change["result"]["habitat"]["host_port_start"], 2048)
            query = self.invoke(root, "habitat-capacity", "--member", member)["result"]
            self.assertEqual(query["ports"]["assignment"],
                             {"state": "held", "host_port_start": 2048, "host_port_end": 2175})
            plan = self.invoke(root, "preview-deployment", "--memory-mb", "1536")["result"]
            self.assertEqual(plan["affected"][0]["member_id"], member)
            versions = ("--expected-version", plan["current_version"], "--target-version", plan["target_version"])
            updated = self.invoke(root, "set-habitat-defaults", "--memory-mb", "1536", *versions)
            self.assertEqual(updated["result"]["migrated"], 0)
            self.assertEqual(self.invoke(root, "habitat", "--member", member)["result"]["habitat"]["memory_mb"], 512)

    @unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0,
                         "The Core operator requires non-root Linux")
    def test_snapshot_and_restore_are_independent_original_habitat_commands(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "core"
            self.invoke(root, "init", "--image", str(raw_image(folder)), "--disk-mb", "32")
            self.invoke(root, "register-deepseek")
            created = self.invoke(root, "create", "--name", "Fern", "--connection", "deepseek-flash",
                                  "--operation-id", uuid4().hex)
            member = created["result"]["member"]["member_id"]
            for action in ("allocate", "snapshot", "restore"):
                operation = uuid4().hex
                result = self.invoke(root, action, "--member", member, "--operation-id", operation)
                self.assertEqual(result["result"]["operation_state"], "completed")
                self.assertEqual(result["result"]["habitat"]["memory_mb"], 1024)
                receipt = self.invoke(root, "lookup", "--capability", "habitats", "--operation-id", operation)
                self.assertEqual(receipt["result"], result["result"])


class HabitatServiceTests(unittest.TestCase):
    setUp = test_runtime.CoreRuntimeTests.setUp
    reopen = test_runtime.CoreRuntimeTests.reopen
    member = test_runtime.CoreRuntimeTests.member
    wait_receipt = test_service_recovery.CoreServiceRecoveryTests.wait_receipt

    def test_stop_does_not_wait_for_another_members_installation(self):
        import threading
        import time

        first = self.member("First", start=False)
        second = self.member("Second")
        entered, release = threading.Event(), threading.Event()

        def hold(point):
            if point == "allocation_binding":
                entered.set()
                release.wait(8)

        self.core.habitats.checkpoint = hold
        allocate, stop = uuid4().hex, uuid4().hex
        with CoreService(self.core) as service:
            try:
                service.request("allocate", operation_id=allocate, member_id=first)
                self.assertTrue(entered.wait(3))
                reply = service.request("stop", operation_id=stop, member_id=second)
                self.assertEqual(reply["status"], "known", reply)
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    status = service.request("lookup", operation_id=stop)["result"]
                    if status["state"] not in {"accepted", "running"}:
                        break
                    time.sleep(.01)
                self.assertEqual(status["state"], "settled", status)
                self.assertEqual(service.request("habitat", member_id=second)["result"]["habitat_state"], "stopped")
            finally:
                release.set()
            self.wait_receipt(service, allocate, "settled")

    def test_restart_recovers_committed_hardware_and_disk_changes_without_redelivery(self):
        import sqlite3
        import threading
        from tests.core.test_habitat_console import HardwareAdvisor

        member = self.member()
        advisor = HardwareAdvisor()
        self.factories["decision_model"] = advisor
        for action in ("stop", "habitat_configure", "habitat_apply_suggestion", "habitat_snapshot", "habitat_restore"):
            with self.subTest(action=action):
                op, lost = uuid4().hex, threading.Event()
                settings = {"append_disk_mb": 32} if action == "habitat_configure" else {}
                with CoreService(self.reopen()) as service:
                    update = service._update

                    def lose_final_write(db, key, subject, phase, outcome, now=None):
                        if key == op and phase == "settled":
                            lost.set()
                            raise sqlite3.OperationalError("lost completion")
                        return update(db, key, subject, phase, outcome, now)

                    with patch.object(service, "_update", side_effect=lose_final_write):
                        sent = service.request(action, member_id=member, operation_id=op, **settings)
                        self.assertEqual(sent["status"], "known", sent)
                        self.assertTrue(lost.wait(5))
                with CoreService(self.reopen()) as service:
                    original = service.request("lookup", operation_id=op)["result"]
                    self.assertEqual(original["state"], "settled", original)
                    self.assertEqual(original["outcome"]["operation_state"], "completed")
                    self.assertEqual(service.request(action, member_id=member, operation_id=op,
                                                     **settings)["result"], original)
        self.assertEqual(len(advisor.requests), 1)
        self.assertEqual(len(self.core.habitats.allocation(self.core.context, member).data_disks), 2)

    def test_pinned_exit_settles_launch_but_does_not_repeat_it(self):
        member, op = self.member(start=False), uuid4().hex
        self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
        launch = self.driver.launch

        def exit_early(*args, **kwargs):
            identity = launch(*args, **kwargs)
            self.driver.runtimes[self.driver.launches[-1].start_id] = {"state": "stopped"}
            return identity

        with CoreService(self.core) as service, patch.object(self.driver, "launch", side_effect=exit_early):
            service.request("start", member_id=member, operation_id=op)
            original = self.wait_receipt(service, op, "settled")
            self.assertEqual(original["outcome"]["operation_state"], "failed")
            self.assertEqual(original["outcome"]["reason"], "original_runtime_stopped")
        with CoreService(self.reopen()) as service:
            self.assertEqual(service.request("start", member_id=member, operation_id=op)["result"], original)
            self.assertEqual(len(self.driver.launches), 1)
            fresh = uuid4().hex
            service.request("start", member_id=member, operation_id=fresh)
            self.assertEqual(self.wait_receipt(service, fresh, "settled")["outcome"]["operation_state"], "completed")
            self.assertEqual(len(self.driver.launches), 2)

    def test_busy_configuration_is_a_definitive_refusal_before_dispatch(self):
        from reef.core._impl.runtime import _configuration_lock

        member, op = self.member(), uuid4().hex
        with CoreService(self.core) as service:
            with _configuration_lock(self.core.root):
                service.request("stop", member_id=member, operation_id=op)
                refused = self.wait_receipt(service, op, "settled")
                self.assertEqual(refused["outcome"]["reason"], "configuration_busy")
            self.assertEqual(self.core.habitats.lookup(self.core.context, op).reason, "operation_not_found")
            fresh = uuid4().hex
            service.request("stop", member_id=member, operation_id=fresh)
            self.assertEqual(self.wait_receipt(service, fresh, "settled")["outcome"]["operation_state"], "completed")

    def test_guest_snapshot_is_a_detached_mutation_and_desktop_snapshot_stays_read_only(self):
        member = self.member()
        with CoreService(self.core) as service:
            summary = service.request("snapshot")
            self.assertEqual(summary["result"]["members"][0]["habitat_state"], "running")
            operation = uuid4().hex
            invalid = service.request("habitat_snapshot", member_id=member)
            self.assertEqual(invalid["reason"], "invalid_service_request")
            accepted = service.request("habitat_snapshot", member_id=member, operation_id=operation)
            self.assertEqual(accepted["status"], "known", accepted)
            saved = self.wait_receipt(service, operation, "settled")
            self.assertEqual(saved["outcome"]["operation_state"], "completed", saved)
            self.assertEqual(service.request("habitat_snapshot", member_id=member,
                                             operation_id=operation)["result"], saved)
            conflict = service.request("habitat_restore", member_id=member, operation_id=operation)
            self.assertEqual(conflict["reason"], "operation_conflict")
            restore = uuid4().hex
            accepted = service.request("habitat_restore", member_id=member, operation_id=restore)
            self.assertEqual(accepted["status"], "known", accepted)
            restored = self.wait_receipt(service, restore, "settled")
            self.assertEqual(restored["outcome"]["operation_state"], "completed", restored)
            self.assertEqual(service.request("habitat", member_id=member)["result"]["habitat_state"], "stopped")
            self.assertEqual(self.model_requests, [])

    def test_habitat_read_reports_the_assigned_ports_and_budget_without_private_paths(self):
        member = self.member()
        allocation = self.core.habitats.allocation(self.core.context, member)
        with CoreService(self.core) as service:
            view = service.request("habitat", member_id=member)["result"]
            capacity = service.request("habitat_capacity")["result"]
            self.assertEqual(capacity["ports"]["assigned_blocks"], 1)
            self.assertEqual(capacity["enrollment"]["occupied_members"], 1)
            self.assertNotIn(member, str(capacity))
            query = service.request("habitat_capacity", member_id=member)
            self.assertEqual(query["status"], "known", query)
            self.assertEqual(query["result"]["ports"]["assignment"]["host_port_start"], allocation.host_port_start)
            self.assertNotIn(str(self.root), str(query))
            self.assertEqual(service.request("habitat_capacity", member_id=uuid4().hex)["status"], "rejected")
            self.assertEqual(view["host_port_start"], allocation.host_port_start)
            self.assertEqual(view["host_port_end"], allocation.host_port_start + 127)
            self.assertEqual(view["memory_mb"], allocation.memory_mb)
            self.assertEqual(view["disk_bytes"], allocation.disk_bytes)
            self.assertNotIn(str(self.root), str(view))
            self.assertEqual(self.channels, [])

    def test_service_restart_reconciles_the_original_allocation_receipt_without_starting(self):
        member, op = self.member(start=False), uuid4().hex

        def interrupt(event):
            if event == "allocation_disk":
                raise RuntimeError("lost service worker")

        with patch.object(self.core.habitats, "checkpoint", side_effect=interrupt), CoreService(self.core) as service:
            accepted = service.request("allocate", member_id=member, operation_id=op, memory_mb=512)
            self.assertEqual(accepted["status"], "known", accepted)
            self.wait_receipt(service, op, "unknown")
        pending = self.reopen()
        with CoreService(pending) as service:
            receipt = self.wait_receipt(service, op, "settled")
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
            self.assertEqual(service.request("allocate", member_id=member, memory_mb=512, operation_id=op)["result"],
                             receipt)
            self.assertEqual(service.request("habitat", member_id=member)["result"]["memory_mb"], 512)
            self.assertEqual(service.request("habitat_capacity")["result"]["ports"]["assigned_blocks"], 1)
        self.assertFalse(self.driver.launches)
        self.assertFalse(self.model_requests)

    def test_default_change_is_previewed_and_only_new_allocations_use_the_new_budget(self):
        member = self.member(start=False)
        initial = self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
        plan = self.core.preview_deployment(memory_mb=2048, vcpus=2)
        self.assertEqual([x["member_id"] for x in plan["affected"]], [member])
        self.assertEqual(plan["changed_defaults"], ["memory_mb", "vcpus"])
        self.assertEqual(plan["current_version"], initial["result"]["habitat"]["deployment_version"])
        with self.assertRaisesRegex(ValueError, "changed"):
            self.core.set_habitat_defaults(plan["current_version"], plan["target_version"], memory_mb=4096)
        self.assertEqual(self.reopen().profile["memory_mb"], 1024)
        self.core.set_habitat_defaults(plan["current_version"], plan["target_version"], memory_mb=2048, vcpus=2)
        new = self.member(start=False)
        next_vm = self.core.execute("habitats", "allocate", {"member_id": new}, uuid4().hex)
        self.assertEqual(next_vm["result"]["habitat"]["memory_mb"], 2048)
        reopened = self.reopen()
        old = reopened.execute("habitats", "read", {"member_id": member})
        self.assertEqual(old["result"]["habitat"]["memory_mb"], 1024)
        request = {"member_id": member, "expected_version": plan["current_version"],
                   "target_version": plan["target_version"]}
        migration = reopened.execute("habitats", "migrate_deployment", request, uuid4().hex)
        self.assertEqual(migration["status"], "known", migration)
        self.assertEqual(migration["result"]["habitat"]["memory_mb"], 1024)
        self.assertEqual(reopened.preview_deployment()["affected"], [])
        self.assertEqual(reopened.preview_deployment()["rollback"][0]["member_id"], member)
        with CoreService(reopened) as service:
            back = service.request("preview_deployment")["result"]["rollback"][0]
            op = uuid4().hex
            receipt = service.request("rollback_deployment", member_id=member, operation_id=op,
                                      expected_version=back["version"], target_version=back["target_version"])
            self.assertEqual(receipt["status"], "known", receipt)
            self.assertEqual(self.wait_receipt(service, op, "settled")["outcome"]["operation_state"], "completed")
        self.assertFalse(self.driver.launches)

    def test_interrupted_service_allocation_can_move_its_block_and_settle_the_original(self):
        member, op = self.member(start=False), uuid4().hex

        def interrupt(event):
            if event == "allocation_disk":
                raise RuntimeError("lost reply")

        with CoreService(self.core) as service:
            with patch.object(self.core.habitats, "checkpoint", side_effect=interrupt):
                service.request("allocate", member_id=member, operation_id=op)
                self.wait_receipt(service, op, "unknown")
            blocked = service.request("start", member_id=member, operation_id=uuid4().hex)
            self.assertEqual(blocked["reason"], "original_operation_unresolved")
            with patch("reef.habitats._impl.network.bound_ports", return_value={1125}):
                moved = uuid4().hex
                result = service.request("migrate_ports", member_id=member, operation_id=moved,
                                         expected_first=32640, target_first=2048)
                self.assertEqual(result["status"], "known", result)
                self.assertEqual(self.wait_receipt(service, moved, "settled")["outcome"]["status"], "known")
                pending = service.request("habitat", member_id=member)["result"]
                self.assertEqual((pending["habitat_state"], pending["host_port_start"]), ("preparing", 2048))
                self.assertEqual(service.request("resume_allocation", member_id=member, operation_id=op)
                                 ["status"], "known")
                self.assertEqual(self.wait_receipt(service, op, "settled")["outcome"]["operation_state"], "completed")
            self.assertEqual(service.request("habitat", member_id=member)["result"]["host_port_start"], 2048)
        self.assertFalse(self.driver.launches)

    def test_recovery_of_delegated_installation_never_repeats_the_decision(self):
        from tests.core.test_habitat_console import HardwareAdvisor

        member, op = self.member(start=False), uuid4().hex
        advisor = HardwareAdvisor()
        advisor.choice = "reduce"
        self.factories["decision_model"] = advisor
        core = self.reopen()

        def interrupt(event):
            if event == "allocation_binding":
                raise RuntimeError("lost service worker")

        with patch.object(core.habitats, "checkpoint", side_effect=interrupt), CoreService(core) as service:
            accepted = service.request("habitat_apply_suggestion", member_id=member, operation_id=op)
            self.assertEqual(accepted["status"], "known", accepted)
            self.wait_receipt(service, op, "unknown")
        self.assertEqual(len(advisor.requests), 1)
        with CoreService(self.reopen()) as service:
            receipt = self.wait_receipt(service, op, "settled")
            self.assertEqual(receipt["outcome"]["operation_state"], "completed")
            self.assertEqual(service.request("habitat", member_id=member)["result"]["memory_mb"], 512)
        self.assertEqual(len(advisor.requests), 1)
        self.assertFalse(self.driver.launches)

    def test_service_stays_responsive_during_recovery_of_another_members_disk(self):
        import threading

        member, other, op = self.member(start=False), self.member(start=False), uuid4().hex
        entered, finish = threading.Event(), threading.Event()

        def interrupt(event):
            if event == "allocation_intent":
                raise RuntimeError("lost service worker")

        with patch.object(self.core.habitats, "checkpoint", side_effect=interrupt), CoreService(self.core) as service:
            service.request("allocate", member_id=member, operation_id=op)
            self.wait_receipt(service, op, "unknown")
        pending = self.reopen()

        def hold(event):
            if event == "allocation_binding" and not entered.is_set():
                entered.set()
                if not finish.wait(5):
                    raise RuntimeError("service never became available")

        with patch.object(pending.habitats, "checkpoint", side_effect=hold), CoreService(pending) as service:
            try:
                self.assertTrue(entered.wait(3))
                self.assertEqual(service.request("habitat", member_id=member)["result"]["habitat_state"], "preparing")
                self.assertEqual(service.request("resume_allocation", member_id=member, operation_id=op)["reason"],
                                 "member_busy")
                second = uuid4().hex
                accepted = service.request("allocate", member_id=other, operation_id=second)
                self.assertEqual(accepted["status"], "known", accepted)
                self.assertEqual(self.wait_receipt(service, second, "settled")["outcome"]["status"], "known")
            finally:
                finish.set()
            self.assertEqual(self.wait_receipt(service, op, "settled")["outcome"]["operation_state"], "completed")

    def test_lost_service_reply_after_deployment_commit_does_not_block_rollback(self):
        member = self.member(start=False)
        initial = self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
        old = initial["result"]["habitat"]["deployment_version"]
        plan = self.core.preview_deployment(memory_mb=2048)
        self.core.set_habitat_defaults(plan["current_version"], plan["target_version"], memory_mb=2048)
        op, back = uuid4().hex, uuid4().hex

        def interrupt(event):
            if event == "migrate_deployment_published":
                raise RuntimeError("lost receipt")

        with patch.object(self.core.habitats, "checkpoint", side_effect=interrupt), CoreService(self.core) as service:
            response = service.request("migrate_deployment", member_id=member, operation_id=op,
                                       expected_version=old, target_version=plan["target_version"])
            self.assertEqual(response["status"], "known", response)
            self.wait_receipt(service, op, "unknown")
        with CoreService(self.reopen()) as service:
            self.assertEqual(self.wait_receipt(service, op, "settled")["outcome"]["operation_state"], "completed")
            result = service.request("rollback_deployment", member_id=member, operation_id=back,
                                     expected_version=plan["target_version"], target_version=old)
            self.assertEqual(result["status"], "known", result)
            self.assertEqual(self.wait_receipt(service, back, "settled")["outcome"]["operation_state"], "completed")
        self.assertFalse(self.driver.launches)

    def test_bad_migration_receipt_cannot_prevent_recovery_of_other_guests(self):
        from contextlib import closing
        import sqlite3

        members = [self.member("Old", start=False), self.member("Other", start=False)]
        for member in members:
            self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
        plan = self.core.preview_deployment(memory_mb=2048)
        self.core.set_habitat_defaults(plan["current_version"], plan["target_version"], memory_mb=2048)
        operations = [uuid4().hex, uuid4().hex]

        def interrupt(event):
            if event == "migrate_deployment_published":
                raise RuntimeError("lost reply")

        with patch.object(self.core.habitats, "checkpoint", side_effect=interrupt), CoreService(self.core) as service:
            for member, op in zip(members, operations):
                response = service.request("migrate_deployment", member_id=member, operation_id=op,
                                           expected_version=plan["current_version"], target_version=plan["target_version"])
                self.assertEqual(response["status"], "known", response)
                self.wait_receipt(service, op, "unknown")
        with closing(sqlite3.connect(self.core.habitats.path)) as db, db:
            db.execute("UPDATE operations SET result='[' WHERE operation_id=?", (operations[0],))
        with CoreService(self.reopen()) as service:
            self.wait_receipt(service, operations[0], "unknown")
            self.wait_receipt(service, operations[1], "settled")
            self.assertEqual(service.request("habitat_capacity")["result"]["ports"]["assigned_blocks"], 2)
        self.assertFalse(self.driver.launches)
