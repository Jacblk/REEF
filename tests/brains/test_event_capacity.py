"""Output storage admission observed through the public brain session."""

from types import SimpleNamespace
import sqlite3
import unittest
from unittest.mock import patch

from reef.brains import BackendResult, BrainManager
from reef.capabilities import Session
from reef.members import MembersAdapter
from tests.brains import test_manager as fixtures


class EventCapacityTests(unittest.TestCase):
    setUp = fixtures.BrainManagerTests.setUp
    close_managers = fixtures.BrainManagerTests.close_managers
    open_session = fixtures.BrainManagerTests.open_session
    command = fixtures.BrainManagerTests.command
    bind = fixtures.BrainManagerTests.bind
    wait_state = fixtures.BrainManagerTests.wait_state
    open_brain = fixtures.BrainManagerTests.open_brain

    def submit(self, session, prompt="Hello"):
        return session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": prompt}))

    def test_low_space_rejects_before_inference_and_recovery_allows_a_fresh_turn(self):
        self.open_brain()
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 1024
            refused = self.submit(self.session)
            self.assertEqual((refused["status"], refused["reason"]), ("rejected", "event_storage_unavailable"))
            self.assertFalse(self.backend.entered.is_set())
            self.wait_state(self.session, {"ready"})
        self.assertEqual(self.submit(self.session, "Fresh")["status"], "known")
        self.wait_state(self.session, {"completed"})
        self.assertEqual([call[2] for call in self.backend.calls if call[0] == "submit"], ["Fresh"])

    def test_storage_lost_after_reservation_prevents_dispatch(self):
        self.open_brain()
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 1024**3

            def fill_disk(event):
                if event == "reserved":
                    usage.return_value.free = 0

            session = self.open_session(checkpoint=fill_disk)
            submitted = self.submit(session)
            self.assertEqual(submitted["status"], "known")
            state = self.wait_state(session, {"failed", "completed"})
            self.assertEqual(state["result"]["brain"]["state"], "failed")
            self.assertEqual(state["result"]["brain"]["reason"], "event_storage_unavailable")
            self.assertFalse(self.backend.entered.is_set())
        self.assertEqual(session.lookup(submitted["operation"])["result"]["operation_state"], "failed")

    def test_failed_settlement_after_dispatch_cannot_report_running_forever_or_repeat(self):
        self.open_brain()

        def lose_settlement(event):
            if event == "backend_returned":
                raise sqlite3.OperationalError("Simulated write failure after output")

        session = self.open_session(checkpoint=lose_settlement)
        command = self.command("submit", {"member_id": self.member_id, "generation": 1, "prompt": "Once"})
        receipt = session.execute("brains", command)
        self.managers[-1].close(wait=True)
        outcome = session.lookup(receipt["operation"])["result"]
        self.assertEqual((outcome["operation_state"], outcome["brain"]["state"]), ("unknown", "unknown"))
        self.assertEqual(session.execute("brains", command)["result"], outcome)
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit"])

    def test_unavailable_free_space_cannot_authorize_inference(self):
        self.open_brain()
        with patch("shutil.disk_usage") as usage:
            usage.side_effect = (OSError(), SimpleNamespace(), SimpleNamespace(free=None), SimpleNamespace(free="0"))
            for case in ("read failure", "missing free", "null free", "non-numeric free"):
                with self.subTest(case=case):
                    refused = self.submit(self.session)
                    self.assertEqual((refused["status"], refused["reason"]), ("rejected", "event_storage_unavailable"))
        self.assertFalse(self.backend.entered.is_set())

    def test_low_space_preserves_pending_permission_and_held_turn(self):
        self.open_brain()
        binding = {"member_id": self.member_id, "generation": 1}
        for mode, state, action, extra in (
                ("permission", "waiting_permission", "respond",
                 {"request_id": "permission-1", "response": {"option_id": "allow-once"}}),
                ("held", "held", "resume", {})):
            self.backend.mode = mode
            self.backend.resume_state = "completed"
            original = self.submit(self.session)
            self.wait_state(self.session, {state})
            with patch("shutil.disk_usage", return_value=SimpleNamespace(free=0)):
                blocked = self.session.execute("brains", self.command(action, {**binding, **extra}))
                self.assertEqual(blocked["reason"], "event_storage_unavailable")
                self.assertEqual(self.session.lookup(original["operation"])["result"]["operation_state"], state)
            accepted = self.session.execute("brains", self.command(action, {**binding, **extra}))
            self.assertEqual(accepted["status"], "known", accepted)
            self.wait_state(self.session, {"completed"})

    def open_other_brain(self):
        original = self.member_id
        members = Session(self.context, [MembersAdapter(self.context, self.members)], authorize=self.authorize)
        created = members.execute("members", self.command("create", {
            "name": "Elm", "initial_note": "Second member", "storage_bytes": 1048576, "retention_seconds": 3600}))
        second = created["result"]["member"]["member_id"]
        other = self.open_session()
        self.member_id = second
        self.open_brain(other)
        self.member_id = original
        return other, second

    def test_other_manager_cannot_spend_an_inflight_turn_reservation(self):
        self.open_brain()
        original = self.member_id
        other, second = self.open_other_brain()
        self.backend.block = True
        with patch("shutil.disk_usage") as usage:
            # Sufficient for one projected turn and the control reserve.
            usage.return_value.free = 7 * 1024**2
            first = self.submit(self.session)
            self.assertTrue(self.backend.entered.wait(3))
            self.member_id = second
            refused = self.submit(other)
            self.assertEqual((refused["status"], refused["reason"]), ("rejected", "event_storage_unavailable"))
            self.member_id = original
            usage.return_value.free = 0
            self.assertEqual(self.session.lookup(first["operation"])["status"], "known")
            stopped = self.session.execute("brains", self.command("interrupt", {
                "member_id": original, "generation": 1, "expected_turn_id": first["operation"]["operation_id"]}))
            self.assertEqual(stopped["status"], "known")
            self.wait_state(self.session, {"cancelled"})
        self.backend.release.set()

    def test_an_expired_turn_cannot_claim_output_space_after_its_body_is_removed(self):
        self.open_brain()
        self.backend.mode = "held"
        held = self.submit(self.session)
        self.wait_state(self.session, {"held"})
        BrainManager.expire_transcripts(self.brain_root, [{
            "member_id": self.member_id, "operation_id": held["operation"]["operation_id"]}])
        self.backend.mode = "complete"
        other, self.member_id = self.open_other_brain()
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 7 * 1024**2
            self.assertEqual(self.submit(other)["status"], "known")
            self.wait_state(other, {"completed"})

    def test_retained_output_cannot_close_other_members_at_the_former_shared_limit(self):
        self.open_brain()
        _, second = self.open_other_brain()
        retained = self.open_session(transcript_retention_seconds=604800)

        def emit_history(call, prompt, emit, guard):
            if call.member_id != second:
                for _ in range(100):
                    emit({"kind": "output", "text": "字" * 1300})
            return BackendResult("completed", session_id=call.session_id, turn_id=call.turn_id)

        self.backend.submit = emit_history
        # Each retained batch cost over 760 KiB under the old escaped JSON
        # accounting. Nineteen batches left less than one new submit.
        for _ in range(19):
            self.assertEqual(self.submit(retained)["status"], "known")
            self.wait_state(retained, {"completed"}, timeout=15)
        self.member_id = second
        fresh = self.open_session(transcript_retention_seconds=604800)
        result = self.submit(fresh)
        self.assertEqual(result["status"], "known", result)
        self.wait_state(fresh, {"completed"})

    def test_retention_does_not_bypass_physical_admission_or_close_control_reads(self):
        self.open_brain()
        retained = self.open_session(transcript_retention_seconds=60)
        with patch("shutil.disk_usage", side_effect=OSError):
            self.assertEqual(self.submit(retained)["reason"], "event_storage_unavailable")
            self.wait_state(retained, {"ready"})
        self.assertEqual(self.submit(retained)["status"], "known")
        self.wait_state(retained, {"completed"})
