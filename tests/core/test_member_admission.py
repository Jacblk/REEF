"""End-to-end member creation and birth admission across restarts."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import threading
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from reef._foundation import digest
from reef.core import Core
from tests.core._resource_fixture import offline_host
from tests.habitats._image import raw_image


HUMAN = {"kind": "human"}


class MemberAdmissionTests(TestCase):
    def setUp(self):
        self.enterContext(offline_host())
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = Core.provision(folder / "core", image=raw_image(folder), disk_mb=32,
                                   max_members=1, principal="operator")
        self.boot = str(uuid4())
        self.core = self.reopen()
        self.core.register_local("first", model="local")
        self.core.set_default_connection("first")

    def reopen(self):
        return Core(self.root, principal="operator", host_boot=self.boot)

    def submit(self, request_id, note="", name="Ada"):
        return self.core.submit_birth_request({"request_id": request_id, "intent": "create_member",
                                               "display_name": name, "initial_note": note}, actor=HUMAN)

    def approve(self, request_id, operation_id=None):
        return self.core.approve_birth_request(request_id, operation_id or uuid4().hex, actor=HUMAN)

    def priorities(self):
        return self.core.resource_snapshot()["birth_admission_priority"]

    @staticmethod
    def exact_frame(name):
        command = {"version": 1, "action": "create", "operation_id": "1" * 32,
                   "arguments": {"name": name, "initial_note": "", "storage_bytes": 1048576}}
        overhead = len(json.dumps(command, separators=(",", ":"), ensure_ascii=False).encode())
        count, remainder = divmod(16384 - overhead, len("🙂".encode()))
        return "🙂" * count + "x" * remainder

    def test_unicode_registration(self):
        name = "心" * 80
        notes = ["心" * 4096, "🙂" * 2719, "🙂" * 2720, '心🙂"\\\n\u0001' * 550, self.exact_frame(name)]
        self.core.expand_capacity(2 * len(notes), uuid4().hex)
        for note in notes:
            for birth in (False, True):
                with self.subTest(birth=birth, length=len(note), character=note[0]):
                    operation = uuid4().hex
                    if birth:
                        self.assertEqual(self.submit(operation, note, name)["status"], "known")
                        created = self.approve(operation)
                    else:
                        created = self.core.create_member(name, note, operation)
                    self.assertEqual(created["status"], "known", created)
                    self.core = self.reopen()
                    observed = self.core.members.lookup(self.core.context, operation)
                    member = observed.result["member"]
                    self.assertEqual(member["identity_state"], "registered")
                    self.assertEqual(member["name"], name)
                    path = self.root / "members" / "private" / member["member_id"] / "private.sqlite"
                    with closing(sqlite3.connect(path)) as db:
                        raw, checksum = db.execute("SELECT seed, seed_sha256 FROM meta").fetchone()
                    seed = json.loads(raw)
                    self.assertEqual(seed["note"], note)
                    self.assertLessEqual(len(raw.encode()), 32768)
                    self.assertEqual(checksum, digest(seed))
                    self.assertNotIn(note, str(created))
        self.assertEqual(self.priorities(), [])

    def test_oversize_never_reserves_or_takes_priority(self):
        name = "心" * 80
        for note in [self.exact_frame(name) + "x", "x" * 4097, "🙂" * 4096, "\x01" * 4096, "\ud800"]:
            with self.subTest(length=len(note)):
                direct, birth = uuid4().hex, uuid4().hex
                arguments = {"name": name, "initial_note": note, "storage_bytes": 1048576}
                self.assertEqual(self.core.create_member(name, note, direct)["status"], "rejected")
                self.assertEqual(self.core.execute("members", "create", arguments, direct)["status"], "rejected")
                self.assertEqual(self.submit(birth, note, name)["status"], "rejected")
                self.assertEqual(self.approve(birth)["status"], "rejected")
                for op in (direct, birth):
                    self.assertEqual(self.core.members.lookup(self.core.context, op).reason, "operation_not_found")
                    self.assertNotIn(op, self.core.profile.get("creation_intents", {}))
                    self.assertNotIn(op, self.core.profile.get("binding_reservations", {}))
                self.assertEqual(self.priorities(), [])
        self.assertEqual(self.reopen().create_member("Ada", "", direct)["status"], "known")

    def test_only_competing_registration_waits_for_approved_birth(self):
        request = uuid4().hex
        self.submit(request)
        self.core.create_member("Full", "", uuid4().hex)
        approval = uuid4().hex
        waiting = self.approve(request, approval)
        self.assertEqual(waiting["reason"], "capacity_unavailable")
        self.core = self.reopen()
        self.assertEqual(self.priorities(), [{"request_id": request, "state": "waiting_capacity",
                                             "reason": "capacity_unavailable", "priority": True}])
        self.core.expand_capacity(3, uuid4().hex)
        self.assertEqual(self.core.create_member("Spare", "", uuid4().hex)["status"], "known")
        denied = self.core.create_member("Competing", "", uuid4().hex)
        self.assertEqual(denied["reason"], "birth_admission_priority")
        committed = self.approve(request, approval)
        self.assertEqual(committed["result"]["birth_state"], "committed")
        self.assertEqual(self.approve(request, approval), committed)
        self.assertEqual(self.priorities(), [])

    def test_commit_interruption_does_not_lose_draft_or_reassign_reserved_identity(self):
        request = uuid4().hex
        note = "🙂" * 2720
        self.submit(request, note)

        def interrupt(event):
            if event == "create_reserved":
                raise RuntimeError("Reply lost")

        self.core.members.checkpoint = interrupt
        self.assertEqual(self.approve(request)["status"], "unknown")
        self.core = self.reopen()
        self.assertEqual(self.priorities()[0]["state"], "unknown")
        original = self.core.members.lookup(self.core.context, request).result["member"]
        self.assertEqual(original["identity_state"], "preparing")
        for decide in (self.core.withdraw_birth_request, self.core.reject_birth_request):
            self.assertEqual(decide(request, uuid4().hex, actor=HUMAN)["reason"], "birth_registration_reserved")
        self.assertEqual(self.core.create_member("New", "", uuid4().hex)["reason"], "capacity_unavailable")
        self.assertEqual(self.approve(request)["result"]["member_id"], original["member_id"])
        self.assertEqual(self.priorities(), [])

    def test_definite_failure_survives_loss_of_ledger_cleanup(self):
        request = uuid4().hex
        self.submit(request)
        # The lifecycle decision is durable before the resource writer runs.
        with patch.object(self.core, "_sync_birth_retained", side_effect=RuntimeError("Lost cleanup")), \
                patch.object(self.core._decisions.births, "_commit_birth",
                             return_value={"status": "rejected", "reason": "operation_conflict"}):
            with self.assertRaisesRegex(RuntimeError, "Lost cleanup"):
                self.approve(request)
        self.core = self.reopen()
        status = self.core.birth_request_status(request)["result"]["admission"]
        self.assertEqual((status["state"], status["reason"]), ("rejected", "operation_conflict"))
        self.assertFalse(status["priority"])
        self.assertEqual(self.priorities(), [])
        self.assertEqual(self.core.create_member("New", "", uuid4().hex)["status"], "known")

    def test_failed_approval_does_not_keep_last_seat(self):
        from tests.core.test_birth_requests import ScriptedDecisionBackend

        def decide(purpose, projection, candidates):
            return "defer" if purpose == "birth_recheck" else "queue"

        core = Core(self.root, principal="operator", host_boot=self.boot,
                    decision_model=ScriptedDecisionBackend(decide))
        request = uuid4().hex
        actor = {"kind": "human"}
        core.submit_birth_request({"request_id": request, "intent": "create_member"}, actor=actor)
        approval = core.approve_birth_request(request, uuid4().hex, actor=actor)
        self.assertEqual(approval["result"]["state"], "deferred")
        direct = self.reopen().create_member("Ada", "Welcome", uuid4().hex)
        self.assertEqual(direct["status"], "known", direct)

    def test_five_hundred_refusals_preserve_original_route_outside_configuration(self):
        core = self.core
        core.expand_capacity(2, uuid4().hex)
        for name in ("One", "Two"):
            self.assertEqual(core.create_member(name, "", uuid4().hex)["status"], "known")
        bootstrap = (self.root / "core.json").read_bytes()
        operations = [uuid4().hex for _ in range(500)]
        for operation in operations:
            result = core.create_member("Ada", "Welcome", operation)
            self.assertEqual(result["reason"], "capacity_unavailable", result)
        self.assertEqual((self.root / "core.json").read_bytes(), bootstrap)
        core = self.reopen()
        self.assertFalse(core.profile.get("binding_reservations"))
        self.assertTrue(set(operations).isdisjoint(core.profile.get("creation_intents", {})))
        core.register_local("next", model="next")
        core.set_default_connection("next")
        self.assertEqual(core.expand_capacity(4, uuid4().hex)["status"], "known")
        core = self.reopen()
        first = operations[0]
        self.assertEqual(core.create_member("Ada", "Changed", first)["reason"], "operation_conflict")
        self.assertEqual(core.create_member("Ada", "Welcome", first, connection_id="next")["reason"],
                         "operation_conflict")
        changed = {"name": "Other", "initial_note": "Welcome", "storage_bytes": 1048576}
        self.assertEqual(core.execute("members", "create", changed, operations[-1])["reason"], "operation_conflict")
        restored = core.create_member("Ada", "Welcome", first)
        self.assertEqual(restored["result"]["model_connection"]["connection_id"], "first")
        fresh = core.create_member("Fresh", "", uuid4().hex)
        self.assertEqual(fresh["result"]["model_connection"]["connection_id"], "next")

    def crash(self, body, operation):
        script = """
