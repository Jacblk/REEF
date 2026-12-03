"""Memory lineage through actual durable summary requests and recovery."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from reef.brains import BackendCall, BrainConnection, ContextCompactionPolicy, ModelStepError, ReefAgentBackend
from reef.capabilities import Context, Session
from tests.brains.test_harness import CounterAdapter, choose, final
from tests.brains.test_memory_context import GuardedModel, MemoryContext


class MemoryCompactionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-memory-compaction-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "harness"
        ReefAgentBackend.provision(self.root)
        operator = Context("operator", "synthetic-memory", str(uuid4()))
        member = Context("member", operator.scope, operator.guest_boot)
        self.counter = CounterAdapter(member)
        self.session = Session(member, [self.counter], authorize=lambda *args: True)
        connection = BrainConnection("fixture", 1, "fixture", "none", None,
            "reef_agent", "1", "reef_loop", "local", model="fixture-model",
            capabilities=("resume", "interrupt", "usage"))
        self.call = BackendCall(connection, "member", 1, "session", "a" * 32, "a" * 32, context=operator)
        self.memory = MemoryContext()
        self.policy = ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=4000, retained_history_tokens=1000)

    def backend(self, model, checkpoint=None):
        return ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session,
            memory_context=self.memory, compaction_policy=self.policy, checkpoint=checkpoint)

    @staticmethod
    def large_observation(request):
        result = choose("counter.add", {"amount": 7})(request)
        result["output"].append(final("Cedar-derived observation: " + "x" * 18000)["output"][0])
        result["usage"] = {"input_tokens": 20, "output_tokens": 4500}
        return result

    def submit(self, backend, call=None):
        return backend.submit(call or self.call, "Finish the authorized task.", lambda event: None, lambda *args: True)

    def test_required_memory_is_exact_and_summary_lineage_is_not_model_reported(self):
        model = GuardedModel(self.large_observation, final("Summary claims it has no dependencies."), final("Finished."))
        backend = self.backend(model)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(model.requests[1]["tools"], [])
        self.assertIn(self.memory.item, model.requests[-1]["input_items"])
        self.assertEqual(self.counter.total, 7)
        journal = backend.inspect(self.call)
        summary = next(part for part in journal["context_segments"] if part["kind"] == "summary")
        self.assertIn("record:fixture-note@1", summary["dependencies"])
        self.assertIn("current:fixture-note@1", summary["dependencies"])
        self.assertIn("x" * 18000, json.dumps(journal["compactions"][0]["source_context"]))
        purposes = {check["manifest"]["purpose"] for check in self.memory.checks}
        self.assertEqual(purposes, {"inference", "compaction", "summary_install"})

    def test_withdrawal_at_each_summary_checkpoint_rebuilds_without_old_content(self):
        for index, stage in enumerate(("compaction_planned", "compaction_response_saved", "compaction_applied"), 1):
            with self.subTest(stage=stage):
                self.memory = MemoryContext()
                call = replace(self.call, generation=index, turn_id=str(index) * 32, operation_id=str(index) * 32)

                def withdraw(event):
                    if event == stage:
                        self.memory.withdrawn = True
                        self.memory.epoch = 2

                responses = [self.large_observation]
                if stage != "compaction_planned":
                    responses.append(final("Cedar-derived saved summary."))
                responses.append(final("Continue using only current facts."))
                model = GuardedModel(*responses)
                backend = self.backend(model, withdraw)
                self.assertEqual(self.submit(backend, call).state, "completed")
                payload = json.dumps(model.requests[-1]["input_items"]).lower()
                self.assertNotIn("cedar", payload)
                self.assertNotIn("x" * 18000, payload)
                self.assertIn("original_operation_status", payload)
                journal = backend.inspect(call)
                self.assertIn("Cedar-derived observation", json.dumps(journal))
                self.assertEqual(journal["calls"][0]["phase"], "complete")
                if stage != "compaction_applied":
                    self.assertEqual(journal["compactions"][0]["state"], "invalidated")
        self.assertEqual(self.counter.total, 21)
        self.assertEqual(len(self.counter.dispatches), 3)

    def test_saved_summary_is_revalidated_after_process_restart(self):
        def crash(event):
            if event == "compaction_response_saved":
                raise SystemExit("Crash with a durable summary awaiting installation")

        model = GuardedModel(self.large_observation, final("Cedar-derived saved summary."), final("Continue safely."))
        backend = self.backend(model, crash)
        with self.assertRaises(SystemExit):
            self.submit(backend)
        self.memory.withdrawn = True
        self.memory.epoch = 2
        restarted = self.backend(model)
        result = restarted.resume(self.call, lambda event: None, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(len(self.counter.dispatches), 1)
        self.assertNotIn("cedar", json.dumps(model.requests[-1]["input_items"]).lower())
        self.assertEqual(restarted.inspect(self.call)["compactions"][0]["state"], "invalidated")

    def test_summary_transport_rechecks_disclosure_after_durable_intent(self):
        def revoke(event):
            if event == "compaction_intent":
                self.memory.allowed = False

        model = GuardedModel(self.large_observation, final("Must not be sent."))
        backend = self.backend(model, revoke)
        self.assertEqual(self.submit(backend).state, "failed")
        self.assertEqual(model.attempts, 2)
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(self.memory.checks[-1]["manifest"]["purpose"], "compaction")

    def test_unknown_summary_is_not_repeated_or_replaced_after_withdrawal(self):
        def lost(request):
            raise ModelStepError("summary_response_lost", uncertain=True)

        model = GuardedModel(self.large_observation, lost)
        backend = self.backend(model)
        self.assertEqual(self.submit(backend).state, "unknown")
        original = backend.inspect(self.call)
        self.memory.withdrawn = True
        self.memory.epoch = 2
        restarted = self.backend(model)
        self.assertEqual(restarted.resume(self.call, lambda event: None, lambda *args: True).state, "unknown")
        self.assertEqual(len(model.requests), 2)
        self.assertEqual(len(self.counter.dispatches), 1)
        self.assertEqual(restarted.inspect(self.call)["compactions"], original["compactions"])


if __name__ == "__main__":
    unittest.main()
