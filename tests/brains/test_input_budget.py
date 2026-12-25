"""Trusted request capacity through the public policy and Harness interfaces."""

from dataclasses import asdict, replace
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from reef.brains import (BackendCall, BrainConnection, ContextCompactionPolicy, CredentialBroker,
                         DeepSeekResponsesModel, InputBudgetPolicy, ModelRequestPolicy, ModelStepError,
                         ReefAgentBackend)
from reef.capabilities import Context, Session
from reef.capabilities.contracts import CommandSpec, Field
from tests.brains.test_harness import CounterAdapter, ScriptedModel, choose, final
from tests.brains.test_memory_context import GuardedModel, MemoryContext


class InputBudgetPolicyTests(unittest.TestCase):
    def test_response_budgets_have_separate_floors_and_ceilings(self):
        mib = 1024**2
        request = ModelRequestPolicy()
        for tokens, body, event, result in ((1, 2, 1, 1), (None, 4, 2, 2), (8192, 4, 2, 2),
                                            (16384, 8, 4, 4), (65536, 32, 8, 16), (10**8, 32, 8, 16)):
            with self.subTest(tokens=tokens):
                frozen = request.resolved(tokens)
                self.assertEqual(frozen.max_response_bytes, body * mib)
                self.assertEqual(frozen.max_event_bytes, event * mib)
                self.assertEqual(frozen.max_result_bytes, result * mib + 4096)
                self.assertEqual(frozen.resolved(4096), frozen)
        self.assertIsNone(request.max_response_bytes)
        for invalid in (False, 0, -1, 12.5, "8192"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                request.resolved(invalid)

    def test_explicit_overrides_affect_only_the_selected_layer_and_respect_the_body_boundary(self):
        policy = ModelRequestPolicy(max_response_bytes=10240, max_event_bytes=20480, max_result_bytes=30000)
        resolved = policy.resolved(8192)
        self.assertEqual(resolved.max_response_bytes, 10240)
        self.assertEqual(resolved.max_event_bytes, 10240)
        self.assertEqual(resolved.max_result_bytes, 30000)
        self.assertEqual(policy.max_event_bytes, 20480)
        self.assertEqual(replace(policy, max_response_bytes=None).resolved(8192).max_event_bytes, 20480)
        for field in ("max_response_bytes", "max_event_bytes", "max_result_bytes"):
            for size in (False, 0, 1023, 1024.5):
                with self.subTest(field=field, size=size), self.assertRaises(ValueError):
                    ModelRequestPolicy(**{field: size})

    def test_explicit_ascii_estimate_keeps_byte_limit_and_non_ascii_cost(self):
        from reef.brains._impl import input_budget
        policy = InputBudgetPolicy(4096, 256)
        explicit = replace(policy, ascii_bytes_per_token=4)
        items = [{"role": "user", "content": "word " * 1000}]
        original = input_budget.measure(items, [], policy)
        estimate = input_budget.measure(items, [], explicit)
        self.assertEqual(original["request_bytes"], estimate["request_bytes"])
        self.assertFalse(input_budget.fits(items, [], policy, 10000))
        self.assertTrue(input_budget.fits(items, [], explicit, 10000))
        self.assertFalse(input_budget.fits(items, [], explicit, 1024))
        items[0]["content"] += "字" * 80
        self.assertEqual(input_budget.measure(items, [], explicit)["input_tokens"], estimate["input_tokens"] + 240)
        for invalid in (0, True, 1.5, 5):
            with self.assertRaises(ValueError):
                replace(policy, ascii_bytes_per_token=invalid)

    def test_output_reservation_and_input_cap_share_one_window(self):
        policy = InputBudgetPolicy(context_window_tokens=10000, response_allowance_tokens=2000)
        self.assertEqual(policy.usable_tokens, 8000)
        capped = InputBudgetPolicy(context_window_tokens=10000, response_allowance_tokens=2000,
                                   max_input_tokens=5000)
        self.assertEqual(capped.usable_tokens, 5000)
        already_reserved = InputBudgetPolicy(context_window_tokens=10000,
            response_allowance_tokens=2000, max_input_tokens=8000)
        self.assertEqual(already_reserved.usable_tokens, 8000)


class SelectedMemory(MemoryContext):
    def __init__(self, entries):
        super().__init__()
        self.entries = entries

    def prepare(self, call, session):
        prepared = super().prepare(call, session)
        prepared["items"] = [{"role": "user", "content": content} for _, content in self.entries]
        prepared["manifest"]["selection"] = [{"record_id": str(index), "revision": 1,
            "mode": "exact", "requirement": requirement, "dependencies": ["record:%d@1" % index]}
            for index, (requirement, _) in enumerate(self.entries)]
        prepared["manifest"]["eligible_dependencies"] = ["record:%d@1" % index
            for index in range(len(self.entries))]
        return prepared

    def dependencies(self, call, session, binding, arguments, outcome):
        return ["record:0@1"]


class InputBudgetHarnessTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-input-budget-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "harness"
        ReefAgentBackend.provision(self.root)
        context = Context("operator", "input-budget", str(uuid4()))
        self.session = Session(Context("member", context.scope, context.guest_boot), [],
                               authorize=lambda *args: True)
        connection = BrainConnection("fixture", 1, "fixture", "none", None,
            "reef_agent", "1", "reef_loop", "local", model="fixture-model",
            capabilities=("resume", "interrupt", "usage"))
        self.call = BackendCall(connection, "member", 1, "session", "a" * 32, "a" * 32,
                                context=context)
        self.policy = InputBudgetPolicy(context_window_tokens=2048, response_allowance_tokens=256,
                                       protocol_overhead_tokens=64)

    def backend(self, model, memory, **options):
        return ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session,
                                memory_context=memory, input_budget=self.policy, **options)

    def submit(self, backend):
        return backend.submit(self.call, "Finish the original task.", lambda event: None, lambda *args: True)

    def test_standalone_harness_uses_the_trusted_output_allowance_without_enabling_retries(self):
        self.policy = InputBudgetPolicy(context_window_tokens=65536, response_allowance_tokens=32768)
        model = GuardedModel(final("Completed."))
        backend = self.backend(model, SelectedMemory([]))
        self.assertEqual(self.submit(backend).state, "completed")
        request, = model.requests
        self.assertEqual(request["max_output_tokens"], 32768)
        self.assertEqual(request["max_response_bytes"], 16 * 1024**2)
        self.assertNotIn("attempt", request)

    def test_injected_adapter_method_is_not_an_output_allowance(self):
        self.policy = None
        model = GuardedModel(final("Completed."))
        model.max_output_tokens = lambda name: 100
        backend = self.backend(model, SelectedMemory([]), request_policy=ModelRequestPolicy())
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(model.requests[0]["max_response_bytes"], 4 * 1024**2)

    def test_saved_limits_precede_dispatch_and_survive_a_hold_until_the_next_turn(self):
        observed = []

        def observe(request):
            policy = request["attempt"].policy
            saved = backend.inspect(self.call)
            observed.append((saved["phase"], saved["settings"]["request_policy"] == asdict(policy),
                             request["max_output_tokens"], policy.max_response_bytes))
            if len(observed) == 1:
                raise ModelStepError("model_rate_limited", delivery="response_received")
            return final("Finished.")

        model = ScriptedModel(observe, observe, observe)
        self.policy = InputBudgetPolicy(131072, 8192)
        backend = self.backend(model, None, request_policy=ModelRequestPolicy())
        self.assertEqual(self.submit(backend).state, "held")
        self.policy = InputBudgetPolicy(131072, 65536)
        backend = self.backend(model, None, request_policy=ModelRequestPolicy())
        resumed = backend.resume(self.call, lambda event: None, lambda *args: True)
        self.assertEqual(resumed.state, "completed")
        self.call = replace(self.call, operation_id="b" * 32, turn_id="b" * 32)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(observed, [("model_pending", True, 8192, 4 * 1024**2)] * 2 +
                                   [("model_pending", True, 65536, 32 * 1024**2)])

    def test_optional_selection_order_preserves_required_memory_and_later_small_entry(self):
        entries = [("optional", "First optional: " + "a" * 900),
                   ("required", "Required: " + "r" * 300),
                   ("optional", "Second optional: " + "b" * 900),
                   ("optional", "Small optional.")]
        memory = SelectedMemory(entries)
        model = GuardedModel(final("Completed with admitted memory."))
        backend = self.backend(model, memory)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(model.requests[0]["input_items"], [
            {"role": "user", "content": entries[0][1]},
            {"role": "user", "content": entries[1][1]},
            {"role": "user", "content": entries[3][1]},
            {"role": "user", "content": "Finish the original task."}])
        self.assertEqual(model.requests[0]["max_output_tokens"], 256)
        self.assertEqual(memory.entries, entries)
        self.assertEqual(len(backend.inspect(self.call)["memory"]["manifest"]["selection"]), 4)

    def test_required_byte_overflow_is_durable_and_repair_keeps_original_request(self):
        self.policy = InputBudgetPolicy(context_window_tokens=32768, response_allowance_tokens=256)
        memory = SelectedMemory([("required", "Required body: " + "r" * 2000)])
        model = GuardedModel(final("Finished after explicit repair."))
        backend = self.backend(model, memory, execution_limits={"max_context_bytes": 1024})
        result = self.submit(backend)
        self.assertEqual((result.state, result.reason), ("held", "required_memory_overflow"))
        original = backend.inspect(self.call)
        self.assertEqual(original["model_steps"], 0)
        self.assertEqual(model.attempts, 0)
        memory.entries = [("optional", memory.entries[0][1])]
        restarted = self.backend(model, memory, execution_limits={"max_context_bytes": 1024})
        result = restarted.resume(replace(self.call, operation_id="b" * 32),
                                  lambda event: None, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertEqual(model.requests[0]["input_items"], [
            {"role": "user", "content": "Finish the original task."}])
        self.assertEqual(restarted.inspect(self.call)["created"], original["created"])

    def test_compaction_trigger_does_not_hold_required_input_within_real_capacity(self):
        memory = SelectedMemory([("required", "Required body: " + "r" * 1000)])
        model = GuardedModel(final("Completed without summarizing required memory."))
        compaction = ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=100, retained_history_tokens=1)
        backend = self.backend(model, memory, compaction_policy=compaction)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(model.requests[0]["input_items"][0]["content"], memory.entries[0][1])
        self.assertEqual(backend.inspect(self.call)["compactions"], [])

    def test_summary_batches_also_reserve_capacity_for_protocol_and_response(self):
        self.policy = InputBudgetPolicy(context_window_tokens=4500, response_allowance_tokens=256,
                                       protocol_overhead_tokens=64)
        adapter = CounterAdapter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        memory = SelectedMemory([("required", "Remember the verified task constraints.")])

        def observation(letter):
            def respond(request):
                result = choose("counter.add", {"amount": 1})(request)
                result["output"][0]["call_id"] = "call-" + letter
                result["output"].append(final(letter * 2000)["output"][0])
                return result
            return respond

        model = GuardedModel(observation("x"), observation("y"),
            final("First exchange completed."), final("Both exchanges completed."), final("Done."))
        compaction = ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=1200, retained_history_tokens=1)
        backend = self.backend(model, memory, compaction_policy=compaction)
        result = self.submit(backend)
        self.assertEqual((result.state, result.reason), ("completed", None))
        self.assertEqual(adapter.total, 2)
        self.assertEqual(len(adapter.dispatches), 2)
        self.assertEqual(len([request for request in model.requests if not request["tools"]]), 2)

    def test_system_request_tools_and_output_allowance_all_reduce_available_input(self):
        class DescribedCounter(CounterAdapter):
            commands = {"add": CommandSpec("Tool schema description: " + "t" * 800,
                                           {"amount": Field(int)}, mutating=True)}

        for index, (tools, output, expected) in enumerate((
                (False, 1000, "completed"), (True, 1000, "failed"), (False, 2100, "failed")), 1):
            with self.subTest(tools=tools, output=output):
                model = GuardedModel(final("Done."))
                session = Session(self.session.context,
                    [DescribedCounter(self.session.context)] if tools else [], authorize=lambda *args: True)
                policy = InputBudgetPolicy(context_window_tokens=4000, response_allowance_tokens=output,
                                          protocol_overhead_tokens=64)
                backend = ReefAgentBackend(self.root, model=model, sessions=lambda call: session,
                                           input_budget=policy)
                call = replace(self.call, generation=index, history=(
                    {"role": "developer", "content": "System requirements: " + "s" * 1000},))
                result = backend.submit(call, "Current request: " + "q" * 1000,
                                        lambda event: None, lambda *args: True)
                self.assertEqual(result.state, expected)
                self.assertEqual(len(model.requests), 1 if expected == "completed" else 0)

    def test_final_serialized_growth_holds_without_dispatch_or_charging_a_model_step(self):
        class CountingModel(DeepSeekResponsesModel):
            attempts = 0

            def step(self, **request):
                self.attempts += 1
                return super().step(**request)

        self.call = replace(self.call, connection=replace(self.call.connection, model="deepseek-flash"))

        adapter = CounterAdapter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        self.policy = InputBudgetPolicy(context_window_tokens=10000, response_allowance_tokens=256)
        memory = SelectedMemory([("required", "Required body: " + "r" * 600)])
        sent = []
        model = CountingModel(CredentialBroker(), transport=lambda *args, **kwargs: sent.append(True))
        backend = self.backend(model, memory, execution_limits={"max_context_bytes": 1024})
        result = self.submit(backend)
        self.assertEqual((result.state, result.reason), ("held", "required_memory_overflow"))
        self.assertEqual(model.attempts, 1)
        self.assertEqual(sent, [])
        journal = backend.inspect(self.call)
        self.assertEqual(journal["model_steps"], 0)
        self.assertEqual(journal["steps"][0]["phase"], "not_sent")

    def test_serialized_growth_reselects_optional_memory_before_holding_required_input(self):
        self.call = replace(self.call, connection=replace(self.call.connection, model="deepseek-flash"))
        self.session = Session(self.session.context, [CounterAdapter(self.session.context)],
                               authorize=lambda *args: True)
        self.policy = InputBudgetPolicy(context_window_tokens=10000, response_allowance_tokens=256)
        memory = SelectedMemory([("required", "Required."), ("optional", "x" * 600)])
        model = DeepSeekResponsesModel(CredentialBroker(), transport=lambda *args, **kwargs: self.fail("No credential"))
        backend = self.backend(model, memory, execution_limits={"max_context_bytes": 1024})
        result = self.submit(backend)
        # The smaller request reaches credential admission. No model effect was
        # sent, and the optional record remains in the member's full selection.
        self.assertEqual((result.state, result.reason), ("auth_required", "credential_required"))
        journal = backend.inspect(self.call)
        self.assertEqual(journal["model_steps"], 0)
        self.assertEqual(len(journal["memory"]["manifest"]["selection"]), 2)
        self.assertEqual([segment["items"][0]["content"] for segment in journal["context_segments"]
                          if segment["kind"] == "memory"], ["Required."])
        self.assertEqual(len(journal["steps"]), 2)

    def test_optional_reselection_completes_one_actual_provider_request(self):
        self.run_reselection(execution_limits={"max_context_bytes": 1024})

    def test_adapter_request_limit_allows_unsent_optional_repacking(self):
        self.policy = None
        self.run_reselection(request_policy=ModelRequestPolicy(max_request_bytes=1024))

    def run_reselection(self, **options):
        self.session = Session(self.session.context, [CounterAdapter(self.session.context)],
                               authorize=lambda *args: True)
        self.policy = InputBudgetPolicy(context_window_tokens=10000, response_allowance_tokens=256)
        memory = SelectedMemory([("required", "Required."), ("optional", "x" * 600)])
        connection = replace(self.call.connection, auth_method="api_credentials", credential_ref="key",
                             location="remote", model="deepseek-flash")
        self.call = replace(self.call, connection=connection)
        broker = CredentialBroker()
        broker.register_api("key", lambda: "synthetic-key")
        sent = []

        def transport(endpoint, body, headers, settings, guard, arguments, **options):
            self.assertTrue(guard("model_request", arguments))
            self.assertLessEqual(len(body), 1024)
            payload = json.loads(body)
            sent.append(payload)
            response = {"id": "optional-response", "status": "completed", **final("Done.")}
            return 200, ("data: " + json.dumps({"type": "response.completed", "response": response})
                         + "\n\n").encode()

        model = DeepSeekResponsesModel(broker, credential_ref="key", transport=transport)
        backend = self.backend(model, memory, **options)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["input"], [{"role": "user", "content": "Required."},
            {"role": "user", "content": "Finish the original task."}])
        journal = backend.inspect(self.call)
        self.assertEqual(journal["model_steps"], 1)
        self.assertEqual(len(journal["steps"]), 2)
        self.assertEqual(journal["steps"][0]["phase"], "not_sent")
        self.assertEqual(len(journal["memory"]["manifest"]["selection"]), 2)

    def test_serialized_summary_overhead_reduces_batch_without_repeating_effects(self):
        self.policy = InputBudgetPolicy(context_window_tokens=10000, response_allowance_tokens=256)
        adapter = CounterAdapter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        self.call = replace(self.call, connection=replace(self.call.connection,
            auth_method="api_credentials", credential_ref="key", location="remote", model="deepseek-flash"))
        broker = CredentialBroker()
        broker.register_api("key", lambda: "synthetic-key")
        sent = []

        def transport(endpoint, body, headers, settings, guard, arguments, **options):
            self.assertTrue(guard("model_request", arguments))
            self.assertLessEqual(len(body), 4500)
            payload = json.loads(body)
            sent.append(payload)
            inference_count = sum(bool(request.get("tools")) for request in sent)
            if payload.get("tools") and inference_count <= 2:
                result = choose("counter.add", {"amount": 1}, call_id="call-%d" % inference_count)(
                    {"tools": payload["tools"]})
                result["output"].append(final("x" * 1200)["output"][0])
            else:
                result = final("Complete.")
            response = {"id": "summary-response", "status": "completed", **result}
            return 200, ("data: " + json.dumps({"type": "response.completed", "response": response})
                         + "\n\n").encode()

        memory = SelectedMemory([("required", "Required.")])
        model = DeepSeekResponsesModel(broker, credential_ref="key", transport=transport)
        backend = self.backend(model, memory, execution_limits={"max_context_bytes": 4500},
            compaction_policy=ContextCompactionPolicy(10000, auto_compact_token_limit=800, retained_history_tokens=1))
        result = self.submit(backend)
        self.assertEqual((result.state, result.reason), ("completed", None))
        self.assertEqual(sum(not request.get("tools") for request in sent), 2)
        self.assertEqual(len(adapter.dispatches), 2)
        self.assertEqual(adapter.total, 2)
        journal = backend.inspect(self.call)
        self.assertEqual(journal["model_steps"], len(sent))
        self.assertEqual(sum(step["phase"] == "not_sent" for step in journal["steps"]), 1)

    def test_fitting_summary_above_compaction_trigger_is_installed_once(self):
        self.policy = InputBudgetPolicy(context_window_tokens=10000, response_allowance_tokens=256)
        adapter = CounterAdapter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        memory = SelectedMemory([("required", "Required body: " + "r" * 1000)])

        def observe(request):
            result = choose("counter.add", {"amount": 1})(request)
            result["output"].append(final("History: " + "h" * 4000)["output"][0])
            return result

        model = GuardedModel(observe, final("Verified summary: " + "s" * 600), final("Done."))
        compaction = ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=450, retained_history_tokens=1)
        backend = self.backend(model, memory, compaction_policy=compaction)
        result = self.submit(backend)
        self.assertEqual((result.state, result.reason), ("completed", None))
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(model.requests[-1]["input_items"][0]["content"], memory.entries[0][1])
        self.assertEqual(len(backend.inspect(self.call)["compactions"]), 1)

    def test_required_memory_above_trigger_stays_raw_while_oversize_history_compacts(self):
        self.policy = InputBudgetPolicy(context_window_tokens=6500, response_allowance_tokens=256)
        adapter = CounterAdapter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        memory = SelectedMemory([("required", "Required body: " + "r" * 2000)])

        def observe(request):
            result = choose("counter.add", {"amount": 1})(request)
            result["output"].append(final("History: " + "h" * 4000)["output"][0])
            return result

        model = GuardedModel(observe, final("One operation completed."), final("Done."))
        compaction = ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=100, retained_history_tokens=1)
        backend = self.backend(model, memory, compaction_policy=compaction)
        result = self.submit(backend)
        self.assertEqual((result.state, result.reason), ("completed", None))
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(model.requests[1]["tools"], [])
        self.assertEqual(model.requests[-1]["input_items"][0],
                         {"role": "user", "content": memory.entries[0][1]})
        self.assertNotIn("h" * 4000, repr(model.requests[-1]["input_items"]))
        self.assertEqual(adapter.total, 1)
        self.assertEqual(len(adapter.dispatches), 1)

    def test_history_retention_target_cannot_block_required_memory_that_fits_with_summary(self):
        self.policy = InputBudgetPolicy(context_window_tokens=4500, response_allowance_tokens=256)
        adapter = CounterAdapter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        memory = SelectedMemory([("required", "Required body: " + "r" * 3000)])

        def observe(request):
            result = choose("counter.add", {"amount": 1})(request)
            result["output"].append(final("History: " + "h" * 1200)["output"][0])
            return result

        model = GuardedModel(observe, final("One operation completed."), final("Done."))
        backend = self.backend(model, memory, compaction_policy=ContextCompactionPolicy(
            context_window_tokens=10000, auto_compact_token_limit=1200, retained_history_tokens=1000))
        result = self.submit(backend)
        self.assertEqual((result.state, result.reason), ("completed", None))
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(model.requests[-1]["input_items"][0],
                         {"role": "user", "content": memory.entries[0][1]})
        self.assertEqual(adapter.total, 1)


if __name__ == "__main__":
    unittest.main()
