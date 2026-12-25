"""Member-initiated maintenance stays available without a healthy guest."""

import json
import os
import socket
import struct
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.core import GuestChannel
from tests.core import test_runtime as fixtures


def command(action, **arguments):
    value = {"version": 1, "action": action, "arguments": arguments}
    if action != "read":
        value["operation_id"] = uuid4().hex
    return value


class MemberHabitatTests(unittest.TestCase):
    setUp = fixtures.CoreRuntimeTests.setUp
    reopen = fixtures.CoreRuntimeTests.reopen
    member = fixtures.CoreRuntimeTests.member
    choose = staticmethod(fixtures.CoreRuntimeTests.choose)
    final = staticmethod(fixtures.CoreRuntimeTests.final)

    def test_member_sees_only_the_shortfall_when_the_host_cannot_fit_a_copy(self):
        member = self.member()
        session = self.core.workspace(member)
        with patch("shutil.disk_usage") as space:
            space.return_value.free = 32 * 1024**2
            for action in ("snapshot", "restore"):
                refused = session.execute("habitat", command(action))
                self.assertEqual(refused["reason"], "habitat_disk_space_insufficient", refused)
                self.assertEqual(set(refused["result"]), {"shortfall_bytes"})
                self.assertGreater(refused["result"]["shortfall_bytes"], 0)
        self.assertEqual(session.execute("habitat", command("read"))["result"]["habitat"]["state"], "running")

    def test_member_replaces_own_slot_and_core_restores_only_on_request(self):
        first, second = self.member("One"), self.member("Two")
        owner = self.core.workspace(first)
        other = self.core.workspace(second)
        view = owner.execute("habitat", command("read"))
        self.assertEqual(view["status"], "known", view)
        self.assertEqual(view["result"]["habitat"]["host_port_end"] -
                         view["result"]["habitat"]["host_port_start"], 127)
        self.assertNotIn("pid", view["result"]["habitat"])
        self.assertNotIn(str(self.root), json.dumps(view))
        foreign = owner.execute("habitat", command("restore", member_id=second))
        self.assertEqual(foreign["status"], "rejected")
        self.assertEqual(other.execute("habitat", command("read"))["result"]["habitat"]["state"], "running")

        disk = self.driver.launches[0].disk_path
        with disk.open("r+b") as stream:
            stream.write(b"saved")
        request = command("snapshot")
        saved = owner.execute("habitat", request)
        self.assertEqual(saved["status"], "known", saved)
        self.assertTrue(owner.operation_complete(saved["operation"], saved))
        self.assertEqual(other.lookup(saved["operation"])["status"], "rejected")
        self.assertEqual(other.lookup(dict(saved["operation"], principal=second))["status"], "unknown")
        with disk.open("r+b") as stream:
            stream.write(b"after")
        fresh = self.reopen().workspace(first)
        self.assertEqual(fresh.execute("habitat", request), saved)
        self.assertEqual(fresh.lookup(saved["operation"]), saved)
        self.assertEqual(fresh.execute("habitat", dict(request, action="restore"))["reason"], "operation_conflict")
        with disk.open("rb") as stream:
            self.assertEqual(stream.read(5), b"after")
        restored = fresh.execute("habitat", command("restore"))
        self.assertEqual(restored["result"]["habitat"]["state"], "stopped")
        with disk.open("rb") as stream:
            self.assertEqual(stream.read(5), b"saved")
        self.assertEqual(len(self.driver.launches), 2)
        self.assertEqual(fresh.execute("habitat", command("start"))["result"]["habitat"]["state"], "running")
        self.assertEqual(len(self.driver.launches), 3)
        self.assertEqual(self.model_requests, [])

    def test_exact_offline_loss_review_survives_reopen_but_not_a_later_disk_change(self):
        member = self.member()
        session = self.core.workspace(member)
        allocation = self.driver.launches[0]
        disk = allocation.disk_path
        preview = command("read", review="restore")
        self.assertEqual(session.execute("habitat", preview)["reason"], "disk_review_requires_offline_guest")
        self.driver.runtimes[allocation.start_id] = {"state": "stopped"}
        with disk.open("r+b") as stream:
            stream.write(b"local evolution")
        review = session.execute("habitat", preview)["result"]["disk_review"]
        self.assertEqual(review["replace"], "working_boot_disk")
        self.assertFalse(review["identical"])
        self.assertIn("added_disks", review["excluded"])
        self.assertNotIn(str(self.root), str(review))
        request = command("restore", confirmation=review["confirmation"], accept_disk_loss=True)
        for arguments in ({"confirmation": review["confirmation"]}, {"accept_disk_loss": True},
                          {**request["arguments"], "accept_disk_loss": False}):
            self.assertEqual(session.execute("habitat", command("restore", **arguments))["status"], "rejected")
        self.assertEqual(session.execute("habitat", command("snapshot", **request["arguments"]))["reason"],
                         "disk_review_changed")
        with disk.open("r+b") as stream:
            stream.write(b"another change")
        self.assertEqual(session.execute("habitat", request)["reason"], "disk_review_changed")
        with disk.open("rb") as stream:
            self.assertEqual(stream.read(14), b"another change")
        fresh = session.execute("habitat", preview)["result"]["disk_review"]
        approved = command("restore", confirmation=fresh["confirmation"], accept_disk_loss=True)
        current = self.reopen().workspace(member)
        restored = current.execute("habitat", approved)
        self.assertEqual(restored["result"]["operation_state"], "completed", restored)
        self.assertTrue(restored["result"]["accept_disk_loss"])
        self.assertTrue(current.execute("habitat", preview)["result"]["disk_review"]["identical"])
        with disk.open("r+b") as stream:
            stream.write(b"subsequent")
        self.assertEqual(current.execute("habitat", approved), restored)
        self.assertEqual(current.lookup(restored["operation"]), restored)
        self.assertEqual(current.execute("habitat", {**approved, "arguments": {}})["reason"], "operation_conflict")
        with disk.open("rb") as stream:
            self.assertEqual(stream.read(10), b"subsequent")
        self.assertEqual(len(self.driver.launches), 1)

    def test_guest_crash_still_allows_member_to_ask_core_for_birth_disk(self):
        member = self.member()
        original = self.driver.launches[0]
        self.driver.runtimes[original.start_id] = {"state": "stopped"}
        with original.disk_path.open("r+b") as stream:
            stream.write(b"broken")
        session = self.core.workspace(member)
        self.assertEqual(session.execute("workspace", command("read", path="secret"))["status"], "rejected")
        with original.disk_path.open("rb") as stream:
            self.assertEqual(stream.read(6), b"broken")
        self.steps.extend((self.choose("tools.connect", {"capability": "habitat"}, "connect"),
                           self.choose("habitat.restore", {}, "restore"),
                           self.final("I asked Core to restore the disk.")))
        result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="Restore my birth disk.")
        self.assertEqual(result["result"]["operation_state"], "completed", result)
        with original.disk_path.open("rb") as stream:
            self.assertEqual(stream.read(14), b"fixture-volume")
        self.assertEqual(self.channels, [])
        self.assertEqual(len(self.driver.launches), 1)

    def test_one_habitat_observation_per_description_refreshed_on_next_call(self):
        member = self.member()
        session = self.core.workspace(member, discover=False)
        with patch.object(self.core, "execute", wraps=self.core.execute) as execute:
            for expected in (1, 2):
                description = next(item for item in session.describe() if item["name"] == "habitat")
                self.assertIn("stop", description["commands"])
                reads = [call for call in execute.call_args_list if call.args[:2] == ("habitats", "read")]
                self.assertEqual(len(reads), expected)

    def test_confirmed_no_send_can_be_authorized_again_with_only_the_same_arguments(self):
        from unittest.mock import Mock
        member = self.member()
        gate = Mock()
        gate.guest_send.return_value = False
        self.core._dispatch_control = gate
        session = self.core.workspace(member)
        operation = command("write", path="note", content="authorized")
        denied = session.execute("workspace", operation)
        self.assertEqual(denied["reason"], "dispatch_admission_denied")
        self.assertNotIn("execute", self.channels[-1]["methods"])
        self.assertEqual(session.lookup(denied["operation"]), denied)
        gate.guest_send.return_value = True
        conflict = {**operation, "arguments": {"path": "other", "content": "different"}}
        self.assertEqual(session.execute("workspace", conflict)["reason"], "operation_conflict")
        done = session.execute("workspace", operation)
        self.assertEqual(done["status"], "known", done)
        self.assertEqual(session.execute("workspace", operation), done)
        self.assertEqual(self.channels[-1]["methods"].count("execute"), 1)
        self.assertEqual(gate.guest_send.call_count, 2)

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux guest channel peer identity")
    def test_native_channel_verifies_once_and_distinguishes_no_socket_from_lost_reply(self):
        member = self.member()
        allocation = self.core.habitats.allocation(self.core.context, member)
        self.factories["channel_factory"] = GuestChannel
        core = self.reopen()
        with patch.object(GuestChannel, "hello", return_value=self.services[member].context):
            session = core.workspace(member)
        operation = command("write", path="note", content="once")
        with patch.object(core.habitats, "verify", wraps=core.habitats.verify) as verify:
            absent = session.execute("workspace", operation)
            self.assertEqual(verify.call_count, 1)
            self.assertEqual((absent["status"], absent["reason"]), ("rejected", "guest_unavailable"))
            self.assertEqual(session.lookup(absent["operation"]), absent)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            from reef._foundation import unix_socket_address
            with unix_socket_address(allocation.control_path) as address:
                listener.bind(address)
            with patch("reef.core._impl.guest.socket.socket") as create:
                peer = create.return_value.__enter__.return_value
                peer.getsockopt.return_value = struct.pack("3i", allocation.pid, os.getuid(), os.getgid())
                peer.recv.side_effect = TimeoutError
                self.assertEqual(session.execute("workspace", operation)["status"], "unknown")
                self.assertEqual(session.execute("workspace", operation)["status"], "unknown")
                methods = [json.loads(call.args[0])["method"] for call in peer.sendall.call_args_list]
                self.assertEqual(methods, ["execute", "lookup"])

    def test_guest_rejection_has_a_durable_receipt_and_does_not_redeliver(self):
        member = self.member()
        session = self.core.workspace(member)
        operation = command("write", path="../outside", content="refuse")
        rejected = session.execute("workspace", operation)
        self.assertEqual((rejected["status"], rejected["reason"]), ("rejected", "invalid_workspace_path"))
        recovered = self.reopen().workspace(member)
        self.assertEqual(recovered.lookup(rejected["operation"]), rejected)
        self.assertTrue(recovered.operation_refused(rejected["operation"], rejected))
        self.assertFalse(recovered.operation_refused(rejected["operation"], {**rejected, "reason": "unrelated"}))
        self.assertEqual(recovered.execute("workspace", operation), rejected)
        self.assertNotIn("execute", self.channels[-1]["methods"])

    def test_restore_does_not_replay_sent_effects_even_if_the_guest_journal_is_lost(self):
        member = self.member()
        original = self.core.workspace(member)
        write = command("write", path="note", content="only once")
        self.assertEqual(original.execute("workspace", write)["status"], "known")
        self.assertEqual(original.execute("habitat", command("restore"))["status"], "known")
        # The serial fixture lives outside the disk. Simulate the old guest
        # restored to its birth state, before either file existed.
        service = self.services[member]
        note = service.workspace / "note"
        note.unlink()
        for journal in service.workspace.parent.joinpath("journal").glob("*.sqlite"):
            journal.unlink()
        self.assertEqual(original.execute("habitat", command("start"))["status"], "known")
        fresh = self.reopen().workspace(member)
        replayed = fresh.execute("workspace", write)
        self.assertEqual(replayed["status"], "unknown", replayed)
        self.assertFalse(note.exists())
        self.assertNotIn("execute", self.channels[-1]["methods"])
        changed = dict(write, arguments={"path": "other", "content": "changed"})
        self.assertEqual(fresh.execute("workspace", changed)["reason"], "operation_conflict")

    def test_active_serial_request_excludes_restore_but_missing_evidence_does_not(self):
        member = self.member()
        owner = self.core.workspace(member)
        service = self.services[member]
        attempts = []

        def lose_reply(request):
            attempts.append(owner.execute("habitat", command("restore")))
            raise TimeoutError("Unconfirmed effect")

        service.handle = lose_reply
        result = owner.execute("workspace", command("write", path="test", content="maybe"))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(attempts[0]["status"], "rejected")
        self.assertEqual(owner.execute("habitat", command("restore"))["status"], "known")

    def test_broken_serial_service_does_not_prevent_member_requested_repair(self):
        member = self.member()

        class Broken:
            def __init__(self, *args, **kwargs):
                pass

            def hello(self):
                raise TimeoutError("No guest reply")

        self.factories["channel_factory"] = Broken
        session = self.reopen().workspace(member)
        self.assertEqual(session.execute("workspace", command("read", path="test"))["status"], "rejected")
        self.assertEqual(session.execute("habitat", command("restore"))["status"], "known")

    def test_snapshot_cannot_overwrite_another_active_host_dispatch(self):
        member = self.member()
        attempts = []

        def during_model_request(request):
            attempts.append(self.core.execute("habitats", "restore", {"member_id": member}, uuid4().hex))

        self.before_model = during_model_request
        self.steps.append(self.final("Still active."))
        result = self.core.brain(member, "run", operation_id=uuid4().hex, objective="No disk changes.")
        self.assertEqual(result["result"]["operation_state"], "completed")
        self.assertEqual(attempts[0]["status"], "rejected", attempts)
        self.assertEqual(self.core.habitats.allocation(self.core.context, member).state, "running")

    def test_termination_hold_blocks_restore_and_start_from_a_previously_bound_session(self):
        member = self.member()
        existing = self.core.workspace(member)
        stage = self.core.execute_decision("termination_stage_a", uuid4().hex, actor={"kind": "human"},
                                           member_id=member, intent="terminate")
        self.assertEqual(stage["status"], "known", stage)
        for action in ("restore", "snapshot", "start"):
            result = existing.execute("habitat", command(action))
            self.assertEqual(result["status"], "rejected", result)
        self.assertEqual(len(self.driver.launches), 1)

    def test_member_stop_graceful_timeout_refuses_power_cut_until_explicit_force_and_preserves_snapshot(self):
        from reef.core._impl import operator

        first, second = self.member("One"), self.member("Two")
        owner = self.core.workspace(first)
        other = self.core.workspace(second)
        allocation = self.driver.launches[0]
        snapshot_path = allocation.runtime_dir / "snapshot.raw"
        before_snapshot = snapshot_path.read_bytes()[:64]

        # Foreign member cannot stop another member's habitat.
        self.assertEqual(other.execute("habitat", command("stop", member_id=first))["status"], "rejected")

        # Simulate a guest that ignores graceful shutdown unless force=True.
        stops = []

        def two_stage_stop(vm, *, authorize, force=True):
            if authorize() is not True:
                raise PermissionError("Habitat authority revoked")
            stops.append((vm.start_id, force))
            if not force:
                return {"state": "running", "reason": "graceful_stop_timed_out"}
            self.driver.runtimes[vm.start_id] = {"state": "stopped"}
            return {"state": "stopped"}

        self.driver.stop = two_stage_stop

        # Default member habitat.stop uses force=False and refuses to cut power on timeout.
        graceful = command("stop")
        timed_out = owner.execute("habitat", graceful)
        self.assertEqual(timed_out["status"], "known", timed_out)
        self.assertEqual(timed_out["result"]["operation_state"], "failed")
        self.assertEqual(timed_out["result"]["reason"], "graceful_stop_timed_out")
        self.assertEqual(timed_out["result"]["habitat"]["state"], "running")
        self.assertTrue(owner.operation_complete(timed_out["operation"], timed_out))
        self.assertEqual(owner.execute("habitat", graceful), timed_out)
        self.assertEqual(owner.lookup(timed_out["operation"]), timed_out)
        self.assertEqual(owner.execute("habitat", {**graceful, "arguments": {"force": True}})["reason"],
                         "operation_conflict")

        # Follow-up stop with fresh operation_id and force=True stops the VM cleanly.
        forced = command("stop", force=True)
        stopped = owner.execute("habitat", forced)
        self.assertEqual(stopped["status"], "known", stopped)
        self.assertEqual(stopped["result"]["operation_state"], "completed")
        self.assertEqual(stopped["result"]["habitat"]["state"], "stopped")
        self.assertEqual(stops, [(allocation.start_id, False), (allocation.start_id, True)])
        self.assertEqual(snapshot_path.read_bytes()[:64], before_snapshot)

        # CLI flags parse cleanly for nested_virtualization and stop force/graceful-only.
        parsed_nested = operator.parser().parse_args([
            "service", "habitat_configure", "--member", first, "--operation-id", uuid4().hex,
            "--nested-virtualization",
        ])
        self.assertTrue(parsed_nested.nested_virtualization)
        parsed_stop = operator.parser().parse_args([
            "stop", "--member", first, "--operation-id", uuid4().hex, "--graceful-only",
        ])
        self.assertIs(parsed_stop.force, False)

    def test_service_nested_virtualization_requires_admin_and_works_offline_for_regular_human_member(self):
        import time
        from reef.core import CoreService

        with CoreService(self.core) as service:
            added = service.request("human_add", display_name="Regular", linux_uid=20001, operation_id=uuid4().hex)
            self.assertEqual(added["status"], "known", added)
            regular_id = added["result"]["human"]["human_id"]

            member = self.member("Owned")
            self.core.humans.record_member_creator(member, regular_id)
            allocation = self.driver.launches[0]
            self.driver.runtimes[allocation.start_id] = {"state": "stopped"}

            # Regular human creator cannot toggle nested_virtualization.
            refused = service.request_as(
                regular_id, "habitat_configure", member_id=member, nested_virtualization=True,
                operation_id=uuid4().hex,
            )
            self.assertEqual(refused["status"], "rejected", refused)
            self.assertEqual(refused["reason"], "admin_required")

            # Administrator can toggle nested_virtualization offline even on a regular human's member.
            enabled = service.request(
                "habitat_configure", member_id=member, nested_virtualization=True, operation_id=uuid4().hex,
            )
            self.assertEqual(enabled["status"], "known", enabled)
            op_id = enabled["result"]["operation_id"]
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                view = service.request("habitat", member_id=member)
                if view["status"] == "known" and view["result"].get("nested_virtualization") is True:
                    break
                time.sleep(0.02)
            self.assertTrue(view["result"]["nested_virtualization"], view)
            self.assertFalse(view["result"]["io_error"])
            receipt = service.request("lookup", operation_id=op_id)
            self.assertEqual(receipt["status"], "known", receipt)

