"""One durable disk snapshot per habitat. No native VM is launched."""

import errno
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

from reef.capabilities import Context
from reef.habitats import QemuManager
from reef.habitats._impl.snapshots import copy_disk, pin_content
from tests.habitats.test_manager import HabitatFixture


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux habitat disk operations")
class DiskCopyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-disks-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.template = self.root / "debian.raw"
        self.target = self.root / "state.raw"
        self.size = 32 * 1048576
        with self.template.open("xb") as stream:
            stream.write(b"boot")
            stream.seek(self.size - 4)
            stream.write(b"tail")

    def test_image_pin_hashes_the_complete_logical_disk_without_reading_holes(self):
        with self.template.open("r+b") as disk:
            disk.seek(510)
            disk.write(b"\x55\xaa")
            disk.seek(7 * 1048576 + 77)
            disk.write(b"inside")
            disk.truncate(self.size + 173)
        with self.template.open("rb") as disk:
            expected = hashlib.file_digest(disk, "sha256").hexdigest()

        for sparse in (True, False):
            with self.subTest(sparse=sparse), self.template.open("rb", buffering=0) as disk:
                wrapped = MagicMock(wraps=disk)
                wrapped.__enter__.return_value = wrapped
                positions = []

                def seek(offset, origin=os.SEEK_SET):
                    if origin in (os.SEEK_DATA, os.SEEK_HOLE):
                        positions.append(offset)
                        if not sparse:
                            raise OSError(errno.EINVAL, "Filesystem has no extent support")
                    return disk.seek(offset, origin)

                wrapped.seek.side_effect = seek
                with patch.object(Path, "open", return_value=wrapped):
                    observed, _ = pin_content(self.template, self.size + 173, template=True)
                self.assertEqual(observed, expected)
                self.assertTrue(positions)

    def test_without_reflink_a_sparse_template_makes_an_independent_private_disk(self):
        with patch("fcntl.ioctl", side_effect=OSError(errno.EOPNOTSUPP, "No reflink")):
            copy_disk(self.template, self.target, self.size)
        info = self.target.stat()
        self.assertEqual(info.st_size, self.size)
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        if self.template.stat().st_blocks * 512 < self.size:
            self.assertLess(info.st_blocks * 512, self.size)
        with self.target.open("r+b") as disk:
            self.assertEqual(disk.read(4), b"boot")
            disk.seek(self.size - 4)
            self.assertEqual(disk.read(), b"tail")
            disk.seek(0)
            disk.write(b"mine")
        with self.template.open("rb") as stream:
            self.assertEqual(stream.read(4), b"boot")
        with self.assertRaises(FileExistsError):
            copy_disk(self.template, self.target, self.size)

    @unittest.skipUnless(hasattr(os, "posix_fadvise"), "Linux page cache hints")
    def test_offline_disk_work_releases_clean_pages_before_authorization(self):
        # The offline pin checks private permissions regardless of the runner's umask.
        self.template.chmod(0o600)
        released = set()
        synced = set()
        sync = os.fsync

        def flush(fd):
            sync(fd)
            synced.add(os.fstat(fd).st_ino)

        def release(fd, offset, length, advice):
            self.assertEqual((offset, length, advice), (0, 0, os.POSIX_FADV_DONTNEED))
            released.add(os.fstat(fd).st_ino)

        source = self.template.stat().st_ino
        with patch("os.posix_fadvise", side_effect=release), patch("os.fsync", side_effect=flush):
            _, pin = pin_content(self.template, self.size)
            self.assertIn(source, released)
            released.clear()

            def authorize():
                # Both the source and the synchronized private copy can be reclaimed.
                return source in released and bool((released - {source}) & synced)

            copy_disk(self.template, self.target, self.size, authorize=authorize, source_pin=pin)
        self.assertIn(self.target.stat().st_ino, released)
        with patch("os.posix_fadvise", side_effect=OSError(errno.EOPNOTSUPP, "No cache hints")):
            copy_disk(self.target, self.root / "snapshot.raw", self.size)

    def test_late_revocation_cannot_replace_an_existing_slot(self):
        copy_disk(self.template, self.target, self.size)
        saved = self.root / "snapshot.raw"
        copy_disk(self.target, saved, self.size)
        with self.target.open("r+b") as disk:
            disk.write(b"mine")
        with self.assertRaises(PermissionError):
            copy_disk(self.target, saved, self.size, replace=True, authorize=lambda: False)
        with saved.open("rb") as stream:
            self.assertEqual(stream.read(4), b"boot")


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux QEMU habitat")
class SnapshotTests(HabitatFixture):
    def setUp(self):
        super().setUp()
        self.allocate()
        self.disk = self.manager.allocation(self.context, self.member).disk_path
        self.birth = self.contents()

    def connect(self, checkpoint=None, context=None):
        return self.make_session(self.make_manager(checkpoint=checkpoint), context)

    def issue(self, action, *, session=None, operation=None):
        return (session or self.session).execute("habitats", self.command(action, operation=operation))

    def complete(self, action, **options):
        result = self.issue(action, **options)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        return result

    def change(self, text):
        with self.disk.open("r+b") as stream:
            stream.write(text)

    def contents(self):
        with self.disk.open("rb") as stream:
            return stream.read(5)

    def test_birth_restore_and_successive_saves_replace_just_one_slot(self):
        self.change(b"lost!")
        self.complete("restore")
        self.assertEqual(self.contents(), self.birth)
        for version in (b"first", b"final"):
            self.change(version)
            self.complete("snapshot")
            self.change(b"mine!")
            self.complete("restore", session=self.connect())
            self.assertEqual(self.contents(), version)
        self.assertEqual(sorted(p.name for p in self.disk.parent.glob("*.raw")), ["snapshot.raw", "state.raw"])
        self.assertEqual(self.driver.launches, [])

    def test_lookup_verifies_original_disk_loss_decision_and_runtime_after_restart(self):
        review = self.command("read")
        review["arguments"]["review"] = "restore"
        token = self.session.execute("habitats", review)["result"]["disk_review"]["confirmation"]
        request = self.command("restore")
        request["arguments"].update(confirmation=token, accept_disk_loss=True)
        done = self.session.execute("habitats", request)
        self.assertEqual(done["status"], "known", done)
        session = self.connect()
        self.assertEqual(session.lookup(done["operation"])["result"], done["result"])
        for updates in ({"confirmation": "f" * 64}, {"accept_disk_loss": False},
                        {"habitat": {**done["result"]["habitat"], "start_id": uuid4().hex}}):
            with self.subTest(fields=list(updates)):
                with self.manager._db(write=True) as db:
                    db.execute("UPDATE operations SET result=? WHERE operation_id=?",
                               (json.dumps({**done["result"], **updates}), request["operation_id"]))
                outcome = session.lookup(done["operation"])
                self.assertEqual(outcome["status"], "unknown")
                self.assertEqual(outcome["reason"], "habitat_receipt_unconfirmed")
                self.assertEqual(session.execute("habitats", request)["status"], "unknown")

    def test_conflicting_id_claimed_during_disk_review_cannot_be_reported_as_this_habitat(self):
        other = self.create_member()
        self.allocate(other)
        request = self.command("restore")
        operation = request["operation_id"]
        self.change(b"first")

        def interleave(*args, **kwargs):
            if args[0].parent != self.disk.parent:
                self.complete("snapshot", operation=operation, session=second)
            return pin_content(*args, **kwargs)

        # The two allocations have independent disk locks. Let the first win
        # the shared journal ID after the second has read its original state.
        second = self.connect()
        request["arguments"]["member_id"] = other
        with patch("reef.habitats._impl.snapshots.pin_content", side_effect=interleave):
            reply = self.session.execute("habitats", request)
        self.assertEqual(reply["reason"], "operation_conflict", reply)
        original = second.lookup(reply["operation"])
        self.assertEqual(original["result"]["habitat"]["member_id"], self.member)
        self.assertEqual(original["result"]["action"], "snapshot")

    def test_review_fences_racing_replacement_of_the_only_saved_copy(self):
        review = self.command("read")
        review["arguments"]["review"] = "snapshot"
        self.change(b"first")
        value = self.session.execute("habitats", review)["result"]["disk_review"]
        self.assertEqual(value["replace"], "only_saved_snapshot")
        request = self.command("snapshot")
        request["arguments"].update(confirmation=value["confirmation"], accept_disk_loss=True)
        slot = self.disk.parent / "snapshot.raw"

        def race(phase):
            if phase == "snapshot_intent":
                with slot.open("r+b") as stream:
                    stream.write(b"third")

        result = self.connect(checkpoint=race).execute("habitats", request)
        self.assertNotEqual((result.get("result") or {}).get("operation_state"), "completed")
        with slot.open("rb") as stream:
            self.assertEqual(stream.read(5), b"third")
        self.assertEqual(self.contents(), b"first")
        self.assertEqual(self.session.execute("habitats", review)["reason"], "snapshot_content_unconfirmed")

    def test_running_guest_is_stopped_once_and_replay_does_not_roll_back_later_work(self):
        self.start()
        self.change(b"saved")
        self.complete("snapshot")
        self.start()
        self.change(b"lost!")
        operation = uuid4().hex
        restore = self.complete("restore", operation=operation)
        self.assertEqual(restore["result"]["habitat"]["state"], "stopped")
        self.assertEqual(self.contents(), b"saved")
        self.start()
        self.change(b"later")
        again = self.complete("restore", operation=operation, session=self.connect())
        self.assertEqual(again, restore)
        self.assertEqual(self.contents(), b"later")
        self.assertEqual(len(self.driver.stops), 2)
        self.assertEqual(len(self.driver.launches), 3)
        self.assertEqual(self.issue("snapshot", operation=operation)["reason"], "operation_conflict")

    def test_uncertain_guest_cannot_be_stopped_or_have_either_disk_replaced(self):
        self.start()
        self.change(b"later")
        self.driver.processes.clear()
        for action in ("snapshot", "restore"):
            self.assertEqual(self.issue(action)["reason"], "original_habitat_unresolved")
        self.assertEqual(self.contents(), b"later")
        self.assertEqual(self.driver.stops, [])

    def test_member_cannot_bypass_core_and_a_foreign_scope_cannot_restore(self):
        self.change(b"later")
        for context in (Context(self.member, self.context.scope, self.context.guest_boot),
                        Context("core", "other-scope", self.context.guest_boot)):
            session = self.connect(context=context)
            for action in ("snapshot", "restore"):
                self.assertEqual(self.issue(action, session=session)["status"], "rejected")
        self.assertEqual(self.contents(), b"later")

    def test_space_is_checked_for_both_actions_before_stopping_a_running_guest(self):
        self.start()
        self.change(b"later")
        with patch("shutil.disk_usage") as space:
            space.return_value.free = self.disk.stat().st_size - 1
            for action in ("snapshot", "restore"):
                refusal = self.issue(action)
                self.assertEqual(refusal["status"], "rejected", refusal)
                self.assertEqual(refusal["reason"], "habitat_disk_space_insufficient")
                self.assertGreater(refusal["result"]["shortfall_bytes"], 0)
            space.side_effect = OSError("No space observation")
            self.assertEqual(self.issue("snapshot")["reason"], "habitat_disk_space_unavailable")
        self.assertEqual(self.driver.stops, [])
        self.assertEqual(self.contents(), b"later")
        self.complete("restore")
        self.assertEqual(self.contents(), self.birth)

    def test_other_guest_cannot_spend_the_same_free_space_while_copy_is_outstanding(self):
        other = self.create_member()
        second_root = self.root / "second-profile"
        QemuManager.provision(second_root)
        second_host = self.make_session(QemuManager(second_root, members=self.members, authorize=self.authorize,
            image=self.image, disk_mb=32, driver=self.driver, disk_floor=lambda directory: (256 * 1024**2, 8192)))
        for action in ("allocate", "start"):
            value = second_host.execute("habitats", self.command(action, other))
            self.assertEqual(value["result"]["operation_state"], "completed", value)
        answers = []

        def save_before_first_copy(event):
            if event == "snapshot_intent":
                answers.append(second_host.execute("habitats", self.command("snapshot", other)))

        first = self.make_session(self.make_manager(checkpoint=save_before_first_copy,
                                                    disk_floor=lambda directory: (300 * 1024**2, 16384)))
        with patch("shutil.disk_usage") as space:
            space.return_value.free = 300 * 1024**2 + 2 * self.disk.stat().st_size + 8192 + 16384 - 1
            self.complete("snapshot", session=first)
            self.assertEqual(len(answers), 1)
            self.assertEqual(answers[0]["reason"], "habitat_disk_space_insufficient", answers)
            self.assertEqual(answers[0]["result"]["shortfall_bytes"], 1)
            self.assertEqual(self.driver.stops, [])
            second = second_host.execute("habitats", self.command("snapshot", other))
            self.assertEqual(second["result"]["operation_state"], "completed", second)
            self.assertEqual(len(self.driver.stops), 1)

    def test_recheck_publishes_increased_commitments_and_counts_a_profile_once(self):
        from reef.habitats._impl import copy_space

        margin, pending = 256 * 1024**2, 4096
        size, directory = self.disk.stat().st_size, self.disk.parent
        with patch("shutil.disk_usage") as space:
            space.return_value.free = margin + 2 * size + 8192
            with copy_space.reserve(directory, size, self.root, lambda path: (margin, pending)) as recheck:
                pending = 8192
                recheck()
                with copy_space.reserve(directory, size, self.root, lambda path: (margin, pending)):
                    pass
                with self.assertRaises(copy_space.SpaceUnavailable) as refused:
                    with copy_space.reserve(directory, size, directory, lambda path: (margin, 1)):
                        self.fail("Independent commitments must add up")
                self.assertEqual(refused.exception.details["shortfall_bytes"], 1)

    def test_late_space_loss_does_not_publish_or_repeat_a_failed_restore(self):
        self.change(b"later")
        self.start()
        for while_running in (True, False):
            with self.subTest(while_running=while_running), patch("shutil.disk_usage") as space:
                enough = SimpleNamespace(free=1024**3)
                space.side_effect = [enough] * (1 if while_running else 2) + [SimpleNamespace(free=0)]
                operation = uuid4().hex
                refusal = self.issue("restore", operation=operation)
                self.assertEqual(refusal["status"], "known", refusal)
                self.assertEqual(refusal["result"]["operation_state"], "failed", refusal)
                self.assertEqual(refusal["result"]["reason"], "habitat_disk_space_insufficient")
                self.assertEqual(len(self.driver.stops), 0 if while_running else 1)
            self.assertEqual(self.issue("restore", operation=operation, session=self.connect()), refusal)
            self.assertEqual(self.contents(), b"later")
        self.complete("restore")
        self.assertEqual(self.contents(), self.birth)

    def test_authority_loss_after_intent_preserves_both_disks_and_running_guest(self):
        self.start()
        self.change(b"later")

        def revoke(event):
            if event == "restore_intent":
                self.allowed = False

        outcome = self.issue("restore", session=self.connect(revoke))
        self.assertEqual(outcome["status"], "unknown")
        self.assertEqual(self.driver.stops, [])
        self.assertEqual(self.contents(), b"later")

    def test_in_progress_save_excludes_a_start_and_a_restore_in_another_session(self):
        responses = []

        def attempt(event):
            if event == "snapshot_intent":
                responses.extend(self.issue(action) for action in ("start", "restore"))

        self.complete("snapshot", session=self.connect(attempt))
        self.assertEqual([result["reason"] for result in responses], ["concurrent_habitat_operation"] * 2)
        self.assertEqual(self.driver.launches, [])
        self.start()

    def test_lost_publication_receipt_never_reapplies_a_restore(self):
        self.change(b"later")

        def crash(event):
            if event == "restore_published":
                raise RuntimeError("lost receipt")

        operation = uuid4().hex
        outcome = self.issue("restore", session=self.connect(crash), operation=operation)
        self.assertEqual(outcome["status"], "unknown")
        self.assertEqual(self.contents(), self.birth)
        self.change(b"after")
        fresh = self.connect()
        self.assertEqual(fresh.lookup(outcome["operation"])["status"], "unknown")
        self.assertEqual(self.issue("restore", session=fresh, operation=operation)["status"], "unknown")
        self.assertEqual(self.contents(), b"after")

    def test_unavailable_staging_space_is_a_known_failure_before_any_publication(self):
        self.change(b"later")
        self.start()
        for action in ("restore", "snapshot"):
            operation = uuid4().hex
            with patch("tempfile.mkstemp", side_effect=OSError(errno.ENOSPC, "No space")):
                result = self.issue(action, operation=operation)
            self.assertEqual(result["status"], "known", result)
            self.assertEqual(result["result"]["operation_state"], "failed")
            self.assertEqual(result["result"]["reason"], "habitat_disk_space_insufficient")
            self.assertEqual(self.issue(action, session=self.connect(), operation=operation), result)
            self.assertEqual(self.contents(), b"later")
        self.complete("restore")
        self.assertEqual(self.contents(), self.birth)

    def test_failed_atomic_publish_preserves_slot_and_removes_temporary_copy(self):
        self.change(b"later")
        existing = set(self.disk.parent.iterdir())
        with patch("os.replace", side_effect=OSError(errno.ENOSPC, "No space")):
            self.assertEqual(self.issue("snapshot")["status"], "unknown")
        self.assertEqual(set(self.disk.parent.iterdir()), existing)
        self.assertEqual(self.contents(), b"later")
        self.complete("restore")
        self.assertEqual(self.contents(), self.birth)

    def test_linked_slot_rejected_before_stopping_guest_or_overwriting_disk(self):
        self.start()
        self.change(b"later")
        slot = self.disk.with_name("snapshot.raw")
        for link in (os.link, os.symlink):
            with self.subTest(link=link.__name__):
                slot.unlink()
                link(self.image, slot)
                for action in ("restore", "snapshot"):
                    self.assertEqual(self.issue(action)["reason"], "habitat_disk_unavailable")
                self.assertEqual(self.contents(), b"later")
                self.assertEqual(self.driver.stops, [])

    def test_stop_without_confirmation_does_not_publish_a_snapshot(self):
        self.start()
        self.change(b"later")

        def lose_stop(event):
            if event == "stop_intent":
                raise RuntimeError("stopped coordinator")

        result = self.issue("snapshot", session=self.connect(lose_stop))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(self.driver.stops, [])
        self.assertEqual(self.contents(), b"later")
        self.driver.processes[self.driver.launches[0].start_id] = {"state": "stopped"}
        self.complete("restore")
        self.assertEqual(self.contents(), self.birth)

    def test_changed_slot_of_the_same_size_is_rejected_before_stop_and_can_be_replaced(self):
        self.start()
        self.change(b"mine!")
        slot = self.disk.with_name("snapshot.raw")
        with slot.open("r+b") as damaged:
            damaged.write(b"other")
        result = self.issue("restore", session=self.connect())
        self.assertEqual(result["status"], "rejected", result)
        self.assertEqual(result["reason"], "snapshot_content_unconfirmed")
        self.assertEqual(self.driver.stops, [])
        self.assertEqual(self.contents(), b"mine!")
        self.complete("snapshot")
        self.change(b"later")
        self.complete("restore", session=self.connect())
        self.assertEqual(self.contents(), b"mine!")

    def test_slot_swapped_after_validation_cannot_become_the_working_disk(self):
        self.change(b"later")

        def swap(event):
            if event == "restore_intent":
                slot = self.disk.with_name("snapshot.raw")
                copy_disk(self.disk, slot, self.disk.stat().st_size, replace=True)

        outcome = self.issue("restore", session=self.connect(swap))
        self.assertEqual(outcome["status"], "unknown")
        self.assertEqual(self.contents(), b"later")

    def test_save_interrupted_between_disk_and_digest_publication_cannot_be_restored(self):
        self.change(b"first")
        replace = os.replace

        def publish_then_crash(*args):
            replace(*args)
            raise OSError("lost coordinator after atomic rename")

        with patch("os.replace", side_effect=publish_then_crash):
            self.assertEqual(self.issue("snapshot")["status"], "unknown")
        self.change(b"later")
        self.assertEqual(self.issue("restore", session=self.connect())["reason"], "snapshot_content_unconfirmed")
        self.assertEqual(self.contents(), b"later")
        self.complete("snapshot")
        self.change(b"lost!")
        self.complete("restore")
        self.assertEqual(self.contents(), b"later")

    def test_save_with_lost_receipt_retains_verified_slot_and_cannot_run_twice(self):
        def crash(event):
            if event == "snapshot_published":
                raise RuntimeError("lost receipt")

        self.change(b"saved")
        operation = uuid4().hex
        first = self.issue("snapshot", operation=operation, session=self.connect(crash))
        self.assertEqual(first["status"], "unknown")
        self.change(b"later")
        retry = self.issue("snapshot", operation=operation, session=self.connect())
        self.assertEqual(retry["status"], "unknown")
        self.complete("restore")
        self.assertEqual(self.contents(), b"saved")

    def test_member_may_replace_a_truncated_or_missing_slot(self):
        slot = self.disk.with_name("snapshot.raw")
        self.change(b"first")
        slot.write_bytes(b"short")
        self.assertEqual(self.issue("restore")["status"], "rejected")
        self.complete("snapshot")
        slot.unlink()
        self.assertEqual(self.issue("restore")["status"], "rejected")
        self.complete("snapshot")
        self.change(b"later")
        self.complete("restore")
        self.assertEqual(self.contents(), b"first")
