"""Run the matched schedule with a virtual monotonic clock and no external I/O."""

from concurrent.futures import ThreadPoolExecutor
import unittest
from uuid import uuid4

from reef.brains import CredentialBroker, DeepSeekResponsesModel, ModelStepError
from tools.stage2_control import PilotGate


class PilotGateTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.profiles = [(uuid4().hex, {seat: uuid4().hex for seat in seats})
                         for seats in ("A", "AB", "B")]
        self.gate = PilotGate(self.profiles, clock=lambda: self.now)
        self.profile, seats = self.profiles[0]
        self.member = seats["A"]

    def test_three_sessions_have_distinct_windows_and_exact_cutoffs(self):
        for (profile, seats), offset in zip(self.profiles, (0, 8100, 16200), strict=True):
            self.now = offset * 10**9
            self.assertTrue(self.gate.open(profile))
            self.assertFalse(self.gate.open(profile))
            member = next(iter(seats.values()))
            self.assertFalse(self.gate.admit(profile, uuid4().hex, "model", uuid4().hex))
            for rnd, second in enumerate((900, 4500), 1):
                self.now = (offset + second) * 10**9
                for seat, owner in seats.items():
                    case = seat + str(rnd)
                    offer = uuid4().hex
                    self.assertTrue(self.gate.offer(profile, owner, case, offer))
                    self.assertTrue(self.gate.settle(offer, "known"))
                    self.assertFalse(self.gate.offer(profile, owner, case, uuid4().hex))
            self.now = (offset + 7080) * 10**9 - 1
            operation = uuid4().hex
            self.assertTrue(self.gate.admit(profile, member, "tool", operation))
            self.now += 1
            for kind in ("model", "tool", "compaction"):
                self.assertFalse(self.gate.admit(profile, member, kind, uuid4().hex))
            self.assertTrue(self.gate.settle(operation, "known"))
            self.assertTrue(self.gate.can_submit(profile, member))
            self.assertFalse(self.gate.freeze(profile))
            self.now = (offset + 7200) * 10**9
            self.assertFalse(self.gate.can_submit(profile, member))
            self.assertTrue(self.gate.freeze(profile))
            self.assertFalse(self.gate.freeze(profile))
            self.assertTrue(self.gate.release(profile))

    def test_rejected_offer_and_missing_receipt_cannot_release_next_profile(self):
        for outcome in ("rejected", None):
            self.now = 0
            gate = PilotGate(self.profiles, clock=lambda: self.now)
            self.assertTrue(gate.open(self.profile))
            for case, when in (("A1", 900), ("A2", 4500)):
                self.now = when * 10**9
                op = uuid4().hex
                self.assertTrue(gate.offer(self.profile, self.member, case, op))
                if case == "A1":
                    self.assertTrue(gate.settle(op, "known"))
                elif outcome:
                    self.assertTrue(gate.settle(op, outcome))
            self.now = 7200 * 10**9
            self.assertFalse(gate.freeze(self.profile))
            self.assertFalse(gate.release(self.profile))
            self.now = 8100 * 10**9
            self.assertFalse(gate.open(self.profiles[1][0]))

    def test_uncertainty_stops_admission_and_never_reopens_after_lookup(self):
        self.assertTrue(self.gate.open(self.profile))
        op = uuid4().hex
        self.assertTrue(self.gate.admit(self.profile, self.member, "model", op))
        self.assertTrue(self.gate.settle(op, "unknown"))
        self.assertFalse(self.gate.settle(uuid4().hex, "known"))
        self.assertFalse(self.gate.settle(op, "rejected"))
        self.assertTrue(self.gate.settle(op, "known"))
        self.assertFalse(self.gate.admit(self.profile, self.member, "model", uuid4().hex))
        self.now = 8100 * 10**9
        self.assertFalse(self.gate.open(self.profiles[1][0]))

    def test_late_settlement_remains_observable_but_cannot_validate_the_freeze(self):
        self.gate.open(self.profile)
        for case, when in (("A1", 900), ("A2", 4500)):
            self.now = when * 10**9
            op = uuid4().hex
            self.assertTrue(self.gate.offer(self.profile, self.member, case, op))
            self.gate.settle(op, "known")
        op = uuid4().hex
        self.assertTrue(self.gate.admit(self.profile, self.member, "tool", op))
        self.now = 7200 * 10**9
        self.assertTrue(self.gate.settle(op, "known"))
        self.assertFalse(self.gate.freeze(self.profile))

    def test_same_operation_has_only_one_admission_under_contention(self):
        self.assertTrue(self.gate.open(self.profile))
        op = uuid4().hex
        with ThreadPoolExecutor(max_workers=4) as pool:
            admitted = pool.map(lambda _: self.gate.admit(self.profile, self.member, "tool", op), range(20))
            self.assertEqual(sum(admitted), 1)
        self.gate.stop()
        self.assertTrue(self.gate.settle(op, "known"))
        self.assertFalse(self.gate.admit(self.profile, self.member, "tool", uuid4().hex))

    def test_slow_connection_setup_cannot_carry_permission_across_cutoff(self):
        self.assertTrue(self.gate.open(self.profile))
        self.now = 7080 * 10**9 - 1
        operation = uuid4().hex
        broker = CredentialBroker()
        broker.register_api("reef-core-deepseek-api-key", lambda: "fixture-only")
        sends = []
        checks = []

        def slow_transport(*args, **options):
            checks.append(self.gate.can_dispatch(self.profile, self.member))
            self.now += 1
            self.gate.model_handoff(self.profile, self.member, "model", operation)
            sends.append(operation)

        model = DeepSeekResponsesModel(broker, reasoning_effort="low", transport=slow_transport)
        with self.assertRaises(ModelStepError) as caught:
            model.step(model="deepseek-flash", input_items=[{"role": "user", "content": "Fixture"}],
                       tools=[], guard=lambda *args: True, timeout_seconds=90)
        self.assertEqual(checks, [True])
        self.assertEqual(sends, [])
        self.assertEqual(caught.exception.delivery, "not_sent")
        self.assertFalse(caught.exception.uncertain)
