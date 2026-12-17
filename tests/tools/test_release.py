"""Release validation uses exact package bytes and never runs installed code."""

import hashlib
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tools.release import check


class DistributionChecks(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.guest = self.root / "guest"
        self.guest.mkdir()
        self.manifest = self.guest / "manifest.json"
        self.archive = self.guest / "trixie-amd64.tar.gz"

    def pack(self, *names):
        disk = bytes(510) + b"\x55\xaa" + bytes(1048576 - 512)
        with tarfile.open(self.archive, "w:gz") as archive:
            for name in names:
                entry = tarfile.TarInfo(name)
                entry.size = len(disk)
                archive.addfile(entry, io.BytesIO(disk))
        self.manifest.write_text(json.dumps({
            "version": 1, "disk_mb": 1, "image_sha256": hashlib.sha256(disk).hexdigest(),
            "archive_sha256": check.sha256(self.archive)}), "ascii")

    def test_verify_both_disk_digests_and_the_exact_boot_member_without_extraction(self):
        self.pack("debian.raw")
        check.check_guest(self.guest, disk_mb=1)
        self.assertFalse((self.guest / "debian.raw").exists())
        original = json.loads(self.manifest.read_bytes())
        for key in ("image_sha256", "archive_sha256", "disk_mb", "version"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.manifest.write_text(json.dumps({**original, key: "a" * 64}), "ascii")
                check.check_guest(self.guest, disk_mb=1)
        for names in (("other",), ("debian.raw", "extra")):
            with self.subTest(names=names), self.assertRaises(ValueError):
                self.pack(*names)
                check.check_guest(self.guest, disk_mb=1)

    def test_combined_installer_requires_host_and_guest_notices_and_both_entry_points(self):
        desktop = self.root / "desktop"
        staged = self.root / "staged"
        for base in (self.root, staged):
            for name in ("tools/reef_desktop_bridge.py", "tools/reef_local_setup.py", "reef/__init__.py"):
                file = base / name
                file.parent.mkdir(exist_ok=True, parents=True)
                file.write_text(name)
        (desktop / "build").mkdir(parents=True)
        (desktop / "build/guest").mkdir()
        (desktop / "build/guest/manifest.json").write_bytes(b"manifest")
        (staged / "guest").mkdir()
        (staged / "guest/manifest.json").write_bytes(b"manifest")
        (self.root / "THIRD_PARTY_NOTICES.md").write_bytes(b"Host\n")
        guest = b"/usr/share/doc/grub-pc-bin/copyright\n"
        (desktop / "build/debian-notices.md").write_bytes(guest)
        notice = staged / "THIRD_PARTY_NOTICES.md"
        notice.write_bytes(b"Host\n" + guest)
        (staged / "reef/_build.py").write_text('COMMIT = None\nMODIFIED = None\n')
        source = {"commit": None, "modified": None}
        with (patch.object(check, "ROOT", self.root), patch.object(check, "DESKTOP", desktop),
              patch.object(check, "check_guest") as verifier):
            check.check_combined(staged, source)
            verifier.assert_called_once_with(staged / "guest")
            for path in (notice, staged / "tools/reef_desktop_bridge.py", staged / "tools/reef_local_setup.py",
                         staged / "reef/__init__.py", staged / "guest/manifest.json"):
                data = path.read_bytes()
                with self.subTest(name=path.name), self.assertRaises(ValueError):
                    path.write_bytes(b"Host\n")
                    check.check_combined(staged, source)
                path.write_bytes(data)
