"""Exercise the offline candidate builder with a synthetic ext4 partition."""

from hashlib import sha256
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tools.release import stage2_guest


@unittest.skipUnless(sys.platform == "linux" and all(shutil.which(name) for name in
                     ("debugfs", "e2fsck", "mkfs.ext4")), "Linux e2fsprogs required")
class GuestCandidateTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        tree = self.root / "tree"
        for name in stage2_guest.guest_sources():
            path = tree / name.lstrip("/")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"previous version")
        fs = self.root / "partition"
        subprocess.run(["mkfs.ext4", "-q", "-F", "-d", tree, fs, "31M"], check=True)
        boot = bytearray(1048576)
        boot[510:512] = b"\x55\xaa"
        struct.pack_into("<B3xB3xII", boot, 446, 128, 131, 2048, 31 * 2048)
        self.base = self.root / "base.raw"
        self.base.write_bytes(boot + fs.read_bytes())
        self.output = self.root / "candidate.raw"
        self.original = sha256(self.base.read_bytes()).hexdigest()
        self.enterContext(patch.object(stage2_guest, "GUEST_IMAGE_SHA256", self.original))
        self.enterContext(patch.object(stage2_guest, "DISK_MB", 32))

    def test_new_candidate_matches_source_without_changing_base(self):
        with self.assertRaises(ValueError):
            stage2_guest.verify(self.base)
        report = stage2_guest.build(self.base, self.output)
        self.assertEqual(report, stage2_guest.verify(self.output))
        self.assertEqual(report["image_sha256"], sha256(self.output.read_bytes()).hexdigest())
        self.assertEqual(report["guest_runtime_sha256"], sha256(
            Path("reef/core/_impl/guest_runtime.py").read_bytes()).hexdigest())
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)
        self.assertEqual(sha256(self.base.read_bytes()).hexdigest(), self.original)
        self.assertEqual(self.output.read_bytes()[:1048576], self.base.read_bytes()[:1048576])
        with self.assertRaises(FileExistsError):
            stage2_guest.build(self.base, self.output)

    def test_unpinned_input_or_bad_mbr_never_publishes(self):
        with self.base.open("r+b") as disk:
            disk.seek(462)
            disk.write(b"x")
        with self.assertRaises(ValueError):
            stage2_guest.build(self.base, self.output)
        with patch.object(stage2_guest, "GUEST_IMAGE_SHA256", sha256(self.base.read_bytes()).hexdigest()):
            with self.assertRaises(ValueError):
                stage2_guest.build(self.base, self.output)
        self.assertFalse(self.output.exists())
