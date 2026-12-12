"""Existing turns may use their own output allowance when new work cannot fit."""

import unittest
from unittest.mock import patch

from tests.brains import test_event_capacity as fixtures


PERMISSION = ("permission", "waiting_permission", "respond",
              {"request_id": "permission-1", "response": {"option_id": "allow-once"}})
HELD = ("held", "held", "resume", {})


class OperationReserveTests(unittest.TestCase):
    setUp = fixtures.EventCapacityTests.setUp
    close_managers = fixtures.EventCapacityTests.close_managers
    open_session = fixtures.EventCapacityTests.open_session
    command = fixtures.EventCapacityTests.command
    bind = fixtures.EventCapacityTests.bind
    wait_state = fixtures.EventCapacityTests.wait_state
    open_brain = fixtures.EventCapacityTests.open_brain
    open_other_brain = fixtures.EventCapacityTests.open_other_brain
    submit = fixtures.EventCapacityTests.submit

    def pending_turn(self, mode, state):
        self.backend.mode = mode
        self.backend.resume_state = "completed"
        self.backend.respond_output = "After approval"
        original = self.submit(self.session)
        self.assertEqual(original["status"], "known", original)
        self.wait_state(self.session, {state})
        return original["operation"]

    def test_safe_hold_releases_output_space_and_requires_a_new_check_before_resume(self):
        self.open_brain()
        other, second = self.open_other_brain()
        original = self.pending_turn("held", "held")
        self.backend.mode = "complete"
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 7 * 1024**2
            fresh = other.execute("brains", self.command("submit", {
                "member_id": second, "generation": 1, "prompt": "New work"}))
            self.assertEqual(fresh["status"], "known", fresh)
            self.managers[-1].close(wait=True)
            usage.return_value.free = 0
            resume = self.command("resume", {"member_id": self.member_id, "generation": 1})
            self.assertEqual(self.session.execute("brains", resume)["reason"], "event_storage_unavailable")
        self.assertEqual(self.session.lookup(original)["result"]["operation_state"], "held")
        self.assertEqual(self.session.execute("brains", resume)["status"], "known")
        self.wait_state(self.session, {"completed"})

    def test_one_turn_fits_but_a_second_member_cannot_take_its_space(self):
        self.open_brain()
        other, second = self.open_other_brain()
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 7 * 1024**2
            for mode, state, action, extra in (PERMISSION, ("unknown", "unknown", "resume", {})):
                with self.subTest(action=action):
                    original = self.pending_turn(mode, state)
                    refused = other.execute("brains", self.command("submit", {
                        "member_id": second, "generation": 1, "prompt": "New work"}))
                    self.assertEqual((refused["status"], refused["reason"]),
                                     ("rejected", "event_storage_unavailable"))
                    control = self.command(action, {"member_id": self.member_id, "generation": 1, **extra})
                    accepted = self.session.execute("brains", control)
                    self.assertEqual(accepted["status"], "known", accepted)
                    self.wait_state(self.session, {"completed"})
                    self.assertEqual(self.session.lookup(original)["result"]["operation_state"], "completed")
        self.assertEqual([call[0] for call in self.backend.calls],
                         ["open", "open", "submit", "respond", "submit", "resume"])

    def continue_with_reserve(self, mode, state, action, extra):
        self.open_brain()
        original = self.pending_turn(mode, state)
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 5 * 1024**2
            control = self.command(action, {"member_id": self.member_id, "generation": 1, **extra})
            accepted = self.session.execute("brains", control)
            self.assertEqual(accepted["status"], "known", accepted)
            self.wait_state(self.session, {"completed"})
            self.assertEqual(self.session.lookup(original)["result"]["operation_state"], "completed")
            refused = self.submit(self.session, "New work")
            self.assertEqual((refused["status"], refused["reason"]), ("rejected", "event_storage_unavailable"))
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "submit", action])

    def test_permission_answer_can_draw_on_the_control_reserve(self):
        self.continue_with_reserve(*PERMISSION)

    def test_held_turn_can_draw_on_the_control_reserve(self):
        self.continue_with_reserve(*HELD)

    def test_recovery_must_not_spend_another_pending_permissions_reservation(self):
        self.open_brain()
        other, second = self.open_other_brain()
        original = self.pending_turn("held", "held")
        first, self.member_id = self.member_id, second
        self.backend.mode = "permission"
        pending = self.submit(other)
        self.wait_state(other, {"waiting_permission"})
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 5 * 1024**2
            arguments = {"member_id": first, "generation": 1}
            refused = self.session.execute("brains", self.command("resume", arguments))
            self.assertEqual((refused["status"], refused["reason"]), ("rejected", "event_storage_unavailable"))
            self.assertEqual(self.session.lookup(original)["result"]["operation_state"], "held")
            stopped = other.execute("brains", self.command("interrupt", {
                "member_id": second, "generation": 1, "expected_turn_id": pending["operation"]["operation_id"]}))
            self.assertEqual(stopped["status"], "known", stopped)
            self.wait_state(other, {"cancelled"})
            self.member_id = first
            retried = self.session.execute("brains", self.command("resume", arguments))
            self.assertEqual(retried["status"], "known", retried)
            self.wait_state(self.session, {"completed"})
        self.assertEqual([call[0] for call in self.backend.calls],
                         ["open", "open", "submit", "submit", "interrupt", "resume"])

    def test_space_loss_after_queueing_preserves_the_original_for_an_explicit_retry(self):
        self.open_brain()
        for mode, state, action, extra in (PERMISSION, HELD):
            with self.subTest(action=action):
                original = self.pending_turn(mode, state)
                arguments = {"member_id": self.member_id, "generation": 1, **extra}
                control = self.command(action, arguments)
                with patch("shutil.disk_usage") as usage:
                    usage.return_value.free = 7 * 1024**2

                    def fill_disk(event):
                        if event == "reserved":
                            usage.return_value.free = 0

                    session = self.open_session(checkpoint=fill_disk)
                    queued = session.execute("brains", control)
                    self.assertEqual(queued["status"], "known", queued)
                    self.managers[-1].close(wait=True)
                    failed = self.session.lookup(queued["operation"])
                    self.assertEqual(failed["result"]["operation_state"], "failed")
                    self.assertEqual(self.session.lookup(original)["result"]["operation_state"], state)
                    self.wait_state(self.session, {state})
                    self.assertFalse(any(call[0] == action for call in self.backend.calls))
                self.assertEqual(self.session.execute("brains", control), failed)
                retried = self.session.execute("brains", self.command(action, arguments))
                self.assertEqual(retried["status"], "known", retried)
                self.wait_state(self.session, {"completed"})
                self.assertEqual(self.session.lookup(original)["result"]["operation_state"], "completed")
                self.assertEqual(sum(call[0] == action for call in self.backend.calls), 1)

    def test_session_recovery_without_an_unfinished_turn_needs_no_output_allowance(self):
        self.open_brain()
        session = self.open_session()
        with patch("shutil.disk_usage", side_effect=OSError):
            resumed = session.execute("brains", self.command("resume", {
                "member_id": self.member_id, "generation": 1}))
            self.assertEqual(resumed["status"], "known", resumed)
            self.managers[-1].close(wait=True)
            self.assertEqual(session.lookup(resumed["operation"])["result"]["operation_state"], "ready")
        self.assertEqual([call[0] for call in self.backend.calls], ["open", "resume"])
        self.assertIsNone(self.backend.calls[-1][1].turn_id)
