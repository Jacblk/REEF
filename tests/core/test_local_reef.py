"""Offline first use of the Linux installer. No VM or provider is started."""

import errno
import hashlib
import io
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import Core, CoreService, CoreServiceClient, LocalReef, LocalReefError
from reef.core._impl import local
from tests.habitats._image import raw_image


@unittest.skipUnless(sys.platform == "linux" and os.geteuid() != 0 and os.uname().machine == "x86_64",
                     "Non-root Linux x64 profile")
class LocalReefTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.parent = Path(folder.name)
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.parent), "XDG_DATA_HOME": ""}))
        self.enterContext(patch.object(local, "_DISK_MB", 32))
        self.enterContext(patch("reef.habitats._impl.network._SYSTEM_PORTS", self.parent / "system-ports"))
        self.ports = self.parent / ".reef-qemu-ports"
        self.enterContext(patch("reef.habitats._impl.network._desktop_directory", return_value=self.ports))
        self.bundle = self.parent / "guest"
        self.bundle.mkdir()
        self.enterContext(patch.object(local, "_BUNDLE", self.bundle))
        self.archive = self.bundle / "trixie-amd64.tar.gz"
        self.image = raw_image(self.parent)
        self.package()
        self.children = []
        self.addCleanup(self.stop_all)

    def package(self, *, name="debian.raw", contents=None, digest=None):
        with tarfile.open(self.archive, "w:gz", compresslevel=1) as tar:
            if contents is None:
                tar.add(self.image, name)
            else:
                info = tarfile.TarInfo(name)
                info.size = len(contents)
                tar.addfile(info, io.BytesIO(contents))
        self.archive.chmod(0o644)
        with self.image.open("rb") as stream:
            self.digest = hashlib.file_digest(stream, "sha256").hexdigest()
        (self.bundle / "manifest.json").write_text(json.dumps({
            "version": 1, "disk_mb": 32, "image_sha256": digest or self.digest,
            "archive_sha256": hashlib.sha256(self.archive.read_bytes()).hexdigest()}))
        (self.bundle / "manifest.json").chmod(0o644)

    def track_children(self):
        popen = subprocess.Popen

        def launch(*args, **options):
            child = popen(*args, **options)
            self.children.append(child)
            return child

        self.enterContext(patch("subprocess.Popen", side_effect=launch))

    def stop_all(self):
        for child in self.children:
            if child.poll() is None:
                child.terminate()
            child.wait(10)

    def test_private_default_waits_for_consent_and_never_adopts_unknown_state(self):
        for value in ("", "relative/path"):
            with self.subTest(path=value), patch.dict(os.environ, {"XDG_DATA_HOME": value}):
                reef = LocalReef()
                self.assertEqual(reef.root, self.parent / ".local/share/reef/local/core")
                with self.assertRaisesRegex(LocalReefError, "missing_profile"):
                    reef.connect()
                self.assertFalse((self.parent / ".local").exists())
        reef.root.parent.mkdir(mode=0o700, parents=True)
        saved = reef.root.parent / "preserve"
        saved.write_text("keep")
        with patch("subprocess.Popen") as launch, self.assertRaisesRegex(LocalReefError, "profile_unavailable"):
            reef.connect(create=True)
        launch.assert_not_called()
        self.assertEqual(saved.read_text(), "keep")
        self.assertFalse(reef.root.exists())

    def test_first_use_with_group_writable_xdg_parents_keeps_private_state_on_reopen(self):
        self.track_children()
        for outer, inner in ((0o755, 0o755), (0o775, 0o755), (0o755, 0o775), (0o775, 0o775)):
            home = self.parent / f"home-{outer:o}-{inner:o}"
            home.mkdir(mode=0o700)
            with self.subTest(home=home.name), patch.dict(os.environ, {"HOME": str(home)}):
                local_dir = home / ".local"
                share = local_dir / "share"
                share.mkdir(parents=True)
                local_dir.chmod(outer)
                share.chmod(inner)
                private = home / ".reef-desktop"
                standard = share / "reef"
                target = standard if outer == inner == 0o755 else private
                previous = os.umask(0o002)
                try:
                    reef = LocalReef()
                    self.assertEqual(reef.root, target / "local/core")
                    self.assertFalse(target.exists())
                    first = reef.connect(create=True)["result"]["service"]
                finally:
                    os.umask(previous)
                self.assertEqual(first["state"], "ready")
                self.assertFalse((standard if target == private else private).exists())
                for directory, expected in ((local_dir, outer), (share, inner)):
                    self.assertEqual(stat.S_IMODE(directory.stat().st_mode), expected)
                    directory.chmod(0o755)
                for directory in (target, target / "local", reef.root):
                    self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
                again = LocalReef().connect()["result"]["service"]
                self.assertEqual(again["instance_id"], first["instance_id"])

    def test_private_home_never_replaces_existing_data_or_bypasses_unsafe_paths(self):
        share = self.parent / ".local/share"
        share.mkdir(parents=True)
        share.chmod(0o775)
        private = self.parent / ".reef-desktop"
        with patch("subprocess.Popen") as launch:
            saved = share / "reef/local"
            saved.mkdir(parents=True)
            (saved / "preserve").write_text("keep")
            with self.assertRaisesRegex(LocalReefError, "unsafe_location"):
                LocalReef().connect(create=True)
            self.assertEqual((saved / "preserve").read_text(), "keep")
            (share / "reef").rename(self.parent / "backup")
            with self.assertRaisesRegex(LocalReefError, "missing_profile"):
                LocalReef(location="default").connect()
            custom = self.parent / "custom"
            custom.mkdir()
            custom.chmod(0o775)
            with patch.dict(os.environ, {"XDG_DATA_HOME": str(custom)}), \
                    self.assertRaisesRegex(LocalReefError, "unsafe_location"):
                LocalReef().connect(create=True)
            self.assertFalse(private.exists())
            private.symlink_to(self.bundle, target_is_directory=True)
            with self.assertRaisesRegex(LocalReefError, "unsafe_location"):
                LocalReef().connect(create=True)
            self.assertFalse((self.bundle / "local").exists())
            private.unlink()
            share.chmod(0o777)
            with self.assertRaisesRegex(LocalReefError, "unsafe_location"):
                LocalReef().connect(create=True)
            share.rmdir()
            share.symlink_to(custom, target_is_directory=True)
            with self.assertRaisesRegex(LocalReefError, "unsafe_location"):
                LocalReef().connect(create=True)
            self.assertFalse(private.exists())
            launch.assert_not_called()

    def test_development_install_reads_the_prepared_bundle_then_reopens_without_it(self):
        self.track_children()
        desktop = self.parent / "desktop"
        (desktop / "build").mkdir(parents=True)
        staged = desktop / "build" / "guest"
        self.bundle.rename(staged)
        reef = LocalReef()
        with self.assertRaises(LocalReefError) as caught:
            reef.connect(create=True)
        self.assertEqual(caught.exception.reason, "image_invalid")
        (desktop / "package.json").write_text("{}")
        first = reef.connect(create=True)["result"]["service"]
        self.assertEqual(first["state"], "ready")
        staged.rename(self.parent / "old")
        self.assertEqual(LocalReef().connect()["result"]["service"]["instance_id"], first["instance_id"])

    def test_damaged_incomplete_or_redirected_bundle_never_becomes_a_profile(self):
        reef = LocalReef()
        with patch("subprocess.Popen") as launch:
            self.archive.write_bytes(b"damaged")
            with self.assertRaisesRegex(LocalReefError, "image_invalid"):
                reef.connect(create=True)
            for changes in ({"contents": b"short"}, {"name": "../../escaped"}, {"digest": "f" * 64}):
                with self.subTest(changes=changes):
                    self.package(**changes)
                    with self.assertRaisesRegex(LocalReefError, "image_invalid"):
                        reef.connect(create=True)
                    self.assertFalse(reef.root.parent.exists())
                    self.assertFalse((reef.root.parent.parent / "escaped").exists())
            self.archive.rename(self.parent / "target")
            self.archive.symlink_to(self.parent / "target")
            with self.assertRaisesRegex(LocalReefError, "image_invalid"):
                reef.connect(create=True)
            launch.assert_not_called()

    def test_manual_core_at_the_desktop_location_is_never_adopted(self):
        reef = LocalReef()
        reef.root.parent.mkdir(parents=True, mode=0o700)
        Core.provision(reef.root, image=self.image, disk_mb=32)
        original = (reef.root / "core.json").read_bytes()
        with patch("subprocess.Popen") as launch, self.assertRaisesRegex(LocalReefError, "profile_unavailable"):
            reef.connect(create=True)
        launch.assert_not_called()
        self.assertEqual((reef.root / "core.json").read_bytes(), original)
        self.assertFalse(self.ports.exists())

    def test_shared_redirected_or_busy_locations_are_refused(self):
        import fcntl
        reef = LocalReef()
        parent = reef.root.parent.parent
        parent.parent.mkdir(parents=True)
        parent.symlink_to(self.bundle, target_is_directory=True)
        with self.assertRaisesRegex(LocalReefError, "unsafe_location"):
            reef.connect(create=True)
        self.assertFalse((self.bundle / "local").exists())
        parent.unlink()
        parent.mkdir(mode=0o700)
        parent.chmod(0o777)
        with self.assertRaisesRegex(LocalReefError, "unsafe_location"):
            reef.connect(create=True)
        parent.chmod(0o700)
        descriptor = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, descriptor)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        with self.assertRaisesRegex(LocalReefError, "setup_busy"):
            reef.connect(create=True)
        self.assertFalse(reef.root.parent.exists())

    def test_out_of_space_or_failed_measurement_rolls_back_every_new_file(self):
        reef = LocalReef()
        with patch.object(Core, "provision", side_effect=OSError(errno.ENOSPC, "private detail")), \
                self.assertRaisesRegex(LocalReefError, "^storage_full$"):
            reef.connect(create=True)
        self.assertEqual(list(reef.root.parent.parent.iterdir()), [])
        with patch.object(Core, "measure_resources", return_value={"status": "rejected"}), \
                self.assertRaisesRegex(LocalReefError, "capacity_unavailable"):
            reef.connect(create=True)
        self.assertEqual(list(reef.root.parent.parent.iterdir()), [])

    def test_older_core_uses_the_remaining_startup_budget_once_for_its_snapshot(self):
        calls = []
        ready = {"status": "known", "result": {"members": [], "service": {
            "state": "ready", "pid": 1, "instance_id": "legacy"}}}

        class OldClient:
            def __init__(self, root, *, timeout_seconds=3):
                self.timeout = timeout_seconds

            def request(self, action, **args):
                calls.append((action, args, self.timeout))
                if args:
                    return {"status": "rejected", "reason": "invalid_service_request"}
                return ready

        with patch.object(local, "CoreServiceClient", OldClient):
            reply = LocalReef().connect(create=True)
        self.assertEqual(reply, ready)
        self.assertGreater(calls[1][2], local._START_SECONDS / 2)
        self.assertLessEqual(calls[1][2], calls[0][2])
        self.assertEqual([(action, args) for action, args, _ in calls],
                         [("snapshot", {"health_only": True}), ("snapshot", {})])

    def test_failed_launch_and_live_execution_owner_cannot_reprovision_or_start_a_second_core(self):
        reef = LocalReef()
        with patch("subprocess.Popen", side_effect=OSError("private detail")), \
                self.assertRaisesRegex(LocalReefError, "^service_start_failed$"):
            reef.connect(create=True)
        saved = (reef.root / "core.json").read_bytes()
        self.archive.unlink()
        with CoreService(Core(reef.root)), patch("subprocess.Popen") as launch, \
                patch.object(local, "_START_SECONDS", .01), \
                self.assertRaisesRegex(LocalReefError, "service_timeout"):
            reef.connect(create=True)
        launch.assert_not_called()
        self.assertEqual((reef.root / "core.json").read_bytes(), saved)
        control = reef.root / "control.sock"
        control.write_text("keep")
        with patch("subprocess.Popen") as launch, self.assertRaises(LocalReefError):
            reef.connect()
        launch.assert_not_called()
        self.assertEqual(control.read_text(), "keep")

    def test_unavailable_system_catalog_blocks_guest_ports_but_not_local_creation(self):
        system = self.parent / "system-ports"
        system.mkdir()
        system.chmod(0o755)
        self.track_children()
        reef = LocalReef()
        first = reef.connect(create=True)["result"]
        self.assertEqual(first["service"]["state"], "ready")
        self.assertFalse(reef.catalog_available)
        self.assertEqual(Core(reef.root).habitat_capacity()["ports"]["reason"], "habitat_port_catalog_unavailable")
        self.assertFalse(self.ports.exists())
        self.assertEqual(list(system.iterdir()), [])
        self.assertEqual(stat.S_IMODE(system.stat().st_mode), 0o755)
        system.chmod(0o700)
        again = reef.connect()["result"]
        self.assertTrue(reef.catalog_available)
        self.assertEqual(first["service"]["pid"], again["service"]["pid"])

    def test_uses_the_existing_system_catalog_and_rejects_a_changed_runtime(self):
        system = self.parent / "system-ports"
        system.mkdir(mode=0o700)
        reef = LocalReef()
        with patch("subprocess.Popen", side_effect=OSError()), self.assertRaisesRegex(LocalReefError, "service_start_failed"):
            reef.connect(create=True)
        self.assertFalse(self.ports.exists())
        cached = next(reef.root.parent.glob("runtime-*/reef/__init__.py"))
        cached.write_text("unexpected code")
        with patch("subprocess.Popen") as launch, self.assertRaisesRegex(LocalReefError, "service_start_failed"):
            reef.connect()
        launch.assert_not_called()

    def test_create_reopen_restart_and_allocate_from_the_original_private_image(self):
        data = self.parent / ("My data, " + "海" * 37)
        self.enterContext(patch.dict(os.environ, {
            "XDG_DATA_HOME": str(data), "REEF_REMINDER_MAILBOX_CONFIG": "/must/not-be-used",
            "REEF_DECISION_ENDPOINT": "invalid"}))
        self.track_children()
        reef = LocalReef()
        progress = []
        first = reef.connect(create=True, progress=progress.append)["result"]
        self.assertIn("preparing", progress)
        self.assertTrue(reef.catalog_available)
        self.assertEqual(first["service"]["state"], "ready")
        self.assertEqual(stat.S_IMODE(self.ports.stat().st_mode), 0o700)
        self.assertEqual(first["service"]["pid"], self.children[0].pid)
        self.assertEqual(os.getsid(self.children[0].pid), self.children[0].pid)
        for key in ("members", "accounts", "connections", "operations"):
            self.assertEqual(first[key], [])
        self.assertEqual(reef.root, data / "reef/local/core")
        raw = reef.root.parent / "debian.raw"
        self.assertEqual(stat.S_IMODE(raw.stat().st_mode), 0o600)
        self.assertLess(raw.stat().st_blocks * 512, raw.stat().st_size)
        for folder in (reef.root, reef.root.parent):
            self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)
        saved = (reef.root / "core.json").read_bytes()
        profile = json.loads(saved)
        self.assertEqual(profile["image_sha256"], self.digest)
        self.assertEqual(profile["image"], str(raw))
        self.assertNotIn("oauth_profile", profile)
        self.assertNotIn(str(self.bundle), repr(profile))
        self.bundle.rename(self.parent / "unmounted")
        again = LocalReef().connect(create=True)["result"]
        self.assertEqual(first["service"]["instance_id"], again["service"]["instance_id"])
        self.assertEqual(len(self.children), 1)
        self.stop_all()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stale:
            fd = os.open(reef.root, os.O_DIRECTORY)
            try:
                stale.bind(f"/proc/self/fd/{fd}/control.sock")
                (reef.root / "control.sock").chmod(0o600)
            finally:
                os.close(fd)
        second = LocalReef().connect()["result"]
        self.assertNotEqual(first["service"]["instance_id"], second["service"]["instance_id"])
        self.assertEqual(len(self.children), 2)
        self.assertEqual((reef.root / "core.json").read_bytes(), saved)
        client = CoreServiceClient(reef.root)
        self.assertEqual(client.request("snapshot")["status"], "known")
        self.stop_all()
        core = Core(reef.root)
        self.assertIsNotNone(core.resource_snapshot()["supply"])
        with CoreService(core) as service:
            birth = uuid4().hex
            submitted = service.request("birth_submit", request_id=birth, intent="create_member",
                                        display_name="Fern", initial_note="private test note")
            if submitted["result"]["birth_state"] == "submitted":
                service.request("birth_precheck", request_id=birth, operation_id=uuid4().hex)
            member = service.request("birth_approve", request_id=birth, operation_id=uuid4().hex)["result"]["member_id"]
        with patch("reef.habitats._impl.network.block_bindable", return_value=True), \
                patch("reef.habitats._impl.network.descriptor_limit", return_value=4096):
            allocated = core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
        self.assertEqual(allocated["status"], "known", allocated)
        self.assertEqual(allocated["result"]["habitat"]["state"], "ready")
        self.assertTrue(any(self.ports.glob("*/ports.sqlite")))
