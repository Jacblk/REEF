"""Memory disclosure boundaries through the public durable harness contract."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from reef.brains import (BackendCall, BrainConnection, ContextCompactionPolicy,
                         ModelStepError, ReefAgentBackend)
from reef.capabilities import Context, Session
from tests.brains.test_harness import CounterAdapter, choose, final


class MemoryContext:
    """One immutable synthetic record behind an explicit disclosure grant."""

    def __init__(self):
        self.allowed = True
        self.epoch = 1
        self.preparations = []
        self.checks = []
        self.item = {"role": "user", "content": "Selected memory fixture-note@1: the code is cedar."}

    def prepare(self, call, session):
        self.preparations.append(call)
        return {"items": [dict(self.item)], "manifest": {
            "version": 1, "profile_id": "synthetic-memory-profile",
            "member_id": call.member_id, "generation": call.generation,
            "recipient": call.connection.connection_id,
            "head": self.epoch,
            "record_id": "fixture-note", "revision": 1}}

    def check(self, call, session, payload, manifest):
        self.checks.append(json.loads(json.dumps({"payload": payload, "manifest": manifest})))
        return (self.allowed and session.context.principal == call.member_id
                and manifest["member_id"] == call.member_id
                and manifest["generation"] == call.generation
                and manifest["recipient"] == call.connection.connection_id
                and manifest["head"] == self.epoch
                and self.item in payload["input_items"])


class GuardedModel:
    """Record a simulated send only after the model transport's final guard."""

    def __init__(self, *steps):
        self.steps = list(steps)
        self.attempts = 0
        self.requests = []

    def step(self, **request):
        self.attempts += 1
        if request["guard"]("model_request", {"model": request["model"]}) is not True:
            raise ModelStepError("model_permission_revoked")
        self.requests.append(request)
        if not self.steps:
            raise AssertionError("Unexpected model request")
        selected = self.steps.pop(0)
        return selected(request) if callable(selected) else selected


class MemoryContextTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-memory-context-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "harness"
        ReefAgentBackend.provision(self.root)
        self.context = Context("operator", "synthetic-memory", str(uuid4()))
        self.member_context = Context("member", self.context.scope, self.context.guest_boot)
        self.session = Session(self.member_context, [], authorize=lambda *args: True)
        connection = BrainConnection("fixture", 1, "fixture", "none", None,
            "reef_agent", "1", "reef_loop", "local", model="fixture-model",
            capabilities=("resume", "interrupt", "usage"))
        self.call = BackendCall(connection, "member", 1, "session", "a" * 32, "a" * 32,
                                context=self.context)
        self.memory = MemoryContext()
        self.events = []

    def backend(self, model, **options):
        return ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session, **options)

    def submit(self, backend, call=None, prompt="Use the selected memory."):
        return backend.submit(call or self.call, prompt, self.events.append, lambda *args: True)

    def resume(self, backend):
        return backend.resume(replace(self.call, operation_id="b" * 32),
                              self.events.append, lambda *args: True)

    def test_prepared_memory_is_independent_of_prior_conversation_history(self):
        call = replace(self.call, history=({"role": "user", "content": "Unselected historical secret"},))
        model = GuardedModel(final("Read the selected record."))
        backend = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(backend, call).state, "completed")
        self.assertEqual(model.requests[0]["input_items"], [self.memory.item,
            {"role": "user", "content": "Use the selected memory."}])
        document = backend.inspect(call)
        self.assertEqual(document["memory"]["manifest"]["record_id"], "fixture-note")
        self.assertEqual(document["steps"][0]["memory_manifest"]["revision"], 1)
        self.assertNotIn("Unselected historical secret", json.dumps(document))

    def test_new_generation_cannot_reimport_memory_answer_without_policy(self):
        model = GuardedModel(final("The remembered code is cedar."), final("Unexpected disclosure"))
        backend = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(backend).state, "completed")
        original = backend.inspect(self.call)
        following = replace(self.call, generation=2, session_id="new-session",
            turn_id="c" * 32, operation_id="c" * 32,
            history=({"role": "assistant", "content": "The remembered code is cedar."},))
        restarted = self.backend(model)
        result = self.submit(restarted, following, "Continue the remembered work.")
        self.assertEqual(result.state, "failed")
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(restarted.inspect(self.call), original)

    def test_next_turn_cannot_reuse_completed_memory_context_without_policy(self):
        model = GuardedModel(final("The remembered code is cedar."), final("Unexpected disclosure"))
        backend = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(backend).state, "completed")
        following = replace(self.call, turn_id="c" * 32, operation_id="c" * 32)
        result = self.submit(self.backend(model), following, "Continue.")
        self.assertEqual(result.state, "failed")
        self.assertEqual(len(model.requests), 1)

    def test_durable_memory_marker_requires_policy_after_restart(self):
        model = GuardedModel(final("Unexpected disclosure"))

        def crash(event):
            if event == "turn_created":
                raise SystemExit("Injected exit after durable turn creation")

        backend = self.backend(model, memory_context=self.memory, checkpoint=crash)
        with self.assertRaises(SystemExit):
            self.submit(backend)
        original = backend.inspect(self.call)
        self.assertEqual(original["memory"]["version"], 1)
        restarted = self.backend(model)
        result = self.resume(restarted)
        self.assertEqual(result.state, "failed")
        self.assertEqual(model.requests, [])
        self.assertEqual(restarted.inspect(self.call)["memory"], original["memory"])

    def test_unknown_model_result_is_not_repeated_after_restart(self):
        def lost_response(request):
            raise ModelStepError("response_lost", uncertain=True)

        model = GuardedModel(lost_response)
        backend = self.backend(model, memory_context=self.memory)
        result = self.submit(backend)
        self.assertEqual(result.state, "unknown")
        original = backend.inspect(self.call)
        prepared = len(self.memory.preparations)
        result = self.resume(self.backend(model, memory_context=self.memory))
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(len(self.memory.preparations), prepared)
        self.assertEqual(backend.inspect(self.call)["memory"], original["memory"])

    def test_each_model_request_prepares_the_current_memory_policy(self):
        adapter = CounterAdapter(self.member_context)
        self.session = Session(self.member_context, [adapter], authorize=lambda *args: True)

        def rotate_policy(request):
            selected = choose("counter.add", {"amount": 7})(request)
            self.memory.epoch = 2
            return selected

        model = GuardedModel(rotate_policy, final("The operation is complete."))
        backend = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(len(model.requests), 2)
        self.assertEqual(adapter.total, 7)
        manifests = [step["memory_manifest"] for step in backend.inspect(self.call)["steps"]]
        self.assertEqual([manifest["head"] for manifest in manifests], [1, 2])

    def test_pending_tool_reconciles_before_missing_memory_policy_blocks_inference(self):
        adapter = CounterAdapter(self.member_context)
        adapter.uncertain = True
        self.session = Session(self.member_context, [adapter], authorize=lambda *args: True)
        model = GuardedModel(choose("counter.add", {"amount": 7}), final("Unexpected disclosure"))
        backend = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(backend).state, "unknown")
        operation = backend.inspect(self.call)["calls"][0]["operation_id"]
        restarted = self.backend(model)
        result = self.resume(restarted)
        self.assertEqual(result.state, "failed")
        self.assertEqual(adapter.dispatches, [operation])
        self.assertEqual(adapter.lookups, [operation])
        self.assertEqual(adapter.total, 7)
        self.assertEqual(len(model.requests), 1)
        recovered = restarted.inspect(self.call)["calls"][0]
        self.assertEqual(recovered["phase"], "complete")
        self.assertEqual(recovered["result"]["result"], {"total": 7})

    def test_unconfirmed_tool_remains_unknown_when_memory_policy_is_missing(self):
        adapter = CounterAdapter(self.member_context)
        self.session = Session(self.member_context, [adapter], authorize=lambda *args: True)
        model = GuardedModel(choose("counter.add", {"amount": 7}))

        def crash(event):
            if event == "tool_intent":
                raise SystemExit("Injected exit before uncertain tool dispatch")

        backend = self.backend(model, memory_context=self.memory, checkpoint=crash)
        with self.assertRaises(SystemExit):
            self.submit(backend)
        operation = backend.inspect(self.call)["calls"][0]["operation_id"]
        restarted = self.backend(model)
        self.assertEqual(self.resume(restarted).state, "unknown")
        self.assertEqual(adapter.dispatches, [])
        self.assertEqual(adapter.lookups, [operation])
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(restarted.inspect(self.call)["calls"][0]["phase"], "dispatched")

    def test_memory_context_rejects_unsupported_compaction_configuration(self):
        model = GuardedModel()
        with self.assertRaises(ValueError):
            self.backend(model, memory_context=self.memory,
                         compaction_policy=ContextCompactionPolicy(context_window_tokens=10000))
        self.assertEqual(self.memory.preparations, [])
        self.assertEqual(model.requests, [])

    def test_final_transport_guard_rechecks_disclosure_after_durable_intent(self):
        model = GuardedModel(final("Unexpected disclosure"))

        def revoke(event):
            if event == "model_intent":
                self.memory.allowed = False

        backend = self.backend(model, memory_context=self.memory, checkpoint=revoke)
        result = self.submit(backend)
        self.assertEqual(result.state, "failed")
        self.assertEqual(model.attempts, 1)
        self.assertEqual(model.requests, [])
        self.assertGreaterEqual(len(self.memory.checks), 2)
        self.assertEqual(self.memory.checks[-1]["payload"]["input_items"],
                         [self.memory.item, {"role": "user", "content": "Use the selected memory."}])
        self.assertEqual(backend.inspect(self.call)["memory"]["manifest"]["recipient"], "fixture")


if __name__ == "__main__":
    unittest.main()
