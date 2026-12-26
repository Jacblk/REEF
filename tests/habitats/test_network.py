"""Offline Linux port allocation and QEMU launch contracts."""

from dataclasses import replace
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from reef.habitats import QemuAllocation
from reef.habitats._impl.qemu import LinuxQemuDriver
from reef.habitats._impl.network import allocate_ports, validate_ports


class PortRangeTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux bind semantics")
    def test_exclusive_tcp_bind_before_listen_is_detected_even_when_the_table_misses_it(self):
        import socket
        from reef.habitats._impl import network

        with socket.socket() as reserved, patch.object(network, "bound_ports", return_value=set()):
            reserved.bind(("127.0.0.1", 0))
            port = reserved.getsockname()[1]
            first = port - port % 128
            with self.assertRaisesRegex(ValueError, "^habitat_ports_in_use$"):
                network.check_ports_free(first)

    def test_allocation_walks_registered_blocks_from_high_to_low(self):
        with patch.object(Path, "read_text", return_value="32768\t60999\n"):
            self.assertEqual(allocate_ports([]), 32640)
            self.assertEqual(allocate_ports([32640]), 32512)
            self.assertEqual(allocate_ports([1024]), 32640)
            below = list(range(1024, 32768, 128))
            below.remove(32512)
            self.assertEqual(allocate_ports(below), 32512)
            with self.assertRaises(ValueError):
                allocate_ports(range(1024, 49152, 128))

        # 49024–49151 is the highest whole block inside 1024–49151.
        # 49152 stays a saved alignment and is not a new claim.
        with patch.object(Path, "read_text", return_value="1024 4095"):
            self.assertEqual(allocate_ports([]), 49024)
            self.assertEqual(allocate_ports([49024, 49152, 65408]), 48896)
            validate_ports(49152)
            validate_ports(65408)
            with self.assertRaises(ValueError):
                allocate_ports([*range(1024, 49152, 128), 49152])

        # The endpoints are inclusive, even when one ephemeral port
        # straddles the end or the beginning of an otherwise free block.
        with patch.object(Path, "read_text", return_value="1151 1280"):
            self.assertEqual(allocate_ports([]), 49024)
            for first in (1024, 1152, 1280):
                with self.subTest(first=first), self.assertRaises(ValueError):
                    validate_ports(first)
            validate_ports(1408)
            validate_ports(49024)
            validate_ports(65408)

    def test_bad_host_or_corrupt_ledger_never_defaults_to_a_guess(self):
        for value in ("", "1024", "65535 1", "1 65536", "0 1", "a b", "1 2 3", "1_0 20"):
            with self.subTest(value=value), patch.object(Path, "read_text", return_value=value):
                with self.assertRaises(ValueError):
                    allocate_ports([])
                with self.assertRaises(ValueError):
                    validate_ports(2048)
        with patch.object(Path, "read_text", side_effect=PermissionError):
            with self.assertRaises(ValueError):
                allocate_ports([])
        with patch.object(Path, "read_text", return_value="32768 60999"):
            for malformed in (True, None, 1024.0, 0, 1025, 65536):
                with self.subTest(malformed=malformed):
                    with self.assertRaises(ValueError):
                        allocate_ports([malformed])
                    with self.assertRaises(ValueError):
                        validate_ports(malformed)
            with self.assertRaises(ValueError):
                allocate_ports([1024, 1024])


def _allocation(directory):
    return QemuAllocation(
        member_id="a" * 32, scope="reef", state="starting", memory_mb=1024, vcpus=1,
        disk_bytes=20 * 1024**3, runtime_dir=directory, disk_path=directory / "state.raw",
        image_sha256="b" * 64, start_id="c" * 32, vm_uuid="cccccccc-cccc-cccc-cccc-cccccccccccc",
        qmp_path=directory / "q.sock", control_path=directory / "c.sock", host_port_start=65408)


