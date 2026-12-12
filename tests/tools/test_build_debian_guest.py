"""Exercise the Debian image build at the package manager and disk tool boundary."""

import os
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from tools.build_debian_guest import build_image


@unittest.skipUnless(sys.platform.startswith("linux"), "Debian image build host")
class DebianImageTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name).resolve() / "debian.raw"
        self.calls = []
        self.files = {}
        user = patch("os.geteuid", return_value=1000)
        user.start()
        self.addCleanup(user.stop)

    def run_tool(self, args, *, env, cwd, check):
        self.assertTrue(check)
        self.assertNotIn("REEF_OAUTH_SECRET", env)
        self.calls.append(args)
        if args[0] == "mmdebstrap":
            (cwd / "system.tar").touch()
        elif args[0] == "guestfish":
            with tarfile.open(cwd / "reef.tar") as archive:
                self.files = {item.name: archive.extractfile(item).read() for item in archive}
            with (cwd / "guest.raw").open("r+b") as disk:
                disk.seek(510)
                disk.write(b"\x55\xaa")
        else:
            self.fail(f"Unexpected host command: {args}")
        return subprocess.CompletedProcess(args, 0)

    def test_default_template_boots_writable_trixie_with_only_guest_sources(self):
        with patch.dict(os.environ, REEF_OAUTH_SECRET="never-copy-this-value"), \
                patch("subprocess.run", side_effect=self.run_tool):
            build_image(self.output)
        self.assertEqual(self.output.stat().st_size, 20 * 1024**3)
        self.assertEqual(stat.S_IMODE(self.output.stat().st_mode), 0o600)
        bootstrap, disk = self.calls
        self.assertIn("--variant=minbase", bootstrap)
        self.assertIn("--architectures=amd64", bootstrap)
        self.assertIn("trixie", bootstrap)
        for package in ("linux-image-amd64", "python3", "systemd-sysv", "apt", "initramfs-tools"):
            self.assertIn(package, " ".join(bootstrap))
        self.assertIn("--format=raw", disk)
        self.assertIn("/usr/sbin/grub-install --target=i386-pc /dev/sda", disk)
        self.assertIn("mkfs", disk)
        self.assertIn("ext4", disk)
        self.assertIn("root=LABEL=REEF_ROOT rw", self.files["boot/grub/grub.cfg"].decode())
        self.assertIn(b"virtio_blk", self.files["etc/initramfs-tools/modules"])
        self.assertIn(b"qemu_fw_cfg", self.files["etc/modules-load.d/reef.conf"])
        self.assertIn(b"DHCP=ipv4", self.files["etc/systemd/network/10-reef.network"])
        service = self.files["etc/systemd/system/reef-guest.service"].decode()
        self.assertIn("ExecStart=/usr/bin/python3 -I -B /opt/reef/guest_runtime.py", service)
        self.assertIn("Delegate=yes", service)
        self.assertIn("User=root", service)
        self.assertTrue(any("enable" in arg and "reef-guest.service" in arg for arg in disk))
        self.assertIn("opt/reef/guest_runtime.py", self.files)
        self.assertIn("opt/reef-source/reef/capabilities/_impl/workspace.py", self.files)
        self.assertFalse(any("/reef/core/" in path or "/reef/brains/" in path for path in self.files))
        self.assertNotIn("etc/reef/member.json", self.files)
        self.assertNotIn(b"never-copy-this-value", b"".join(self.files.values()))

    def test_dispatcher_imports_with_only_the_packaged_modules(self):
        with patch("subprocess.run", side_effect=self.run_tool):
            build_image(self.output, disk_mb=4096)
        self.assertEqual(self.output.stat().st_size, 4 * 1024**3)
        root = self.output.parent
        for name, content in self.files.items():
            if name.startswith("opt/"):
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
        # Isolated Python cannot import the local checkout. Loading the module
        # under a non-main name never opens a device or runs a guest command.
        subprocess.run([sys.executable, "-I", "-B", "-c",
            "import runpy, sys\nsys.path.insert(0, 'opt/reef-source')\n"
            "runpy.run_path('opt/reef/guest_runtime.py')"], cwd=root, check=True)

    def test_failure_never_publishes_a_partial_template_or_replaces_an_existing_one(self):
        failure = subprocess.CalledProcessError(1, "guestfish")
        with patch("subprocess.run", side_effect=[None, failure]):
            with self.assertRaises(subprocess.CalledProcessError):
                build_image(self.output)
        self.assertEqual(list(self.output.parent.iterdir()), [])
        self.output.write_bytes(b"keep")
        with patch("subprocess.run") as run:
            with self.assertRaises(ValueError):
                build_image(self.output)
            run.assert_not_called()
        self.assertEqual(self.output.read_bytes(), b"keep")

    def test_unbootable_tool_output_is_not_accepted(self):
        with patch("subprocess.run"):
            with self.assertRaisesRegex(ValueError, "MBR"):
                build_image(self.output)
        self.assertFalse(self.output.exists())

    def test_bootstrap_does_not_preserve_the_build_hosts_dns_backup_or_machine_id(self):
        with patch("subprocess.run", side_effect=self.run_tool):
            build_image(self.output)
        bootstrap, disk = self.calls
        self.assertIn(".resolv.conf.systemd-resolved.bak", " ".join(bootstrap))
        self.assertEqual(self.files["etc/machine-id"], b"")
        self.assertIn("/var/lib/dbus/machine-id", disk)
