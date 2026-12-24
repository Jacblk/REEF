"""Persistent block ownership and launch preflight on isolated networks."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from reef.habitats import QemuManager
from tests.habitats.test_manager import HabitatFixture


class PortCapacityTests(HabitatFixture):
    def host(self, name):
        root = self.root / name
        QemuManager.provision(root)
        return QemuManager(root, members=self.members, authorize=self.authorize,
                           image=self.image, disk_mb=32, driver=self.driver)

    def test_shared_allocators_serialize_and_skip_both_busy_and_ephemeral_blocks(self):
        with patch("reef.habitats._impl.network.bound_ports", return_value={1234, 3389}, create=True):
            second = self.host("another")
            newcomer = self.create_member()
            requests = [(self.session, self.member), (self.make_session(second), newcomer)]
            with ThreadPoolExecutor(2) as pool:
                replies = list(pool.map(
                    lambda item: item[0].execute("habitats", self.command("allocate", item[1])), requests))
            self.assertEqual({r["result"]["habitat"]["host_port_start"] for r in replies}, {32640, 32512})
            view = self.make_manager().port_capacity(self.context)
            self.assertEqual((view["eligible_blocks"], view["assigned_blocks"], view["busy_unassigned_blocks"],
                              view["available_blocks"]), (248, 2, 2, 244))
            self.assertEqual((view["ports_per_member"], view["required_descriptors"]), (128, 384))
            self.assertNotIn(self.member, str(view))
            self.assertNotIn(newcomer, str(view))

    def move(self, old, new, operation=None):
        request = self.command("migrate_ports", operation=operation)
        request["arguments"].update(expected_first=old, target_first=new)
        return self.session.execute("habitats", request)

    def legacy_claim(self, width=1024):
        import json
        from reef._foundation import canonical, digest

        self.allocate()
        first = 31744
        with self.manager._db(write=True, ports=True) as db:
            original = db.execute("SELECT * FROM operations WHERE action='allocate'").fetchone()
            profile = json.loads(db.execute("SELECT profile FROM allocations").fetchone()[0])
            profile.pop("host_port_width", None)
            profile["host_port_start"] = first
            result = json.loads(original["result"])
            result["habitat"].update(host_port_start=first, host_port_end=first + width - 1)
            db.execute("UPDATE allocations SET profile=?,configuration=?", (canonical(profile), digest(profile)))
            db.execute("UPDATE operations SET result=?", (canonical(result),))
            identity = db.execute("SELECT owner FROM host.reservations").fetchone()[0]
            db.execute("DROP TABLE host.reservations")
            db.execute("CREATE TABLE host.reservations (first INTEGER NOT NULL, owner TEXT PRIMARY KEY)")
            db.execute("INSERT INTO host.reservations VALUES (?,?)", (first, identity))
            db.execute("UPDATE host.catalog SET checksum=?", (digest([(first, identity)]),))
        return original["operation_id"]

    def test_mixed_width_import_preserves_forwarding_and_rolls_back_failed_moves(self):
        from reef.habitats._impl.qemu import LinuxQemuDriver

        op = self.legacy_claim()
        # Even an unrelated profile opened first must protect all possible
        # legacy ports until the owning journal can supply its receipt.
        other = self.host("other")
        new = self.make_session(other).execute("habitats", self.command("allocate", self.create_member()))
        self.assertEqual(new["result"]["habitat"]["host_port_start"], 31616)
        for _ in range(2):
            reopened = self.make_manager()
            current = reopened.allocation(self.context, self.member)
            self.assertEqual(current.host_port_end, 32767)
            self.assertEqual(reopened.port_capacity(self.context, self.member)["assigned_blocks"], 9)
            self.assertEqual(reopened.lookup(self.context, op).result["habitat"]["host_port_end"], 32767)
        with patch("reef.habitats._impl.network.bound_ports", return_value={32767}):
            start = self.session.execute("habitats", self.command("start"))
            self.assertEqual(start["reason"], "habitat_ports_in_use")
        self.assertEqual(self.move(31744, 3200)["status"], "rejected")
        with patch.object(self.manager, "checkpoint", side_effect=RuntimeError("lost commit")):
            self.assertEqual(self.move(31744, 4096)["status"], "unknown")
        self.assertEqual(self.make_manager().port_capacity(self.context)["assigned_blocks"], 9)
        self.assertEqual(self.move(31744, 4096)["result"]["habitat"]["host_port_end"], 5119)
        with patch("reef.habitats._impl.network.descriptor_limit", return_value=2175):
            self.assertEqual(self.session.execute("habitats", self.command("start"))["reason"], "qemu_file_limit_too_low")
        self.start()
        command = LinuxQemuDriver().command(self.driver.launches[-1])
        rules = command[command.index("-netdev") + 1].split(",")[2:]
        self.assertEqual(len(rules), 2048)
        self.assertIn("hostfwd=udp:0.0.0.0:5119-:5119", rules)
        self.assertEqual(self.manager.port_capacity(self.context)["next_block"], 32640)

    def test_an_aligned_narrow_claim_is_recognized_from_the_original_receipt(self):
        self.legacy_claim(width=128)
        reopened = self.make_manager()
        self.assertEqual(reopened.allocation(self.context, self.member).host_port_end, 31871)
        self.assertEqual(reopened.port_capacity(self.context)["assigned_blocks"], 1)
        self.assertEqual(self.allocate(self.create_member())["result"]["habitat"]["host_port_start"], 32640)

    def test_no_partial_assignment_on_low_descriptors_or_finite_port_exhaustion(self):
        request = self.command("allocate")
        with patch("reef.habitats._impl.network.descriptor_limit", return_value=383):
            self.assertEqual(self.session.execute("habitats", request)["reason"], "qemu_file_limit_too_low")
            self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 0)
        with patch("reef.habitats._impl.network._ephemeral_range", return_value=(1152, 65535)):
            self.assertEqual(self.session.execute("habitats", request)["status"], "known")
            other = self.create_member()
            attempted = self.command("allocate", other)
            self.assertEqual(self.session.execute("habitats", attempted)["reason"], "habitat_ports_exhausted")
            self.assertIsNone(self.manager.allocation(self.context, other, allow_unallocated=True))
            self.assertFalse((self.manager.root / other).exists())
            self.assertEqual(self.manager.port_capacity(self.context)["available_blocks"], 0)
        self.assertEqual(self.session.execute("habitats", attempted)["result"]["habitat"]["host_port_start"], 32640)

    def test_conflict_requires_an_authorized_offline_move_and_failure_keeps_the_old_block(self):
        self.allocate()
        self.allocate(self.create_member())
        with patch("reef.habitats._impl.network.bound_ports", return_value={32641, 4095}):
            self.assertEqual(self.session.execute("habitats", self.command("start"))["reason"], "habitat_ports_in_use")
            for first in (32512, 3968, 32768, 1025):
                self.assertEqual(self.move(32640, first)["status"], "rejected")
            self.assertEqual(self.manager.allocation(self.context, self.member).host_port_start, 32640)
            self.assertFalse(self.driver.launches)
            self.allowed = False
            self.assertEqual(self.move(32640, 4096)["status"], "rejected")
            self.allowed = True
            success = self.move(32640, 4096)
            self.assertEqual(success["status"], "known", success)
            self.assertEqual(self.move(32640, 4096, success["operation"]["operation_id"]), success)
            self.assertEqual(self.move(32640, 4224)["reason"], "habitat_port_binding_changed")
            self.assertEqual(self.make_manager().port_capacity(self.context)["assigned_blocks"], 2)
        self.assertEqual(self.start()["result"]["habitat"]["host_port_start"], 4096)
        for state in ("running", "unknown"):
            self.driver.processes[self.driver.launches[0].start_id]["state"] = state
            self.assertEqual(self.move(4096, 4224)["reason"], "stopped_habitat_required")
        self.assertFalse(self.driver.stops)

    def test_migrate_ports_accepts_highest_aligned_block_and_rejects_above(self):
        self.allocate()
        self.assertEqual(self.move(32640, 65409)["status"], "rejected")
        moved = self.move(32640, 65408)
        self.assertEqual(moved["status"], "known", moved)
        habitat = moved["result"]["habitat"]
        self.assertEqual((habitat["host_port_start"], habitat["host_port_end"]), (65408, 65535))

    def test_durable_exit_and_explicit_release_are_separate_and_preserve_the_disks(self):
        self.allocate()
        vm = self.manager.allocation(self.context, self.member)
        release = self.command("release_ports")
        release["arguments"]["expected_first"] = 32640
        self.assertEqual(self.session.execute("habitats", release)["reason"], "permanent_exit_required")
        self.member_session.execute("members", self.command("remove"))
        self.assertEqual(self.make_manager().port_capacity(self.context)["assigned_blocks"], 1)
        result = self.session.execute("habitats", release)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(self.make_session(self.make_manager()).lookup(result["operation"]), result)
        self.assertEqual(self.session.execute("habitats", release), result)
        self.assertTrue(vm.disk_path.exists())
        self.assertTrue((vm.runtime_dir / "snapshot.raw").exists())
        self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 0)
        self.assertEqual(self.allocate(self.create_member())["result"]["habitat"]["host_port_start"], 32640)

    def test_profile_opened_without_its_original_host_catalog_cannot_make_a_second_claim(self):
        self.allocate()
        other_host = self.root / "separate-host"
        with patch("reef.habitats._impl.network.host_directory", return_value=other_host):
            moved = self.make_manager()
            self.assertFalse(other_host.exists())
            self.assertEqual(moved.port_capacity(self.context)["reason"], "habitat_port_catalog_unavailable")
            attempt = self.make_session(moved).execute("habitats", self.command("start"))
            self.assertEqual(attempt["reason"], "habitat_port_catalog_unavailable")
            self.assertFalse(other_host.exists())
        self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 1)
        self.start()

    def test_missing_host_journal_blocks_fresh_profiles_as_well_as_the_original(self):
        from reef.habitats._impl import network

        self.allocate()
        catalog = network.host_directory() / "ports.sqlite"
        preserved = catalog.with_suffix(".preserved")
        catalog.rename(preserved)
        try:
            second = self.host("fresh")
            for manager in (self.manager, second):
                view = manager.port_capacity(self.context)
                self.assertIsNone(view["available_blocks"])
                self.assertEqual(view["reason"], "habitat_port_catalog_unavailable")
            request = self.command("allocate", self.create_member())
            denied = self.make_session(second).execute("habitats", request)
            self.assertEqual(denied["reason"], "habitat_port_catalog_unavailable")
            self.assertFalse(catalog.exists())
        finally:
            preserved.replace(catalog)
        self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 1)
        self.assertEqual(self.make_session(second).execute("habitats", request)["result"]["habitat"]
                         ["host_port_start"], 32512)

    def test_interrupted_transfer_does_not_make_a_claim_available_to_another_profile(self):
        self.allocate()

        def fail(event):
            if event == "migrate_ports_publishing":
                raise RuntimeError("interrupted")

        with patch.object(self.manager, "checkpoint", side_effect=fail):
            self.assertEqual(self.move(32640, 2048)["status"], "unknown")
        second = self.host("another")
        self.assertEqual(second.port_capacity(self.context)["next_block"], 32512)
        self.assertEqual(second.port_capacity(self.context)["assigned_blocks"], 1)
        self.assertEqual(self.make_manager().allocation(self.context, self.member).host_port_start, 32640)

    def test_current_assignment_of_a_pending_install_is_visible_to_its_operator(self):
        def fail(event):
            if event == "allocation_intent":
                raise RuntimeError("interrupted")

        with patch.object(self.manager, "checkpoint", side_effect=fail):
            self.assertEqual(self.session.execute("habitats", self.command("allocate"))["status"], "unknown")
        view = self.session.execute("habitats", self.command("read"))["result"]["habitat"]
        self.assertEqual((view["state"], view["host_port_start"], view["host_port_end"]),
                         ("preparing", 32640, 32767))
        self.assertNotIn(str(self.image), str(view))

    def test_loss_of_the_whole_namespace_directory_cannot_reopen_the_pool(self):
        from reef.habitats._impl import network

        self.allocate()
        original = network.host_directory()
        preserved = original.with_name("unmounted")
        original.rename(preserved)
        try:
            second = self.host("second")
            self.assertIsNone(second.port_capacity(self.context)["available_blocks"])
            result = self.make_session(second).execute("habitats", self.command("allocate", self.create_member()))
            self.assertEqual(result["reason"], "habitat_port_catalog_unavailable")
            self.assertFalse(original.exists())
        finally:
            preserved.rename(original)
        self.assertEqual(self.manager.port_capacity(self.context)["assigned_blocks"], 1)

    def test_capacity_estimate_checks_the_leading_candidate_and_labels_unprobed_blocks(self):
        from reef.habitats._impl import network

        with patch.object(network, "block_bindable", side_effect=lambda first: first != 32640) as probe:
            estimate = self.manager.capacity(self.context)["ports"]
            self.assertEqual(probe.call_count, 2)
            self.assertEqual(estimate["availability_basis"], "table_estimate")
            self.assertEqual(estimate["available_blocks"], 247)
            self.assertEqual(estimate["verified_available_blocks"], 1)
            self.assertEqual(estimate["next_block"], 32512)
            self.assertGreater(estimate["observed_at_ns"], 0)
            probe.reset_mock()
            exact = self.manager.capacity(self.context, exhaustive=True)["ports"]
            self.assertEqual(probe.call_count, 248)
            self.assertEqual(exact["availability_basis"], "bind_probes")
            self.assertEqual(exact["verified_available_blocks"], 247)
            probe.reset_mock()
            self.assertEqual(self.allocate()["result"]["habitat"]["host_port_start"], 32512)
            self.assertGreaterEqual(probe.call_count, 2)

    def test_busy_pre_listen_block_is_skipped_and_rechecked_on_start(self):
        from reef.habitats._impl import network

        with patch.object(network, "block_bindable", create=True, side_effect=lambda first: first != 1024):
            self.assertEqual(self.manager.port_capacity(self.context)["available_blocks"], 247)
            self.assertEqual(self.allocate()["result"]["habitat"]["host_port_start"], 32640)
        with patch.object(network, "block_bindable", create=True, side_effect=lambda first: first != 32640):
            result = self.session.execute("habitats", self.command("start"))
            self.assertEqual(result["reason"], "habitat_ports_in_use")
            self.assertFalse(self.driver.launches)

    def test_a_missing_runtime_record_never_permits_replacement_launch_or_reuse(self):
        self.allocate()
        self.start()
        with self.manager._db(write=True) as db:
            db.execute("DELETE FROM instances WHERE member_id=?", (self.member,))
        self.assertFalse(self.manager.release_confirmed(self.context, self.member, None))
        restart = self.session.execute("habitats", self.command("start"))
        self.assertEqual(restart["reason"], "original_habitat_unresolved")
        self.assertEqual(len(self.driver.launches), 1)
        self.assertEqual(self.move(32640, 2048)["status"], "rejected")
        with self.assertRaises(ValueError):
            self.manager.runtime_commitments(self.context)
        with self.manager._db(write=True) as db:
            db.execute("UPDATE allocations SET active_start=NULL,state='ready'")
        with self.assertRaises(ValueError):
            self.manager.runtime_commitments(self.context)
        self.assertEqual(self.session.execute("habitats", self.command("start"))["status"], "rejected")
        self.assertEqual(len(self.driver.launches), 1)

    def test_missing_reservation_cannot_be_reused_by_a_new_profile(self):
        from contextlib import closing
        import sqlite3
        from reef.habitats._impl import network

        self.allocate()
        catalog = network.host_directory() / "ports.sqlite"
        with closing(sqlite3.connect(catalog)) as db, db:
            self.assertEqual(db.execute("DELETE FROM reservations").rowcount, 1)
        fresh = self.host("another")
        request = self.command("allocate", self.create_member())
        for manager in (fresh, self.make_manager()):
            view = manager.port_capacity(self.context)
            self.assertIsNone(view["available_blocks"], view)
            self.assertEqual(view["reason"], "habitat_port_catalog_unavailable")
            denied = self.make_session(manager).execute("habitats", request)
            self.assertEqual(denied["reason"], "habitat_port_catalog_unavailable", denied)
        self.assertFalse(self.driver.launches)

    def test_scoped_assignment_requires_an_operator_who_can_read_the_member(self):
        from reef.capabilities import Context

        def read(context):
            return self.manager.port_capacity(context, self.member)["assignment"]

        self.assertEqual(read(self.context), {"state": "unassigned"})
        self.allocate()
        self.assertEqual(read(self.context), {"state": "held", "host_port_start": 32640, "host_port_end": 32767})
        with self.assertRaises(PermissionError):
            read(Context(self.member, self.context.scope, self.context.guest_boot))
        self.allowed = False
        with self.assertRaises(PermissionError):
            read(self.context)

    def test_verified_retirement_survives_loss_of_a_stopped_runtime_observer(self):
        self.allocate()
        self.start()
        self.assertEqual(self.session.execute("habitats", self.command("stop"))["status"], "known")
        self.member_session.execute("members", self.command("remove"))
        release = self.command("release_ports")
        release["arguments"]["expected_first"] = 32640
        self.assertEqual(self.session.execute("habitats", release)["status"], "known")
        self.driver.processes.clear()
        reopened = self.make_manager()
        self.assertEqual(reopened.runtime_commitments(self.context), [])
        self.assertEqual(reopened.configured_peaks(self.context), (0, 0))
        self.assertTrue(reopened.release_confirmed(self.context, self.member, None))

    def test_unbound_dispatch_after_a_long_history_still_closes_live_admission(self):
        from uuid import uuid4

        self.allocate()
        self.start()
        with self.manager._db(write=True) as db:
            db.executemany("INSERT INTO guest_dispatches VALUES (?,?,?)",
                           ((self.member, uuid4().hex, "a" * 64) for _ in range(500)))
            db.execute("INSERT INTO guest_dispatches VALUES (?,?,?)", (uuid4().hex, uuid4().hex, "a" * 64))
        with self.assertRaisesRegex(ValueError, "Unbound habitat runtime"):
            self.manager.runtime_commitments(self.context)
