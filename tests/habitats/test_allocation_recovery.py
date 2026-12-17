"""Reconcile only a provable prefix of the original guest installation."""

import os
from unittest.mock import patch
from uuid import uuid4

from tests.habitats.test_manager import HabitatFixture


class AllocationRecoveryTests(HabitatFixture):
    def interrupt(self, point, member, **settings):
        def crash(event):
            if event == point:
                raise RuntimeError("lost reply")

        original = self.command("allocate", member)
        original["arguments"].update(settings)
        session = self.make_session(self.make_manager(checkpoint=crash))
        result = session.execute("habitats", original)
        self.assertEqual(result["status"], "unknown", result)
        return result["operation"]

    def test_first_copy_reserves_both_disks_before_ports_and_tracks_remaining_space(self):
        from reef.habitats._impl import snapshots

        size = 32 * 1048576
        manager = self.make_manager(disk_floor=lambda _: (4096, 1))
        request = self.command("allocate")
        with patch("shutil.disk_usage") as space, patch.object(snapshots, "copy_disk",
                                                               wraps=snapshots.copy_disk) as copy:
            space.return_value.free = size * 2 + 4096
            refused = self.make_session(manager).execute("habitats", request)
            self.assertEqual(refused["reason"], "habitat_disk_space_insufficient", refused)
            self.assertEqual(manager.port_capacity(self.context)["assigned_blocks"], 0)
            self.assertFalse((manager.root / self.member).exists())
            copy.assert_not_called()
            space.return_value.free += 1
            manager.checkpoint = lambda point: setattr(space.return_value, "free", size + 4097) if (
                point == "allocation_disk") else None
            self.assertEqual(self.make_session(manager).execute("habitats", request)["status"], "known")
            self.assertEqual(copy.call_count, 2)

    def test_known_staging_shortfall_preserves_original_for_resume_under_the_same_floor(self):
        import errno
        from reef.habitats._impl import snapshots

        request = self.command("allocate")
        with patch.object(snapshots, "_copy_sparse", side_effect=OSError(errno.ENOSPC, "full")):
            waiting = self.session.execute("habitats", request)
        self.assertEqual(waiting["reason"], "habitat_disk_space_insufficient", waiting)
        self.assertEqual(waiting["result"]["operation_state"], "waiting_for_space")
        op = request["operation_id"]
        with patch("shutil.disk_usage") as space:
            space.return_value.free = 0
            denied = self.manager.resume_allocation(self.context, self.member, op)
        self.assertEqual(denied.reason, "habitat_disk_space_insufficient")
        self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 1)
        self.assertFalse((self.manager.root / self.member / "state.raw").exists())
        self.assertEqual(self.make_manager().resume_allocation(self.context, self.member, op).status, "known")
        self.assertEqual(self.session.lookup(waiting["operation"])["result"]["operation_state"], "completed")

    def test_cancel_interrupted_installation_only_after_confirmed_permanent_exit(self):
        for point in ("allocation_intent", "allocation_binding", "allocation_disk_copied", "allocation_disk",
                      "allocation_snapshot"):
            with self.subTest(point=point):
                member = self.create_member()
                op = self.interrupt(point, member)
                self.assertNotEqual(self.manager.purge_member(self.context, member).status, "known")
                self.member_session.execute("members", self.command("remove", member))
                result = self.manager.purge_member(self.context, member)
                self.assertEqual(result.status, "known", result)
                self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 0)
                self.assertFalse((self.manager.root / member).exists())
                self.assertEqual(self.make_manager().purge_member(self.context, member).status, "known")
                self.assertNotIn((member, op["operation_id"]), self.manager.pending_allocations(self.context))
        self.assertFalse(self.driver.launches)

    def test_cancel_does_not_erase_unbound_files_or_unconfirmed_disks(self):
        for damage in ("extra", "edited", "lost"):
            member = self.create_member()
            self.interrupt("allocation_disk", member)
            folder = self.manager.root / member
            if damage == "extra":
                (folder / "unbound").touch()
            elif damage == "lost":
                (folder / "state.raw").unlink()
            else:
                with (folder / "state.raw").open("r+b") as disk:
                    disk.write(b"different")
            self.member_session.execute("members", self.command("remove", member))
            self.assertEqual(self.manager.purge_member(self.context, member).status, "unknown")
            self.assertTrue(folder.exists())
        self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 3)

    def test_inventory_separates_retirement_from_confirmed_disk_erasure(self):
        self.allocate()
        self.member_session.execute("members", self.command("remove"))
        release = self.command("release_ports")
        release["arguments"]["expected_first"] = 32640
        self.assertEqual(self.session.execute("habitats", release)["status"], "known")
        before = self.manager.capacity(self.context)["habitats"]
        self.assertEqual(before["retained_disk_bytes"], 64 * 1048576)
        self.assertEqual(before["reserved_disk_bytes"], before["retained_disk_bytes"])
        self.assertEqual(self.manager.purge_member(self.context, self.member).status, "known")
        after = self.make_manager().capacity(self.context)["habitats"]
        self.assertEqual(after["reserved_disk_bytes"], 0)
        self.assertEqual(after["retained_disk_bytes"], 0)
        self.assertEqual(after["purged_disk_bytes"], before["retained_disk_bytes"])
        self.assertEqual(after["historical_disk_bytes"], before["retained_disk_bytes"])

    def test_reopen_resumes_only_missing_steps_without_assignment_or_launch_replay(self):
        for index, point in enumerate(("allocation_intent", "allocation_binding", "allocation_disk",
                                       "allocation_snapshot", "allocation_created"), 1):
            with self.subTest(point=point):
                member = self.create_member()
                reference = self.interrupt(point, member, disk_mb=33, memory_mb=768, vcpus=2)
                folder = self.manager.root / member
                before = {p.name: p.stat().st_ino for p in folder.glob("*")}
                fresh = self.make_manager()
                lookup = self.make_session(fresh).lookup(reference)
                self.assertEqual(lookup["status"], "known" if point == "allocation_created" else "unknown")
                self.assertEqual({p.name: p.stat().st_ino for p in folder.glob("*")}, before)
                restored = fresh.resume_allocation(self.context, member, reference["operation_id"])
                self.assertEqual(restored.status, "known", restored)
                self.assertEqual(restored.result, self.session.lookup(reference)["result"])
                self.assertEqual(restored.result["habitat"]["host_port_start"], 32768 - 128 * index)
                self.assertEqual(restored.result["habitat"]["disk_bytes"], 33 * 1048576)
                self.assertEqual(restored.result["habitat"]["memory_mb"], 768)
                for name, inode in before.items():
                    self.assertEqual((folder / name).stat().st_ino, inode)
                self.assertEqual(fresh.resume_allocation(self.context, member, reference["operation_id"]), restored)
        self.assertFalse(self.driver.launches)

    def test_changed_or_missing_evidence_stays_isolated_and_keeps_its_claim(self):
        for defect in ("missing", "partial", "tampered", "wrong_identity", "link", "extended"):
            with self.subTest(defect=defect):
                member = self.create_member()
                original = self.interrupt("allocation_disk", member, disk_mb=33)
                folder = self.manager.root / member
                disk = folder / "state.raw"
                if defect == "missing":
                    disk.unlink()
                elif defect == "partial":
                    (folder / ".disk-pending").touch()
                elif defect == "tampered":
                    with disk.open("r+b") as stream:
                        stream.write(b"changed")
                elif defect == "wrong_identity":
                    (folder / "member.json").write_text("{}", encoding="ascii")
                elif defect == "link":
                    os.link(disk, self.root / "linked")
                else:
                    with disk.open("r+b") as stream:
                        stream.seek(-1, 2)
                        stream.write(b"x")
                before = {p.name: p.stat().st_ctime_ns for p in folder.iterdir()}
                answer = self.make_manager().resume_allocation(self.context, member, original["operation_id"])
                self.assertEqual(answer.status, "unknown", answer)
                self.assertEqual({p.name: p.stat().st_ctime_ns for p in folder.iterdir()}, before)
                self.assertEqual(self.session.lookup(original)["status"], "unknown")
                self.assertEqual(self.session.execute("habitats", self.command("allocate", member))["reason"],
                                 "habitat_already_allocated")
        self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 6)
        self.assertFalse(self.driver.launches)

    def test_lost_copy_reply_rechecks_identity_authority_and_host_before_finishing(self):
        original = self.interrupt("allocation_disk_copied", self.member)

        folder = self.manager.root / self.member
        before = (folder / "state.raw").stat()
        op = original["operation_id"]
        self.assertEqual(self.manager.resume_allocation(self.context, self.create_member(), op).status, "rejected")
        self.assertEqual(self.manager.resume_allocation(self.context, self.member, uuid4().hex).status, "unknown")
        self.allowed = False
        self.assertEqual(self.manager.resume_allocation(self.context, self.member, op).status, "rejected")
        self.allowed = True
        with patch("reef.habitats._impl.network.bound_ports", return_value={32650}):
            self.assertEqual(self.manager.resume_allocation(self.context, self.member, op).status, "unknown")
        self.assertFalse((folder / "snapshot.raw").exists())
        self.assertEqual(self.make_manager().resume_allocation(self.context, self.member, op).status, "known")
        self.assertEqual(before.st_ctime_ns, (folder / "state.raw").stat().st_ctime_ns)
        self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 1)

    def test_unstarted_interrupted_allocation_can_move_only_the_block_then_finish_the_original(self):
        for index, event in enumerate(("allocation_intent", "allocation_disk"), 1):
            with self.subTest(event=event):
                member = self.create_member()
                original = self.interrupt(event, member)
                folder = self.manager.root / member
                before = {p.name: p.stat().st_ino for p in folder.glob("*")}
                request = self.command("migrate_ports", member)
                request["arguments"].update(expected_first=32640, target_first=4096 * index)
                with patch("reef.habitats._impl.network.bound_ports", return_value={32640}):
                    interrupted = self.manager.resume_allocation(self.context, member, original["operation_id"])
                    self.assertEqual(interrupted.status, "unknown")
                    moved = self.session.execute("habitats", request)
                self.assertEqual(moved["status"], "known", moved)
                self.assertEqual(moved["result"]["habitat"]["state"], "preparing")
                self.assertEqual(self.session.lookup(original)["status"], "unknown")
                self.assertEqual(self.session.execute("habitats", request), moved)
                self.assertEqual({p.name: p.stat().st_ino for p in folder.glob("*")}, before)
                restored = self.manager.resume_allocation(self.context, member, original["operation_id"])
                self.assertEqual(restored.status, "known", restored)
                self.assertEqual(restored.result["habitat"]["host_port_start"], 4096 * index)
        self.assertFalse(self.driver.launches)

    def test_unconfirmed_start_evidence_prevents_even_a_pending_offline_move(self):
        self.interrupt("allocation_disk", self.member)
        with self.manager._db(write=True) as db:
            db.execute("INSERT INTO guest_dispatches VALUES (?,?,?)", (self.member, uuid4().hex, "a" * 64))
        request = self.command("migrate_ports")
        request["arguments"].update(expected_first=32640, target_first=2048)
        self.assertEqual(self.session.execute("habitats", request)["status"], "rejected")
        self.assertEqual(self.manager.port_capacity(self.context)["next_block"], 32512)

    def test_a_rewound_step_cannot_hide_a_missing_committed_file(self):
        import json

        operation = self.interrupt("allocation_disk", self.member)
        folder = self.manager.root / self.member
        (folder / "state.raw").unlink()
        with self.manager._db(write=True) as db:
            profile = json.loads(db.execute("SELECT profile FROM allocations").fetchone()[0])
            profile["installation_step"] = "binding"
            db.execute("UPDATE allocations SET profile=?", (json.dumps(profile),))
        answer = self.manager.resume_allocation(self.context, self.member, operation["operation_id"])
        self.assertEqual(answer.status, "unknown", answer)
        self.assertFalse((folder / "state.raw").exists())

    def test_two_original_intents_never_authorize_one_installation(self):
        original = self.interrupt("allocation_intent", self.member)
        with self.manager._db(write=True) as db:
            db.execute("""INSERT INTO operations SELECT ?,caller,scope,?,action,member_id,request_hash,
                       start_id,phase,result FROM operations WHERE member_id=?""",
                       ("b" * 64, uuid4().hex, self.member))
        result = self.manager.resume_allocation(self.context, self.member, original["operation_id"])
        self.assertEqual(result.status, "unknown")
        self.assertFalse((self.manager.root / self.member).exists())
        self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 1)

    def test_lost_allocation_with_surviving_intent_cannot_be_replaced(self):
        self.interrupt("allocation_intent", self.member)
        with self.manager._db(write=True) as db:
            db.execute("DELETE FROM allocations WHERE member_id=?", (self.member,))
        result = self.session.execute("habitats", self.command("allocate"))
        self.assertEqual(result["reason"], "habitat_evidence_unconfirmed", result)
        self.assertFalse((self.manager.root / self.member).exists())
        self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 1)
