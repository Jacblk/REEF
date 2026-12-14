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
                self.assertEqual(restored.result["habitat"]["host_port_start"], 32768 - 1024 * index)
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
        with patch("reef.habitats._impl.network.bound_ports", return_value={31800}):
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
                request["arguments"].update(expected_first=31744, target_first=4096 * index)
                with patch("reef.habitats._impl.network.bound_ports", return_value={31744}):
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
        request["arguments"].update(expected_first=31744, target_first=2048)
        self.assertEqual(self.session.execute("habitats", request)["status"], "rejected")
        self.assertEqual(self.manager.port_capacity(self.context)["next_block"], 30720)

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
