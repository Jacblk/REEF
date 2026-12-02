"""Exercise bounded wake-up registration through the public capability session."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from reef.capabilities import Context, Session
from experiments.task_lifecycle.wakeup import WakeupAdapter
from experiments.legacy.g4_cognition.trial_windows import WindowStore


RUN = "a" * 32
BOOT = "11111111-1111-4111-8111-111111111111"
GUEST = "22222222-2222-4222-8222-222222222222"
OPERATION = "b" * 32


class WakeupIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-capability-wakeup-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.folder.chmod(0o700)
        self.clock = self.enterContext(patch(
            "experiments.legacy.g4_cognition.trial_windows.time.monotonic_ns", return_value=1_000_000_000))
        self.enterContext(patch("experiments.legacy.g4_cognition.trial_windows.live_boot", return_value=BOOT))
        self.ledger = WindowStore.create(self.folder, RUN, BOOT)
        self.context = Context("B", f"{RUN}:{BOOT}", GUEST)
        self.session = self.make_session()

    def make_session(self, context=None, ledger=None):
        context = context or self.context
        return Session(context, [WakeupAdapter(context, ledger or self.ledger)],
                       authorize=lambda ctx, capability, action, args, operation_id: True)

    def register(self, session=None, operation_id=OPERATION, **changes):
        arguments = {"delay_seconds": 5, "width_seconds": 10, "purpose": "visit-2"}
        arguments.update(changes)
        return (session or self.session).execute("wakeup", {
            "version": 1, "action": "register", "arguments": arguments,
            "operation_id": operation_id})

    def test_registered_opportunity_is_queryable_after_session_reconstruction(self):
        registered = self.register()
        self.assertEqual(registered["status"], "known")
        self.assertEqual(registered["result"]["state"], "pending")
        reopened = WindowStore(self.folder, RUN, BOOT)
        restored = self.make_session(ledger=reopened).lookup(registered["operation"])
        self.assertEqual(restored["status"], "known")
        self.assertEqual(restored["result"], registered["result"])

    def test_same_operation_from_a_new_guest_preserves_the_original_window(self):
        original = self.register()
        self.clock.return_value = 4_000_000_000
        next_guest = Context("B", self.context.scope, "33333333-3333-4333-8333-333333333333")
        retried = self.register(self.make_session(context=next_guest))
        self.assertEqual(retried["status"], "known")
        self.assertEqual(retried["result"], original["result"])
        self.assertEqual(retried["result"]["issued_guest"], GUEST)

    def test_changed_terms_under_the_original_operation_conflict(self):
        original = self.register()
        changed = self.register(width_seconds=11)
        self.assertEqual(changed["status"], "rejected")
        self.assertEqual(changed["reason"], "operation_conflict")
        self.assertEqual(self.session.lookup(original["operation"])["result"], original["result"])

    def test_expiry_is_a_read_only_view_and_does_not_rewrite_the_ledger(self):
        registered = self.register()
        before = self.ledger.path.read_bytes()
        self.clock.return_value = 16_000_000_000
        result = self.session.lookup(registered["operation"])
        self.assertEqual(result["status"], "known")
        self.assertEqual(result["result"]["state"], "expired")
        self.assertEqual(result["result"]["stored_state"], "pending")
        self.assertEqual(self.ledger.path.read_bytes(), before)
        self.assertEqual({path.name for path in self.folder.iterdir()}, {"windows.sqlite"})

    def test_unknown_operation_query_does_not_change_the_ledger(self):
        before = self.ledger.path.read_bytes()
        reference = {"principal": "B", "scope": self.context.scope, "capability": "wakeup",
                     "version": 1, "operation_id": OPERATION}
        result = self.session.lookup(reference)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "operation_not_found")
        self.assertEqual(self.ledger.path.read_bytes(), before)

    def test_claim_and_completion_keep_the_original_single_use_semantics(self):
        registered = self.register()
        self.clock.return_value = 6_000_000_000
        claimed = self.ledger.claim(OPERATION)
        self.assertEqual(claimed["state"], "claimed")
        self.assertIsNone(self.ledger.claim(OPERATION))
        completed = self.ledger.finish(OPERATION, claimed["unit"], "c" * 32, GUEST)
        self.assertEqual(completed["state"], "completed")
        looked_up = self.session.lookup(registered["operation"])
        self.assertEqual(looked_up["result"]["state"], "completed")
        self.assertEqual(self.register()["result"], looked_up["result"])
        self.assertIsNone(self.ledger.claim(OPERATION))

    def test_wrong_actor_run_or_boot_cannot_use_the_bound_ledger(self):
        for context in (Context("A", self.context.scope, GUEST),
                        Context("B", f"{'d' * 32}:{BOOT}", GUEST),
                        Context("B", f"{RUN}:44444444-4444-4444-8444-444444444444", GUEST)):
            with self.subTest(context=context), self.assertRaises(ValueError):
                self.make_session(context=context)
        registered = self.register()
        before = self.ledger.path.read_bytes()
        with patch("experiments.legacy.g4_cognition.trial_windows.live_boot",
                   return_value="44444444-4444-4444-8444-444444444444"):
            self.assertEqual(self.session.lookup(registered["operation"])["status"], "unknown")
        self.assertEqual(self.ledger.path.read_bytes(), before)

    def test_descriptor_and_execution_offer_no_claim_finish_or_launch(self):
        described = self.session.describe()
        self.assertEqual(set(described[0]["commands"]), {"register"})
        with patch("subprocess.Popen", side_effect=AssertionError("Unexpected process start")):
            registered = self.register()
            for action in ("claim", "finish", "launch"):
                result = self.session.execute("wakeup", {"version": 1, "action": action,
                    "arguments": {}, "operation_id": "d" * 32})
                self.assertEqual(result["status"], "rejected")
            self.assertEqual(self.session.lookup(registered["operation"])["result"]["state"], "pending")

    def test_invalid_terms_and_untrusted_guest_field_are_rejected_without_writes(self):
        before = self.ledger.path.read_bytes()
        for changes in ({"delay_seconds": 4}, {"delay_seconds": 601},
                        {"width_seconds": 4}, {"width_seconds": 181},
                        {"delay_seconds": True}, {"purpose": "arbitrary"},
                        {"guest_boot": GUEST}, {"principal": "B"}):
            with self.subTest(changes=changes):
                self.assertEqual(self.register(**changes)["status"], "rejected")
        self.assertEqual(self.ledger.path.read_bytes(), before)

    def test_two_bound_purposes_do_not_admit_another_opportunity(self):
        first = self.register()
        second = self.register(operation_id="c" * 32, purpose="visit-3")
        self.assertEqual(second["status"], "known")
        third = self.register(operation_id="d" * 32)
        self.assertNotEqual(third["status"], "known")
        self.assertEqual(self.session.lookup(third["operation"])["reason"], "operation_not_found")
        self.assertEqual(self.session.lookup(first["operation"])["result"], first["result"])
        self.assertEqual(self.session.lookup(second["operation"])["result"], second["result"])

    def test_postcommit_observer_failure_stays_unknown_until_original_lookup(self):
        def unavailable_observer(event, **fields):
            raise OSError("Observation destination unavailable after commit")

        ledger = WindowStore(self.folder, RUN, BOOT, log=unavailable_observer)
        result = self.register(self.make_session(ledger=ledger))
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["reason"], "registration_unconfirmed")
        recovered = self.make_session(ledger=WindowStore(self.folder, RUN, BOOT)).lookup(result["operation"])
        self.assertEqual(recovered["status"], "known")
        self.assertEqual(recovered["result"]["state"], "pending")
        self.assertEqual(recovered["result"]["issued_guest"], GUEST)


if __name__ == "__main__":
    unittest.main()