import os
from pathlib import Path
import sys
from unittest.mock import patch
from reef.core import Core
from tests.core._resource_fixture import offline_host

with offline_host():
    root, boot, operation = sys.argv[1:]
    core = Core(Path(root), principal="operator", host_boot=boot)
""" + textwrap.indent(textwrap.dedent(body), "    ")
        result = subprocess.run([sys.executable, "-B", "-c", script, str(self.root), self.boot, operation],
                                cwd=Path(__file__).resolve().parents[2], capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 87, result.stderr)

    def test_legacy_migration_recovers_before_and_after_publication_with_pending_registration(self):
        op = uuid4().hex
        self.core.register_local("next", model="second")
        self.crash("""
            core.members.checkpoint = lambda event: os._exit(87) if event == "create_reserved" else None
            core.create_member("Ada", "🙂" * 2720, operation)
        """, op)
        core = self.reopen()
        pending = core.members.lookup(core.context, op).result["member"]
        self.assertEqual(pending["identity_state"], "preparing")
        self.assertEqual(core.members.creation_operation(core.context, pending["member_id"]), op)
        args = {"name": "Ada", "initial_note": "🙂" * 2720, "storage_bytes": 1048576}
        self.assertEqual(core.members.inspect_creation(core.context, op, args).result["member"], pending)
        legacy = dict(core.profile, format="reef-core-v1", default_connection="next")
        legacy.pop("connection_store")
        original = uuid4().hex
        legacy["creation_intents"][original] = {"arguments_hash": digest(args), "connection_id": "first"}
        path = self.root / "core.json"
        path.write_text(json.dumps(legacy), encoding="ascii")
        before = path.read_bytes()
        self.crash("""
            with patch("reef.core._impl.profile_store._publish", side_effect=lambda *a: os._exit(87)):
                core.migrate_connections()
        """, op)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.reopen().profile["creation_intents"], legacy["creation_intents"])
        self.crash("""
            from reef.core._impl.profile_store import _publish
            def publish(*args):
                _publish(*args)
                os._exit(87)
            with patch("reef.core._impl.profile_store._publish", side_effect=publish):
                core.migrate_connections()
        """, op)
        self.assertNotIn("creation_intents", json.loads(path.read_bytes()))
        core = self.reopen()
        core.migrate_connections()
        self.assertEqual(core.profile["binding_reservations"], {op: "first"})
        self.assertEqual(core.create_member("Ada", "Changed", op)["reason"], "operation_conflict")
        self.assertEqual(core.create_member("Ada", args["initial_note"], op, connection_id="next")["reason"],
                         "operation_conflict")
        self.crash("""
            core.bind_model = lambda *a, **kw: os._exit(87)
            core.create_member("Ada", "🙂" * 2720, operation)
        """, op)
        core = self.reopen()
        self.assertEqual(core.profile["binding_reservations"], {op: "first"})
        restored = core.create_member("Ada", args["initial_note"], op)
        self.assertEqual(restored["result"]["member"]["member_id"], pending["member_id"])
        self.assertEqual(restored["result"]["model_connection"]["connection_id"], "first")
        self.assertNotIn(op, self.reopen().profile.get("binding_reservations", {}))
        core.expand_capacity(2, uuid4().hex)
        self.assertEqual(core.create_member("Other", "", original)["reason"], "operation_conflict")
        retry = core.create_member("Ada", args["initial_note"], original)
        self.assertEqual(retry["result"]["model_connection"]["connection_id"], "first")

    def test_power_loss_during_birth_is_unknown_and_replays_original(self):
        request = uuid4().hex
        self.submit(request, "🙂" * 2720)
        self.crash("""
            core.members.checkpoint = lambda event: os._exit(87) if event == "create_prepared" else None
            core.approve_birth_request(operation, "a" * 32, actor={"kind": "human"})
        """, request)
        self.core = self.reopen()
        member = self.core.members.lookup(self.core.context, request).result["member"]
        self.assertEqual(member["identity_state"], "preparing")
        status = self.core.birth_request_status(request)["result"]["admission"]
        self.assertEqual(status["state"], "unknown")
        self.assertEqual(self.approve(request, "a" * 32)["result"]["member_id"], member["member_id"])
        self.assertEqual(self.priorities(), [])

    def test_competing_direct_command_observes_live_commit_and_its_request(self):
        request = uuid4().hex
        self.submit(request, "Draft")
        entered, proceed = threading.Event(), threading.Event()
        commit = self.core._decisions.births._commit_birth

        def wait_before_registry(*args):
            entered.set()
            if not proceed.wait(10):
                raise TimeoutError("Approval not released")
            return commit(*args)

        with patch.object(self.core._decisions.births, "_commit_birth", wait_before_registry), \
                ThreadPoolExecutor(max_workers=1) as pool:
            approval = pool.submit(self.approve, request)
            try:
                self.assertTrue(entered.wait(10))
                active = self.core.birth_request_status(request)["result"]["admission"]
                self.assertEqual(active["state"], "committing")
                self.assertEqual(self.priorities(), [active])
                self.assertNotIn("Draft", str(active))
                blocked = self.core.create_member("Other", "", uuid4().hex)
                self.assertEqual(blocked["reason"], "birth_admission_priority")
            finally:
                proceed.set()
            self.assertEqual(approval.result()["result"]["birth_state"], "committed")
        self.assertFalse(self.priorities())

    def test_draft_loss_before_approval_cannot_take_priority(self):
        request = uuid4().hex
        self.submit(request, "Draft")
        (self.root / "decisions" / "initial_notes" / (request + ".json")).unlink()
        self.assertEqual(self.approve(request)["reason"], "initial_note_draft_unavailable")
        status = self.core.birth_request_status(request)["result"]
        self.assertNotIn("approved", [event["stage"] for event in status["events"]])
        self.assertEqual(self.priorities(), [])
        self.assertEqual(self.core.create_member("Other", "", uuid4().hex)["status"], "known")

    def test_birth_cannot_take_over_an_unrelated_direct_registration(self):
        operation = uuid4().hex
        self.submit(operation, "Same name and note")
        direct = self.core.create_member("Ada", "Same name and note", operation)
        self.assertEqual(direct["status"], "known")
        self.assertEqual(self.approve(operation)["reason"], "operation_conflict")
        self.assertEqual(self.priorities(), [])
        self.assertEqual(self.core.withdraw_birth_request(operation, uuid4().hex, actor=HUMAN)["status"], "known")

    def test_legacy_oversize_draft_waiting_at_capacity_is_not_a_blocker(self):
        from reef.members import MemberRegistry

        request = uuid4().hex
        # Reproduce the old order, which checked available seats before encoding.
        with patch.object(MemberRegistry, "creation_refusal", return_value=None):
            self.submit(request, "🙂" * 4096)
            self.core.create_member("Full", "", uuid4().hex)
            with patch.object(self.core, "_sync_birth_retained"):
                self.assertEqual(self.approve(request)["reason"], "capacity_unavailable")
        self.core = self.reopen()
        self.core.expand_capacity(2, uuid4().hex)
        self.assertFalse(self.priorities())
        self.assertEqual(self.core.create_member("Other", "", uuid4().hex)["status"], "known")
        self.assertEqual(self.approve(request)["reason"], "invalid_command")
        self.assertEqual(self.core.members.lookup(self.core.context, request).reason, "operation_not_found")

    def test_registered_birth_before_creator_record_still_belongs_to_original_human(self):
        human = self.core.add_human("Ada", 2310, uuid4().hex)["result"]["human"]["human_id"]
        actor = {"kind": "human", "human_id": human}
        op = uuid4().hex
        with patch.object(self.core._decisions.births, "_require_mailbox_for", return_value=True):
            queued = self.core.submit_birth_request({"request_id": op, "intent": "create_member",
                                                      "initial_note": "Hello"}, actor=actor)
        self.assertEqual(queued["status"], "known")
        with patch.object(self.core.humans, "record_member_creator", side_effect=RuntimeError("Interrupted")):
            with self.assertRaisesRegex(RuntimeError, "Interrupted"):
                self.core.approve_birth_request(op, "b" * 32, actor=actor)
        self.core = self.reopen()
        member = self.core.members.lookup(self.core.context, op).result["member"]["member_id"]
        self.assertEqual(self.core.create_member("", "Hello", op)["status"], "rejected")
        with self.assertRaises(PermissionError):
            self.core.bind_model(member, "first")
        self.assertEqual(self.approve(op, "b" * 32)["reason"], "operation_conflict")
        restored = self.core.approve_birth_request(op, "b" * 32, actor=actor)
        self.assertEqual(restored["result"]["member_id"], member)
        self.assertEqual(self.core.humans.member_creator(member), human)
