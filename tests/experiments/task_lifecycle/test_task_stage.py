"""Coordinator ceilings and failure branches without starting a Habitat."""

import unittest

from experiments.task_lifecycle.task_stage import coordinate


class Adapter:
    def __init__(self, states=None):
        self.states = states or ["recoverable", "waiting", "completed"]
        self.starts, self.claims, self.completed, self.a_phases = [], [], [], []

    def a_worker(self, phase):
        self.a_phases.append(phase)
        return {"status": "known"}

    def visit(self, number, claim=None):
        self.starts.append((number, claim))
        state = self.states[number - 1]
        return {"state": state, "next_opportunity": str(number) * 32 if state in ("recoverable", "waiting") else None}

    def claim(self, operation):
        self.claims.append(operation)
        return {"operation": operation}

    def complete(self, claim):
        self.completed.append(claim)

    def verify_stopped(self):
        return None


class CoordinatorTests(unittest.TestCase):
    def test_positive_sequence_has_only_one_bootstrap_and_two_original_claims(self):
        adapter = Adapter()
        result = coordinate(adapter)
        self.assertEqual(result["state"], "completed")
        self.assertEqual([number for number, claim in adapter.starts], [1, 2, 3])
        self.assertEqual(adapter.starts[0], (1, None))
        self.assertEqual(adapter.claims, ["1" * 32, "2" * 32])
        self.assertEqual(len(adapter.completed), 2)
        self.assertEqual(adapter.a_phases, ["request", "acknowledge"])

    def test_decline_stops_without_creating_an_opportunity(self):
        adapter = Adapter(["declined"])
        self.assertEqual(coordinate(adapter)["state"], "declined")
        self.assertEqual(len(adapter.starts), 1)
        self.assertEqual(adapter.claims, [])

    def test_uncertain_acknowledgement_never_creates_a_fourth_start(self):
        adapter = Adapter(["recoverable", "waiting", "unknown"])
        result = coordinate(adapter)
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(len(adapter.starts), 3)

    def test_unresolved_claim_stops_without_launching_replacement(self):
        adapter = Adapter()
        adapter.claim = lambda operation: None
        result = coordinate(adapter)
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(len(adapter.starts), 1)


if __name__ == "__main__":
    unittest.main()
