"""Memory disclosure boundaries through the public durable harness contract."""

from dataclasses import replace
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from uuid import uuid4

from reef.brains import BackendCall, BrainConnection, ModelStepError, ReefAgentBackend
from reef.capabilities import Context, Session
from reef.capabilities.contracts import CommandSpec, Field, Outcome
from tests.brains.test_harness import CounterAdapter, choose, final


class MemoryContext:
    """One immutable synthetic record behind an explicit disclosure grant."""

    def __init__(self):
        self.allowed = True
        self.epoch = 1
        self.revision = 1
        self.withdrawn = False
        self.retained_dependencies = []
        self.preparations = []
        self.checks = []
        self.item = {"role": "user", "content": "Selected memory fixture-note@1: the code is cedar."}

    def prepare(self, call, session):
        self.preparations.append(call)
        record = "record:fixture-note@%d" % self.revision
        current = "current:fixture-note@%d" % self.revision
        dependencies = [record, current]
        return {"items": [] if self.withdrawn else [dict(self.item)], "manifest": {
            "version": 2, "profile_id": "synthetic-memory-profile",
            "member_id": call.member_id, "generation": call.generation,
            "recipient": call.connection.connection_id,
            "head": self.epoch,
            "records": [] if self.withdrawn else [{"record_id": "fixture-note", "revision": self.revision}],
            "selection": [] if self.withdrawn else [{"record_id": "fixture-note", "revision": self.revision,
                "mode": "current", "requirement": "required", "dependencies": dependencies}],
            "eligible_dependencies": [] if self.withdrawn else dependencies + self.retained_dependencies,
            "required_unavailable": []}}

    def dependencies(self, call, session, binding, arguments, outcome):
        return ["record:fixture-note@%d" % self.revision]

    def check(self, call, session, payload, manifest):
        self.checks.append(json.loads(json.dumps({"payload": payload, "manifest": manifest})))
        return (self.allowed and session.context.principal == call.member_id
                and manifest["member_id"] == call.member_id
                and manifest["generation"] == call.generation
                and manifest["recipient"] == call.connection.connection_id
                and manifest["head"] == self.epoch
                and set(manifest["dependencies"]) <= set(manifest["eligible_dependencies"]))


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
        self.assertEqual(document["memory"]["manifest"]["selection"][0]["record_id"], "fixture-note")
        self.assertEqual(document["steps"][0]["memory_manifest"]["selection"][0]["revision"], 1)
        self.assertNotIn("Unselected historical secret", json.dumps(document))

    def test_empty_memory_continuity_needs_a_matching_journal_not_unscoped_history(self):
        self.memory.continue_empty_history = lambda prepared: True
        self.memory.epoch, self.memory.withdrawn = 0, True
        call = replace(self.call, history=({"role": "assistant", "content": "Unverified chat"},))
        model = GuardedModel(final("Independent answer."))
        backend = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(backend, call).state, "completed")
        self.assertEqual(model.requests[0]["input_items"], [{"role": "user", "content": "Use the selected memory."}])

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
        self.assertEqual(original["memory"]["version"], 2)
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

    def test_current_revision_rebuilds_context_and_cancels_unsent_stale_tool(self):
        adapter = CounterAdapter(self.member_context)
        self.session = Session(self.member_context, [adapter], authorize=lambda *args: True)

        def adopt(event):
            if event == "model_saved" and self.memory.revision == 1:
                self.memory.revision = self.memory.epoch = 2
                self.memory.retained_dependencies = ["record:fixture-note@1"]
                self.memory.item = {"role": "user", "content": "Selected memory fixture-note@2: the code is maple."}

        model = GuardedModel(choose("counter.add", {"amount": 7}), final("Use maple."))
        backend = self.backend(model, memory_context=self.memory, checkpoint=adopt)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(adapter.dispatches, [])
        self.assertEqual(len(model.requests), 2)
        self.assertIn(self.memory.item, model.requests[-1]["input_items"])
        self.assertIn({"role": "user", "content": "Use the selected memory."}, model.requests[-1]["input_items"])
        self.assertNotIn("cedar", json.dumps(model.requests[-1]["input_items"]))
        self.assertFalse(any(item.get("type") == "function_call" for item in model.requests[-1]["input_items"]))
        self.assertIn("cedar", json.dumps(backend.inspect(self.call)))

    def test_recovered_effect_survives_withdrawal_without_reusing_its_observation(self):
        adapter = CounterAdapter(self.member_context)
        adapter.uncertain = True
        self.session = Session(self.member_context, [adapter], authorize=lambda *args: True)
        model = GuardedModel(choose("counter.add", {"amount": 7}), final("Continue with verified status."))
        backend = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(backend).state, "unknown")
        operation = backend.inspect(self.call)["calls"][0]["operation_id"]
        self.memory.withdrawn = True
        self.memory.epoch = 2
        restarted = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.resume(restarted).state, "completed")
        self.assertEqual(adapter.dispatches, [operation])
        self.assertEqual(adapter.lookups, [operation])
        sent = json.dumps(model.requests[-1]["input_items"])
        self.assertIn(operation, sent)
        self.assertIn("original_operation_status", sent)
        self.assertNotIn("cedar", sent)
        self.assertNotIn("function_call", sent)
        self.assertNotIn('"amount"', sent)
        self.assertEqual(restarted.inspect(self.call)["calls"][0]["result"]["result"], {"total": 7})

    def test_tool_observation_dependencies_cannot_be_erased_by_model_text(self):
        class ObservationMemory(MemoryContext):
            def dependencies(self, call, session, binding, arguments, outcome):
                return ["record:observation@1"]

        self.memory = ObservationMemory()
        self.memory.retained_dependencies = ["record:observation@1"]
        adapter = CounterAdapter(self.member_context)
        self.session = Session(self.member_context, [adapter], authorize=lambda *args: True)

        def withdraw_observation(event):
            if event == "tool_saved":
                self.memory.retained_dependencies = []
                self.memory.epoch = 2

        model = GuardedModel(choose("counter.add", {"amount": 7}), final("No stale observation."))
        backend = self.backend(model, memory_context=self.memory, checkpoint=withdraw_observation)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(adapter.total, 7)
        self.assertIn(self.memory.item, model.requests[-1]["input_items"])
        self.assertFalse(any(item.get("type") in {"function_call", "function_call_output"}
                             for item in model.requests[-1]["input_items"]))
        self.assertEqual(backend.inspect(self.call)["calls"][0]["observation_dependencies"], ["record:observation@1"])

    def test_unavailable_observation_removes_only_its_own_pair_when_lineage_is_current(self):
        class ScopedMemory(MemoryContext):
            def dependencies(self, call, session, binding, arguments, outcome):
                if arguments["amount"] == 7:
                    raise ValueError("Cannot classify this observation")
                return []

        class Independent(CounterAdapter):
            commands = {"read": CommandSpec("Read one value", {"amount": Field(int)})}

            def execute(self, action, arguments, operation_id):
                return Outcome("known", {"answer": "hidden-content" if arguments["amount"] == 7 else "safe-content"})

        for order in (("hidden", "safe"), ("safe", "hidden")):
            with self.subTest(order=order):
                self.call = replace(self.call, operation_id=uuid4().hex, original_operation_id=uuid4().hex)
                self.session = Session(self.member_context, [Independent(self.member_context)], authorize=lambda *a: True)

                def both(request):
                    return {"output": [choose("counter.read", {"amount": 7 if name == "hidden" else 2},
                                               name)(request)["output"][0] for name in order]}

                model = GuardedModel(both, final("Only safe content."))
                backend = self.backend(model, memory_context=ScopedMemory())
                self.assertEqual(self.submit(backend).state, "completed")
                items = model.requests[-1]["input_items"]
                self.assertEqual([(part["type"], part["call_id"]) for part in items if "call_id" in part],
                                 [("function_call", "safe"), ("function_call_output", "safe")])
                self.assertIn("safe-content", json.dumps(items))
                self.assertNotIn("hidden", json.dumps(items))

    def test_bad_arguments_do_not_suppress_a_valid_sibling_or_an_original_unknown(self):
        for order in ("bad-first", "bad-last"):
            for state in ("known", "unknown", "pending"):
                with self.subTest(order=order, state=state):
                    self.check_independent_results(order, state)

    def check_independent_results(self, order, state):
        dispatched = []

        class Guest(CounterAdapter):
            name = "workspace"
            commands = {"run": CommandSpec("Run", {"command": Field(list)}, mutating=True,
                                            effects=("member_guest_process_execution",))}

            def execute(self, action, arguments, operation_id):
                dispatched.append(operation_id)
                if state == "known":
                    self.operations[operation_id] = {"exit_code": 0}
                    return Outcome("known", self.operations[operation_id])
                return Outcome("unknown", reason="guest_command_pending" if state == "pending" else "ack_lost")

        self.call = replace(self.call, operation_id=uuid4().hex, original_operation_id=uuid4().hex)
        self.session = Session(self.member_context, [Guest(self.member_context)], authorize=lambda *args: True)

        def two_tools(request):
            valid = choose("workspace.run", {"command": ["echo"]}, "valid")(request)
            invalid = choose("workspace.run", {"command": ["字" * 5350]}, "invalid")(request)
            valid["output"].extend(invalid["output"])
            if order == "bad-first":
                valid["output"].reverse()
            return valid

        model = GuardedModel(two_tools, final("Report both observations."))
        backend = self.backend(model, memory_context=self.memory, guest_workspace=True)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(len(dispatched), 1)
        sent = model.requests[-1]["input_items"]
        pairs = {part["call_id"]: json.loads(part["output"]) for part in sent
                 if part.get("type") == "function_call_output"}
        self.assertEqual(set(pairs), {"valid", "invalid"})
        self.assertEqual(pairs["invalid"]["reason"], "tool_arguments_too_large")
        self.assertNotIn("字" * 100, json.dumps(sent, ensure_ascii=False))
        self.assertEqual(pairs["valid"]["operation"]["operation_id"], dispatched[0])
        if state == "pending":
            self.assertEqual(pairs["valid"]["reason"], "guest_command_pending")
            self.assertEqual(pairs["valid"]["result"]["stdout_path"], f".reef-run-{dispatched[0]}/stdout")
        elif state == "unknown":
            self.assertEqual(pairs["valid"]["reason"], "guest_operation_unconfirmed_do_not_retry")

    def test_multiple_tool_results_do_not_rewrite_model_output_or_archived_context(self):
        adapter = CounterAdapter(self.member_context)
        self.session = Session(self.member_context, [adapter], authorize=lambda *args: True)

        def two_tools(request):
            result = choose("counter.add", {"amount": 2}, "first")(request)
            result["output"].extend(choose("counter.add", {"amount": 3}, "second")(request)["output"])
            return result

        model = GuardedModel(two_tools, final("Both operations completed."))
        backend = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(adapter.total, 5)
        journal = backend.inspect(self.call)
        self.assertEqual([item["type"] for item in journal["steps"][0]["output"]],
                         ["function_call", "function_call"])
        first_snapshot = next(snapshot for snapshot in journal["context_archive"]
                              if any(segment["kind"] == "model" for segment in snapshot["segments"]))
        archived = [item for segment in first_snapshot["segments"] for item in segment["items"]
                    if item.get("type") == "function_call_output"]
        self.assertEqual([item["call_id"] for item in archived], ["first"])

    def test_memory_snapshots_reference_receipts_and_restore_original_input_after_restart(self):
        class Large(CounterAdapter):
            def execute(self, action, arguments, operation_id):
                self.dispatches.append(operation_id)
                self.operations[operation_id] = {"value": "private-" * 1000 + str(arguments["amount"])}
                return Outcome("known", self.operations[operation_id])

        adapter = Large(self.member_context)
        self.session = Session(self.member_context, [adapter], authorize=lambda *_: True)
        model = GuardedModel(choose("counter.add", {"amount": 1}, "first"),
                             choose("counter.add", {"amount": 2}, "second"), final("Done"))
        backend = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.submit(backend).state, "completed")
        reopened = self.backend(model, memory_context=self.memory)
        journal = reopened.inspect(self.call)
        self.assertEqual(len(adapter.dispatches), 2)
        for step, request in zip(journal["steps"], model.requests, strict=True):
            self.assertEqual(step["input_items"], request["input_items"])
        self.assertNotIn("receipt_hash", json.dumps(journal))
        with closing(sqlite3.connect(self.root / "harness.sqlite")) as db:
            live = db.execute("SELECT document FROM turns").fetchone()[0]
            records = db.execute("SELECT section,payload FROM turn_audit").fetchall()
        self.assertNotIn("private-" * 100, live)
        self.assertEqual([section for section, raw in records if "private-" * 100 in raw],
                         ["receipts", "receipts"])

    def test_final_transport_guard_rechecks_disclosure_after_durable_intent(self):
        model = GuardedModel(final("Unexpected disclosure"))

        def revoke(event):
            if event == "model_intent":
                self.memory.allowed = False

        backend = self.backend(model, memory_context=self.memory, checkpoint=revoke)
        result = self.submit(backend)
        self.assertEqual(result.state, "held")
        self.assertEqual(model.attempts, 1)
        self.assertEqual(model.requests, [])
        self.assertGreaterEqual(len(self.memory.checks), 2)
        self.assertEqual(self.memory.checks[-1]["payload"]["input_items"],
                         [self.memory.item, {"role": "user", "content": "Use the selected memory."}])
        self.assertEqual(backend.inspect(self.call)["memory"]["manifest"]["recipient"], "fixture")

    def test_required_unavailable_is_a_known_unsent_hold(self):
        class UnavailableMemory(MemoryContext):
            def prepare(self, call, session):
                prepared = super().prepare(call, session)
                prepared["manifest"]["required_unavailable"] = [{"record_id": "fixture-note", "revision": 1}]
                return prepared

        model = GuardedModel()
        backend = self.backend(model, memory_context=UnavailableMemory())
        result = self.submit(backend)
        self.assertEqual((result.state, result.reason), ("held", "required_memory_unavailable"))
        self.assertEqual(model.attempts, 0)

    def test_legacy_memory_journal_is_not_promoted_to_trusted_lineage(self):
        def crash(event):
            if event == "turn_created":
                raise SystemExit("Create an unsent journal fixture")

        model = GuardedModel()
        backend = self.backend(model, memory_context=self.memory, checkpoint=crash)
        with self.assertRaises(SystemExit):
            self.submit(backend)
        legacy = backend.inspect(self.call)
        legacy["memory"]["version"] = 1
        legacy.pop("context_segments")
        # Model a retained checkpoint written by the previous harness version.
        with closing(sqlite3.connect(self.root / "harness.sqlite")) as database:
            database.execute("UPDATE turns SET document=?", (json.dumps(legacy),))
            database.commit()
        restarted = self.backend(model, memory_context=self.memory)
        self.assertEqual(self.resume(restarted).state, "failed")
        self.assertEqual(model.attempts, 0)
        retained = restarted.inspect(self.call)
        self.assertEqual(retained["memory"], legacy["memory"])
        self.assertNotIn("context_segments", retained)


if __name__ == "__main__":
    unittest.main()
