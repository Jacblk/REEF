"""Release validation uses exact package bytes and never runs installed code."""

import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from desktop.scripts import assemble_guest
from tools.release import check, package_core


class GuestAssembly(TestCase):
    def test_grub_bytes_cannot_leak_into_unused_mbr_partitions(self):
        boot = bytearray(b"\xa5" * 510 + b"\x55\xaa")
        boot[0x5c:0x64] = (1).to_bytes(8, "little")
        core = bytearray(1024)
        core[500:512] = bytes.fromhex("02 00 00 00 00 00 00 00 01 00 20 08")
        images = {"boot.img": boot, "core.img": core}
        with (patch("subprocess.run"), patch.object(Path, "read_bytes", lambda path: images[path.name])):
            disk = assemble_guest.boot_sectors()
        self.assertEqual(disk[:446], boot[:446])
        self.assertEqual(disk[446:462], bytes.fromhex("80 20 21 00 83 fe ff ff 00 08 00 00 00 f8 7f 02"))
        self.assertEqual(disk[462:510], bytes(48))
        self.assertEqual(disk[510:], b"\x55\xaa" + core)


class DistributionChecks(TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.guest = self.root / "guest"
        self.guest.mkdir()
        self.manifest = self.guest / "manifest.json"
        self.archive = self.guest / "trixie-amd64.tar.gz"

    def pack(self, *names, corrupt=None, sparse=False):
        disk = bytearray(2 * 1048576)
        disk[446:462] = bytes.fromhex("80 20 21 00 83 fe ff ff 00 08 00 00 00 08 00 00")
        disk[510:512] = b"\x55\xaa"
        disk[-512:] = b"\x5a" * 512
        if corrupt is not None:
            disk[corrupt] ^= 1
        with tarfile.open(self.archive, "w:gz") as archive:
            for name in names:
                entry = tarfile.TarInfo(name)
                data = disk
                if sparse:
                    # GNU sparse 0.1 puts an extended header before the disk
                    # and stores only the first and last sectors of this fixture.
                    entry.pax_headers = {"GNU.sparse.size": str(len(disk)),
                                         "GNU.sparse.map": f"0,512,{len(disk) - 512},512"}
                    data = disk[:512] + disk[-512:]
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
        self.manifest.write_text(json.dumps({
            "version": 1, "disk_mb": 2, "image_sha256": hashlib.sha256(disk).hexdigest(),
            "archive_sha256": check.sha256(self.archive)}), "ascii")

    def test_reject_invalid_partition_table_even_with_matching_hashes(self):
        for offset in (446, 450, 454, 458, 462, 478, 494, 509, 510):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                self.pack("debian.raw", corrupt=offset)
                check.check_guest(self.guest, disk_mb=2)

    def test_repackage_pinned_guest_preserves_all_but_unused_partitions(self):
        self.pack("debian.raw", sparse=True)
        clean = json.loads(self.manifest.read_bytes())["image_sha256"]
        tar_digest = hashlib.sha256(gzip.decompress(self.archive.read_bytes())).hexdigest()
        self.pack("debian.raw", sparse=True, corrupt=509)
        baseline = {"manifest_sha256": check.sha256(self.manifest),
                    "guest_archive_sha256": check.sha256(self.archive)}
        with (patch.dict(package_core.BASE, baseline), patch.object(package_core, "GUEST_IMAGE_SHA256", clean)):
            target = self.root / "corrected"
            package_core.prepare_guest(self.guest, target)
            self.assertEqual(check.check_guest(target, disk_mb=2, tar_sha256=tar_digest), clean)
            self.assertEqual(check.sha256(self.archive), baseline["guest_archive_sha256"])
            self.assertEqual(check.sha256(self.manifest), baseline["manifest_sha256"])
            self.pack("debian.raw", corrupt=454)
            with self.assertRaises(ValueError):
                package_core.prepare_guest(self.guest, self.root / "unrecognized")
        self.pack("debian.raw")
        self.assertEqual(check.check_guest(self.guest, disk_mb=2), clean)
        with self.assertRaisesRegex(ValueError, "guest tar"):
            check.check_guest(self.guest, disk_mb=2, tar_sha256=tar_digest)

    def test_verify_both_disk_digests_and_the_exact_boot_member_without_extraction(self):
        self.pack("debian.raw")
        check.check_guest(self.guest, disk_mb=2)
        self.assertFalse((self.guest / "debian.raw").exists())
        original = json.loads(self.manifest.read_bytes())
        for key in ("image_sha256", "archive_sha256", "disk_mb", "version"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.manifest.write_text(json.dumps({**original, key: "a" * 64}), "ascii")
                check.check_guest(self.guest, disk_mb=2)
        for names in (("other",), ("debian.raw", "extra")):
            with self.subTest(names=names), self.assertRaises(ValueError):
                self.pack(*names)
                check.check_guest(self.guest, disk_mb=2)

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
