"""Recoverable preparation holds preserve the original durable task."""

import unittest
from dataclasses import replace

from tests.brains import test_memory_context as fixtures
from tests.brains.test_harness import CounterAdapter, choose, final
from reef.capabilities import Session
from reef.brains import InputBudgetPolicy


class MemoryHoldTests(unittest.TestCase):
    setUp = fixtures.MemoryContextTests.setUp
    backend = fixtures.MemoryContextTests.backend
    submit = fixtures.MemoryContextTests.submit
    resume = fixtures.MemoryContextTests.resume

    def test_disclosure_hold_requires_explicit_resume_and_preserves_task(self):
        self.memory.allowed = False
        model = fixtures.GuardedModel(final("Continue the original task."))
        backend = self.backend(model, memory_context=self.memory)
        result = self.submit(backend)
        self.assertEqual((result.state, result.reason), ("held", "memory_disclosure_denied"))
        held = backend.inspect(self.call)
        self.assertEqual((held["model_steps"], held["tool_calls"]), (0, 0))
        self.memory.allowed = True
        reopened = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(reopened).state, "held")
        self.assertEqual(model.requests, [])
        self.assertEqual(self.resume(reopened).state, "completed")
        finished = reopened.inspect(self.call)
        self.assertEqual(finished["created"], held["created"])
        self.assertEqual(finished["prompt_hash"], held["prompt_hash"])
        self.assertIn({"role": "user", "content": "Use the selected memory."}, model.requests[0]["input_items"])

    def test_interrupt_survives_restart_and_cannot_revive_held_turn(self):
        self.memory.allowed = False
        model = fixtures.GuardedModel(final("Resume after maintenance."))
        backend = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(backend).state, "held")
        interrupted = backend.interrupt(replace(self.call, operation_id="c" * 32),
                                        self.events.append, lambda *args: True)
        self.assertEqual(interrupted.state, "cancelled")
        self.memory.allowed = True
        reopened = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(reopened).state, "cancelled")
        self.assertEqual(model.requests, [])
        self.assertEqual(self.resume(reopened).state, "cancelled")
        self.assertFalse(reopened.repair(replace(self.call, operation_id="d" * 32),
                                         self.call.connection, guard=lambda *args: True))
        later = replace(self.call, operation_id="e" * 32, turn_id="e" * 32)
        self.assertEqual(reopened.submit(later, "Start independently authorized work.",
                                        self.events.append, lambda *args: True).state, "completed")

    def test_unresolved_tool_stays_unknown_before_a_disclosure_hold(self):
        adapter = CounterAdapter(self.member_context)
        self.session = Session(self.member_context, [adapter], authorize=lambda *args: True)
        model = fixtures.GuardedModel(choose("counter.add", {"amount": 7}))

        def stop_before_effect(event):
            if event == "tool_intent":
                raise SystemExit("No evidence establishes whether the original effect happened")

        backend = self.backend(model, memory_context=self.memory, checkpoint=stop_before_effect)
        with self.assertRaises(SystemExit):
            self.submit(backend)
        operation = backend.inspect(self.call)["calls"][0]["operation_id"]
        self.memory.allowed = False
        result = self.resume(self.backend(model, memory_context=self.memory))
        self.assertEqual((result.state, result.reason), ("unknown", "tool_outcome_unknown"))
        self.assertEqual(adapter.lookups, [operation])
        self.assertEqual(adapter.dispatches, [])
        self.assertEqual(len(model.requests), 1)

    def test_pre_budget_journal_needs_explicit_capacity_repair_before_resume(self):
        self.memory.allowed = False
        model = fixtures.GuardedModel(final("Continue under the admitted capacity."))
        legacy = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(legacy).state, "held")
        self.memory.allowed = True
        current = self.backend(model, memory_context=self.memory,
                               input_budget=InputBudgetPolicy(4096, 256))
        result = self.resume(current)
        self.assertEqual((result.state, result.reason), ("held", "input_budget_unavailable"))
        self.assertEqual(model.requests, [])
        repaired = current.repair(replace(self.call, operation_id="d" * 32),
                                  self.call.connection, guard=lambda *args: True)
        self.assertTrue(repaired)
        self.assertEqual(self.resume(current).state, "completed")
        self.assertEqual(model.requests[-1]["max_output_tokens"], 256)


if __name__ == "__main__":
    unittest.main()
