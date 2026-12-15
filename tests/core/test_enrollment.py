"""Managed enrollment is independent from historical identities and QEMU inventory."""

from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from reef.core import Core
from tests.core._resource_fixture import offline_host
from tests.habitats._image import raw_image


class EnrollmentTests(TestCase):
    def setUp(self):
        self.enterContext(offline_host())
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = Core.provision(directory / "core", image=raw_image(directory), disk_mb=32, principal="operator")
        self.core = self.reopen()
        self.core.register_local("in-house", model="offline")

    def reopen(self):
        return Core(self.root, principal="operator", host_boot=str(uuid4()))

    def register(self, operation=None):
        return self.core.create_member("Independent", "Initial", operation or uuid4().hex, connection_id="in-house")

    def test_nonrunning_removal_does_not_require_launch_or_discard_the_original_disk(self):
        self.assertEqual(self.core.set_enrollment_limit(1, uuid4().hex)["status"], "known")
        for ready in (False, True):
            op = uuid4().hex
            member = self.register(op)["result"]["member"]["member_id"]
            if ready:
                result = self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
                self.assertEqual(result["status"], "known", result)
                disk = self.core.habitats.allocation(self.core.context, member).disk_path
            removal = uuid4().hex
            original = self.core.remove_member(member, removal)
            self.assertEqual(original["status"], "known", original)
            self.core = self.reopen()
            self.assertEqual(self.core.remove_member(member, removal), original)
            self.assertEqual(self.register(op)["result"]["member"]["identity_state"], "removed")
            if ready:
                self.assertTrue(disk.is_file())
        observation = self.core.members.inspect_admission(self.core.context).result
        self.assertEqual((observation["occupied_members"], observation["historical_members"]), (0, 2))
        self.assertGreater(observation["occupied_bytes"], 0)
        self.assertEqual(observation["occupied_bytes"], self.core.habitat_capacity()["storage"]["registry_allocated_bytes"])
        self.assertEqual(self.register()["status"], "known")

    def test_default_registration_and_a_later_operator_ceiling_are_distinct(self):
        for _ in range(9):
            self.assertEqual(self.register()["status"], "known")
        status = self.core.members.inspect_admission(self.core.context).result
        self.assertIsNone(status["max_members"])
        self.assertEqual(status["occupied_members"], 9)
        self.assertIsNone(status["capacity_bytes"])
        self.assertEqual(self.core.set_enrollment_limit(8, uuid4().hex)["reason"], "enrollment_in_use")
        previous = uuid4().hex
        self.assertEqual(self.core.set_enrollment_limit(9, previous)["status"], "known")
        self.core = self.reopen()
        self.assertEqual(self.register()["reason"], "capacity_unavailable")
        self.assertEqual(self.core.expand_capacity(150, uuid4().hex)["status"], "known")
        self.assertEqual(self.core.set_enrollment_limit(9, previous)["result"]["capacity"]["max_members"], 150)
        self.assertEqual(self.register()["status"], "known")
        self.assertEqual(self.core.set_enrollment_limit(None, uuid4().hex)["status"], "known")
        self.assertIsNone(self.reopen().profile["max_members"])
        self.assertTrue(self.core.check_resources()["result"]["available_slots"])

    def test_exhausting_registered_blocks_admits_another_identity_and_reuses_only_a_released_block(self):
        with patch("reef.habitats._impl.network._ephemeral_range", return_value=(2048, 60999)):
            members = [self.register()["result"]["member"]["member_id"] for _ in range(9)]
            starts = []
            for member in members[:8]:
                installed = self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
                self.assertEqual(installed["status"], "known", installed)
                habitat = installed["result"]["habitat"]
                starts.append(habitat["host_port_start"])
                self.assertEqual(habitat["host_port_end"] - habitat["host_port_start"] + 1, 128)
            self.assertEqual(starts, list(range(1920, 1023, -128)))
            self.core = self.reopen()
            last, operation = {"member_id": members[-1]}, uuid4().hex
            self.assertEqual(self.core.execute("habitats", "allocate", last, operation)["reason"],
                             "habitat_ports_exhausted")
            self.assertEqual(self.core.remove_member(members[0], uuid4().hex)["status"], "known")
            self.assertEqual(self.core.execute("habitats", "allocate", last, operation)["reason"],
                             "habitat_ports_exhausted")
            summary = self.core.habitat_capacity()
            self.assertEqual((summary["enrollment"]["occupied_members"], summary["ports"]["available_blocks"]), (8, 0))
            self.assertEqual(summary["habitats"]["preparing"], 0)
            self.assertNotIn("assignment", summary["ports"])
            previous = self.core.habitat_capacity(members[0])["ports"]["assignment"]
            self.assertEqual(previous, {"state": "held", "host_port_start": 1920, "host_port_end": 2047})
            release = {"member_id": members[0], "expected_first": previous["host_port_start"]}
            self.assertEqual(self.core.execute("habitats", "release_ports", release, uuid4().hex)["status"], "known")
            final = self.core.execute("habitats", "allocate", last, operation)
            self.assertEqual(final["result"]["habitat"]["host_port_start"], 1920)
            self.assertEqual(self.core.habitat_capacity()["ports"]["assigned_blocks"], 8)
            self.assertEqual(self.reopen().habitat_capacity(members[0])["ports"]["assignment"], {"state": "released"})

    def test_only_final_exit_releases_an_enrollment_and_never_authorizes_a_restart(self):
        self.core.set_enrollment_limit(1, uuid4().hex)
        member = self.register()["result"]["member"]["member_id"]
        self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
        args = {"actor": {"kind": "human"}, "member_id": member, "intent": "terminate"}
        first = uuid4().hex
        self.core.execute_decision("termination_stage_a", first, **args)
        self.assertEqual(self.register()["reason"], "capacity_unavailable")
        action = self.core.execute_decision("termination_stage_b", uuid4().hex, **args, stage_a_id=first)
        self.assertEqual(action["status"], "known", action)
        self.core = self.reopen()
        self.assertEqual(self.core.habitat_capacity()["ports"]["assigned_blocks"], 1)
        self.assertEqual(self.register()["status"], "known")
        self.assertEqual(self.core.execute("habitats", "start", {"member_id": member}, uuid4().hex)["reason"],
                         "member_execution_held")
        result = self.core.execute("habitats", "release_ports",
                                   {"member_id": member, "expected_first": 32640}, uuid4().hex)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(self.core.habitat_capacity()["ports"]["available_blocks"], 248)

    def test_retained_guest_storage_still_counts_after_exit_and_release_of_its_ports(self):
        for formal in (False, True):
            with self.subTest(formal=formal):
                member = self.register()["result"]["member"]["member_id"]
                args = {"member_id": member}
                self.core.execute("habitats", "allocate", args, uuid4().hex)
                self.core.execute("habitats", "configure", {**args, "append_disk_mb": 32}, uuid4().hex)
                guest = self.core.habitats.allocation(self.core.context, member)
                with guest.data_disks[0][0].open("r+b") as stream:
                    stream.write(b"x" * 2097152)
                allocated = sum(f.stat().st_blocks * 512 for f in guest.runtime_dir.iterdir() if f.is_file())
                if formal:
                    request = {"actor": {"kind": "human"}, "member_id": member, "intent": "terminate"}
                    first = uuid4().hex
                    self.core.execute_decision("termination_stage_a", first, **request)
                    result = self.core.execute_decision("termination_stage_b", uuid4().hex, **request,
                                                        stage_a_id=first)
                else:
                    result = self.core.remove_member(member, uuid4().hex)
                self.assertEqual(result["status"], "known", result)
                retained = self.core.resource_snapshot()["retained_storage"]
                charges = [row["occupied_bytes"] for row in retained["obligations"] if row["reference"] == member]
                self.assertGreaterEqual(sum(charges), allocated)
                self.assertLess(sum(charges), 96 * 1048576)
                self.core.configure_retained_storage(retained["occupied_bytes"] + 128, 0, uuid4().hex)
                release = self.core.execute("habitats", "release_ports",
                                            {**args, "expected_first": guest.host_port_start}, uuid4().hex)
                self.assertEqual(release["status"], "known", release)
                self.core = self.reopen()
                self.assertEqual(self.core.habitat_capacity()["enrollment"]["occupied_members"], 0)
                self.assertEqual(self.core.resource_snapshot()["retained_storage"]["occupied_bytes"],
                                 retained["occupied_bytes"])
                self.assertEqual(self.register()["reason"], "retained_storage_pressure")
                self.core.configure_retained_storage(retained["occupied_bytes"] + 32 * 1048576, 0, uuid4().hex)

    def test_orphan_directory_is_not_proof_of_no_previous_guest(self):
        member = self.register()["result"]["member"]["member_id"]
        directory = self.core.habitats.root / member
        directory.mkdir(mode=0o700)
        self.assertEqual(self.core.remove_member(member, uuid4().hex)["reason"], "member_habitat_not_stopped")

    def test_a_large_enrollment_policy_does_not_require_a_billion_reserved_memory_shares(self):
        another = self.root.with_name("population")
        Core.provision(another, principal="operator", disk_mb=32, image=self.core.profile["image"],
                       max_members=10**9)
        profile = Core(another, principal="operator", host_boot=str(uuid4()))
        self.assertEqual(profile.habitat_capacity()["enrollment"]["max_members"], 10**9)
        self.assertGreaterEqual(profile.memories.profile.max_member_bytes, 1024)
        self.assertEqual(profile.habitat_capacity()["ports"]["assigned_blocks"], 0)

    def test_exit_reports_crossing_the_retained_storage_threshold_once(self):
        member = self.register()["result"]["member"]["member_id"]
        self.core.configure_retained_storage(1, 0, uuid4().hex)
        removal = uuid4().hex
        for _ in range(2):
            self.assertEqual(self.core.remove_member(member, removal)["status"], "known")
        self.assertTrue(self.core.resource_snapshot()["retained_storage"]["pressure"])
        events = self.core.resource_events(0)["result"]["events"]
        self.assertEqual(sum(entry["kind"] == "retained_storage_pressure" for entry in events), 1)

    def test_authorizing_deletion_preserves_guest_growth_since_sealing(self):
        member = self.register()["result"]["member"]["member_id"]
        self.core.execute("habitats", "allocate", {"member_id": member}, uuid4().hex)
        disk = self.core.habitats.allocation(self.core.context, member).disk_path
        actor = {"kind": "human"}
        request = {"actor": actor, "member_id": member, "intent": "terminate"}
        first = uuid4().hex
        self.core.execute_decision("termination_stage_a", first, **request)
        sealed = self.core.execute_decision("termination_stage_b", uuid4().hex, **request, stage_a_id=first)
        self.assertEqual(sealed["status"], "known", sealed)

        def occupied():
            return self.core.resource_snapshot()["retained_storage"]["occupied_bytes"]

        initial = occupied()
        with disk.open("r+b") as stream:
            stream.seek(16 * 1048576)
            stream.write(b"x" * 1048576)
        before = occupied()
        self.assertGreater(before, initial)
        for expected in (before, before - 512):
            authorized = self.core.execute_decision("authorize_deletion", uuid4().hex,
                actor=actor, member_id=member, scope="sealed_member")
            self.assertEqual(authorized["status"], "known", authorized)
            self.assertEqual(occupied(), expected)
            self.core.observe_retained_release("sealed_member", member, 512, uuid4().hex)
