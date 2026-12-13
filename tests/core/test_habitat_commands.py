"""Offline operator commands for the Debian habitat and its boot disk snapshot."""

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
from tests.habitats._image import raw_image


class HabitatCommandTests(unittest.TestCase):
    invoke = test_optional_model.OptionalModelCommandTests.invoke

    def test_provision_rejects_a_size_matched_blank_disk_before_creating_a_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "uninstalled.raw"
            with image.open("xb") as stream:
                stream.truncate(32 * 1048576)
            root = Path(folder) / "core"
            with self.assertRaisesRegex(ValueError, "MBR"):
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
            self.assertEqual(view["host_port_start"], allocation.host_port_start)
            self.assertEqual(view["host_port_end"], allocation.host_port_start + 1023)
            self.assertEqual(view["memory_mb"], allocation.memory_mb)
            self.assertEqual(view["disk_bytes"], allocation.disk_bytes)
            self.assertNotIn(str(self.root), str(view))
            self.assertEqual(self.channels, [])
