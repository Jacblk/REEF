"""A member's receipt count must not prevent permission recovery or further work."""

import unittest

from tests.brains import test_manager as fixtures


class OperationLifetimeTests(unittest.TestCase):
    setUp = fixtures.BrainManagerTests.setUp
    close_managers = fixtures.BrainManagerTests.close_managers
    open_session = fixtures.BrainManagerTests.open_session
    command = fixtures.BrainManagerTests.command
    bind = fixtures.BrainManagerTests.bind
    wait_state = fixtures.BrainManagerTests.wait_state
    open_brain = fixtures.BrainManagerTests.open_brain

    def test_permission_at_operation_1024_survives_reopen_and_preserves_prior_receipts(self):
        self.open_brain()
        first = self.command("submit", {"member_id": self.member_id, "generation": 1, "prompt": "First task"})
        submitted = self.session.execute("brains", first)
        self.assertEqual(submitted["status"], "known", submitted)
        self.wait_state(self.session, {"completed"})
        original = self.session.lookup(submitted["operation"])
        self.assertEqual(original["result"]["operation_state"], "completed")

        # Synchronous binds build real receipts without dispatching a thousand asynchronous turns.
        # Bind, open, submit, 1019 rebinds and open precede the 1024th operation.
        for generation in range(1, 1020):
            bound = self.bind(expected_generation=generation)
            self.assertEqual(bound["status"], "known", bound)
        base = {"member_id": self.member_id, "generation": 1020}
        opened = self.session.execute("brains", self.command("open", base))
        self.assertEqual(opened["status"], "known", opened)
        self.wait_state(self.session, {"ready"})
        self.backend.mode = "permission"
        pending = self.command("submit", {**base, "prompt": "Request a permission"})
        waiting = self.session.execute("brains", pending)
        self.assertEqual(waiting["status"], "known", waiting)
        self.wait_state(self.session, {"waiting_permission"})
        self.managers[-1].close()

        session = self.open_session()
        self.assertEqual(session.lookup(waiting["operation"])["result"]["operation_state"], "waiting_permission")
        response = self.command("respond", {**base, "request_id": "permission-1",
            "response": {"option_id": "allow-once"}})
        accepted = session.execute("brains", response)
        self.assertEqual(accepted["status"], "known", accepted)
        self.wait_state(session, {"completed"})
        self.assertEqual(session.lookup(waiting["operation"])["result"]["operation_state"], "completed")

        self.backend.mode = "complete"
        later = session.execute("brains", self.command("submit", {**base, "prompt": "Next task"}))
        self.assertEqual(later["status"], "known", later)
        self.wait_state(session, {"completed"})
        self.assertEqual(session.lookup(submitted["operation"]), original)
        self.assertEqual(session.execute("brains", first), original)
        self.assertEqual(session.execute("brains", response)["result"]["operation_state"], "completed")
        changed = {**first, "arguments": {**first["arguments"], "prompt": "Different task"}}
        conflict = session.execute("brains", changed)
        self.assertEqual((conflict["status"], conflict["reason"]), ("rejected", "operation_conflict"))
        self.assertEqual([call[0] for call in self.backend.calls],
                         ["open", "submit", "open", "submit", "respond", "submit"])