class LaunchTests(unittest.TestCase):
    def test_public_range_is_inclusive_and_hides_host_storage(self):
        public = _allocation(Path("/private/fixture")).public()
        self.assertEqual(public["host_port_start"], 65408)
        self.assertEqual(public["host_port_end"], 65535)
        self.assertTrue(public["external_network"])
        self.assertFalse(public["host_filesystem_shared"])
        self.assertNotIn("/private", str(public))

    def test_command_boots_only_the_assigned_disk_and_forwards_every_tcp_and_udp_port(self):
        allocation = _allocation(Path("/private/fixture"))
        with patch("shutil.which", return_value="qemu-system-x86_64"), \
                patch.object(Path, "read_text", return_value="32768 60999"):
            command = LinuxQemuDriver().command(allocation)
        self.assertNotIn("-kernel", command)
        self.assertNotIn("-initrd", command)
        self.assertNotIn("-append", command)
        self.assertIn("file=" + str(allocation.disk_path) + ",format=raw,", command[command.index("-drive") + 1])
        self.assertIn("virtio-blk-pci,drive=state,bootindex=1", command)
        self.assertEqual(command[command.index("-fw_cfg") + 1],
            "name=opt/reef/member,file=" + str(allocation.runtime_dir / "member.json"))
        self.assertIn("virtio-net-pci,netdev=reefnet", command)
        backend = command[command.index("-netdev") + 1]
        self.assertLess(len(backend.encode("ascii")), 131072)
        name, identifier, *rules = backend.split(",")
        self.assertEqual((name, identifier), ("user", "id=reefnet"))
        self.assertEqual(len(rules), 256)
        self.assertEqual(set(rules), {f"hostfwd={protocol}:0.0.0.0:{port}-:{port}"
            for protocol in ("tcp", "udp") for port in range(65408, 65536)})

    def test_restricted_network_blocks_guest_routing_and_keeps_explicit_forwards(self):
        allocation = _allocation(Path("/private/fixture"))
        with patch("shutil.which", return_value="qemu-system-x86_64"), \
                patch.object(Path, "read_text", return_value="32768 60999"):
            for managed in (True, False):
                command = LinuxQemuDriver(managed_guests=managed, restrict_network=True).command(allocation)
                network = command[command.index("-netdev") + 1]
                self.assertTrue(network.startswith("user,id=reefnet,restrict=on,"))
                self.assertEqual(network.count("hostfwd="), 256)
                self.assertEqual(set(network.split(",")[3:]), {
                    f"hostfwd={protocol}:0.0.0.0:{port}-:{port}"
                    for protocol in ("tcp", "udp") for port in range(65408, 65536)
                })
        with self.assertRaises(ValueError):
            LinuxQemuDriver(restrict_network="off")

    def test_changed_ephemeral_range_and_option_injection_refuse_command(self):
        allocation = _allocation(Path("/private/fixture"))
        with patch("shutil.which", return_value="qemu-system-x86_64"), \
                patch.object(Path, "read_text", return_value="1024 4095"):
            for changed in (replace(allocation, host_port_start=2048),
                            replace(allocation, host_port_start=None),
                            replace(allocation, runtime_dir=Path("/private/dir,file=extra"))):
                with self.subTest(changed=changed), self.assertRaises(ValueError):
                    LinuxQemuDriver().command(changed)


@unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() != 0,
                     "The native launch contract uses a non-root Linux account")
class LaunchPreflightTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.vm = replace(_allocation(root), disk_bytes=8)
        self.vm.disk_path.write_bytes(b"testdisk")
        self.vm.disk_path.chmod(0o600)
        self.binding = root / "member.json"
        self.binding.write_bytes(b'{"principal":"' + b"a" * 32 + b'","scope":"reef"}')
        self.binding.chmod(0o600)
        self.driver = LinuxQemuDriver()
        self.enterContext(patch("shutil.which", return_value="/usr/bin/qemu-system-x86_64"))
        self.enterContext(patch("os.access", return_value=True))
        self.enterContext(patch("reef.habitats._impl.network.block_bindable", return_value=True))
        self.fd_limit = self.enterContext(patch("resource.getrlimit", return_value=(4096, 4096)))
        self.launch = self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("No VM")))
        self.sockets = {}
        original = Path.open

        def open_file(path, *args, **kwargs):
            if path == Path("/proc/sys/net/ipv4/ip_local_port_range"):
                return io.StringIO("32768 60999\n")
            if path.parent == Path("/proc/net"):
                return io.StringIO("sl local_address rem_address st\n" + self.sockets.get(path.name, ""))
            return original(path, *args, **kwargs)

        self.enterContext(patch.object(Path, "open", open_file))

    def test_conflict_is_local_only_and_insufficient_descriptors_are_caught_before_spawn(self):
        self.sockets["tcp"] = "0: 0100007F:0400 0100007F:FFFF 01\n"
        self.driver.check_launch(self.vm)
        for name in ("tcp", "udp", "tcp6", "udp6"):
            self.sockets[name] = "0: 00000000:FFFF 00000000:0000 0A\n"
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "habitat_ports_in_use"):
                self.driver.check_launch(self.vm)
            del self.sockets[name]
        self.sockets["udp"] = "0: 0100007F:malformed 00000000:0000 07\n"
        with self.assertRaisesRegex(ValueError, "^habitat_ports_unavailable$"):
            self.driver.check_launch(self.vm)
        self.sockets.clear()
        self.fd_limit.return_value = (383, 4096)
        with self.assertRaisesRegex(ValueError, "qemu_file_limit_too_low"):
            self.driver.check_launch(self.vm)
        self.launch.assert_not_called()

    def test_managed_launch_uses_a_separate_non_restarting_unit_and_the_guest_pid(self):
        from subprocess import CompletedProcess
        managed = LinuxQemuDriver(managed_guests=True)
        identity = {"pid": 8293, "process_start": "7", "host_boot": "9ffcea70-396a-4050-8bf6-0935fc0cb78e"}
        original = Path.open

        def proc_file(path, *args, **kwargs):
            if path == Path("/proc/8293/stat"):
                return io.StringIO("8293 (qemu) S " + "0 " * 18 + "7\n")
            if path == Path("/proc/sys/kernel/random/boot_id"):
                return io.StringIO(identity["host_boot"] + "\n")
            return original(path, *args, **kwargs)

        def run(command, **options):
            self.assertNotIn("HOST_SECRET", options["env"])
            value = "yes" if "--property=Linger" in command else "8293" if "--property=MainPID" in command else "257"
            return CompletedProcess(command, 0, stdout=value)

        with (patch.dict(os.environ, {"HOST_SECRET": "private"}), patch("subprocess.run", side_effect=run) as calls,
              patch.object(Path, "open", proc_file)):
            managed.check_launch(self.vm)
            with self.assertRaises(PermissionError):
                managed.launch(self.vm, authorize=lambda: False)
            self.assertEqual(managed.launch(self.vm, authorize=lambda: True), identity)
            commands = [call.args[0] for call in calls.call_args_list if "systemd-run" in call.args[0][0]]
            self.assertEqual(len(commands), 1)
            self.assertIn("--unit=reef-guest-" + self.vm.start_id + ".service", commands[0])
            self.assertIn("--property=Restart=no", commands[0])
            self.assertIn("--user", commands[0])
            self.assertIn("--expand-environment=no", commands[0])
            self.assertIn("-i", commands[0])
            self.assertIn("hostfwd=tcp:0.0.0.0:65408-:65408", " ".join(commands[0]))
        with patch("subprocess.run", side_effect=OSError()):
            with self.assertRaisesRegex(ValueError, "guest_manager_unavailable"):
                managed.check_launch(self.vm)
        for incompatible in ("", "253", "unverified"):
            with self.subTest(version=incompatible), patch("subprocess.run", return_value=CompletedProcess(
                    [], 0, stdout=incompatible)):
                with self.assertRaisesRegex(ValueError, "guest_manager_unavailable"):
                    managed.check_launch(self.vm)
        with patch("subprocess.run", side_effect=lambda command, **opts: CompletedProcess(command, 0,
                   stdout="no" if "--property=Linger" in command else "257")):
            with self.assertRaisesRegex(ValueError, "guest_manager_unavailable"):
                managed.check_launch(self.vm)
        self.launch.assert_not_called()

    def test_launch_rechecks_files_authority_and_whitelists_process_environment(self):
        self.driver.check_launch(self.vm)
        with self.assertRaises(PermissionError):
            self.driver.launch(self.vm, authorize=lambda: False)
        self.launch.assert_not_called()
        self.binding.write_bytes(self.binding.read_bytes().replace(b"reef", b"evil"))
        with self.assertRaisesRegex(ValueError, "habitat_binding_changed"):
            self.driver.launch(self.vm, authorize=lambda: True)
        self.launch.assert_not_called()
        self.binding.write_bytes(self.binding.read_bytes().replace(b"evil", b"reef"))
        with patch.dict(os.environ, {"OPENAI_API_KEY": "host-only-material"}):
            with self.assertRaisesRegex(AssertionError, "No VM"):
                self.driver.launch(self.vm, authorize=lambda: True)
        self.launch.assert_called_once()
        self.assertTrue(self.launch.call_args.kwargs["close_fds"])
        self.assertNotIn("OPENAI_API_KEY", self.launch.call_args.kwargs["env"])
        self.assertNotIn("host-only-material", str(self.launch.call_args))

    def test_socket_limit_collision_and_disk_permissions_are_preflighted(self):
        with self.assertRaisesRegex(ValueError, "runtime_socket_path_too_long"):
            self.driver.check_launch(replace(self.vm, control_path=self.vm.runtime_dir / ("a" * 108)))
        self.vm.qmp_path.touch()
        with self.assertRaisesRegex(ValueError, "runtime_socket_in_use"):
            self.driver.check_launch(self.vm)
        self.vm.qmp_path.unlink()
        self.vm.disk_path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "habitat_disk_changed"):
            self.driver.check_launch(self.vm)

    def test_long_desktop_paths_use_the_private_runtime_directory_for_direct_launch(self):
        directory = self.vm.runtime_dir / ("Local, " + "海" * 36)
        directory.mkdir(mode=0o700)
        disk = self.vm.disk_path.rename(directory / "state.raw")
        self.binding.rename(directory / "member.json")
        vm = replace(self.vm, runtime_dir=directory, disk_path=disk,
                     qmp_path=directory / "q.sock", control_path=directory / "c.sock")
        with self.assertRaisesRegex(ValueError, "unsupported_qemu_path"):
            self.driver.check_launch(replace(vm, control_path=directory / "bad,server=off"))
        with self.assertRaisesRegex(AssertionError, "No VM"):
            self.driver.launch(vm, authorize=lambda: True)
        self.assertEqual(self.launch.call_args.kwargs["cwd"], directory)
        command = self.launch.call_args.args[0]
        self.assertIn("unix:q.sock,server=on,wait=off", command)
        self.assertIn("name=opt/reef/member,file=member.json", command)
        self.assertNotIn(str(directory), str(command))

    def test_missing_truncated_linked_or_exposed_data_disk_blocks_native_start(self):
        path = self.vm.runtime_dir / "data.raw"
        vm = replace(self.vm, data_disks=((path, 8),))
        with self.assertRaisesRegex(ValueError, "habitat_disk_changed"):
            self.driver.check_launch(vm)
        path.symlink_to(vm.disk_path)
        with self.assertRaisesRegex(ValueError, "habitat_disk_changed"):
            self.driver.check_launch(vm)
        path.unlink()
        path.write_bytes(b"short")
        path.chmod(0o600)
        with self.assertRaisesRegex(ValueError, "habitat_disk_changed"):
            self.driver.check_launch(vm)
        path.write_bytes(b"testdisk")
        self.driver.check_launch(vm)
        path.chmod(0o644)
        with self.assertRaisesRegex(ValueError, "habitat_disk_changed"):
            self.driver.check_launch(vm)
        self.launch.assert_not_called()
