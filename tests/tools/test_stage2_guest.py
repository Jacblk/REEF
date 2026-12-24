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

    def test_selection_checks_the_installed_host_and_each_stopped_copy_separately(self):
        revision = "a" * 40
        host = self.root / "installed"
        shutil.copytree(stage2_guest.SOURCE, host, ignore=shutil.ignore_patterns("__pycache__"))
        (host / "_build.py").write_text(f'COMMIT = "{revision}"\nMODIFIED = False\n')
        candidate = stage2_guest.build(self.base, self.output)
        disk = self.root / "copy.raw"
        shutil.copyfile(self.output, disk)
        self.enterContext(patch.object(stage2_guest, "identity", return_value={"commit": revision, "modified": False}))

        def check(kind="saved", **overrides):
            return stage2_guest.qualify(self.base, self.output, host, disk, **{
                "kind": kind, "revision": revision, "candidate_sha256": candidate["image_sha256"],
                "selected_sha256": candidate["image_sha256"], **overrides})

        for kind in ("template", "saved", "existing"):
            result = check(kind)
            self.assertEqual(result["selection"], kind)
            self.assertEqual(result["base_sha256"], self.original)
            self.assertEqual(result["selected"]["files"], candidate["files"])
        for change in ({"revision": "b" * 40}, {"candidate_sha256": "f" * 64}, {"selected_sha256": "c" * 64}):
            with self.assertRaises(ValueError):
                check(**change)
        stamp = host / "_build.py"
        original = stamp.read_bytes()
        stamp.write_bytes(original + b"extra()\n")
        with self.assertRaises(ValueError):
            check()
        stamp.write_bytes(original)
        with self.assertRaises(ValueError):
            stage2_guest.qualify(self.base, self.output, host, self.output, kind="existing", revision=revision,
                                 candidate_sha256=candidate["image_sha256"], selected_sha256=candidate["image_sha256"])
        module = host / "capabilities/_impl/session.py"
        module.write_text("mismatched installed source")
        with self.assertRaises(ValueError):
            check()
        shutil.copyfile(stage2_guest.SOURCE / "capabilities/_impl/session.py", module)
        shutil.copyfile(self.base, disk)
        with self.assertRaises(ValueError):
            check("existing", selected_sha256=self.original)
