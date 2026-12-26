"""Context replacement through the public durable harness interface."""

from dataclasses import replace
import json
from pathlib import Path
from contextlib import closing
import sqlite3
import tempfile
import unittest
from uuid import uuid4

from reef.brains import (AuthRequired, BackendCall, BrainConnection, ContextCompactionPolicy,
                         ModelStepError, ReefAgentBackend, RefreshUnknown)
from reef.capabilities import Context, Session
from tests.brains.test_harness import CounterAdapter, ScriptedModel, choose, final


def with_usage(step, *, input_tokens, output_tokens):
    def respond(request):
        result = step(request) if callable(step) else step
        return {**result, "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens}}
    return respond


class CompactionPolicyTests(unittest.TestCase):
    def test_public_token_limits_follow_window_and_input_capacity(self):
        default = ContextCompactionPolicy(context_window_tokens=100000)
        self.assertEqual(default.usable_tokens, 95000)
        self.assertEqual(default.trigger_tokens, 90000)
        self.assertEqual(default.retained_history_tokens, 20000)
        cases = (
            ({"effective_context_window_percent": 90}, 90000, 90000),
            ({"auto_compact_token_limit": 80000}, 95000, 80000),
            ({"auto_compact_token_limit": 99000}, 95000, 90000),
            ({"max_input_tokens": 32000}, 32000, 30400),
            ({"max_input_tokens": 32000, "auto_compact_token_limit": 28000}, 32000, 28000),
        )
        for options, usable, trigger in cases:
            with self.subTest(options=options):
                policy = ContextCompactionPolicy(context_window_tokens=100000, **options)
                self.assertEqual(policy.usable_tokens, usable)
                self.assertEqual(policy.trigger_tokens, trigger)


class CompactionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-compaction-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name) / "harness"
        ReefAgentBackend.provision(self.root)
        context = Context("operator", "compaction", str(uuid4()))
        self.session = Session(Context("member", context.scope, context.guest_boot), [],
                               authorize=lambda *args: True)
        connection = BrainConnection("fixture", 1, "fixture", "none", None,
            "reef_agent", "1", "reef_loop", "local", model="fixture",
            options={"max_context_bytes": 32768}, capabilities=("resume", "interrupt", "usage"))
        self.call = BackendCall(connection, "member", 1, "session", "a" * 32, "a" * 32,
                                context=context)
        self.policy = ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=4000, retained_history_tokens=1000)
        self.events = []

    def backend(self, model, **options):
        options.setdefault("execution_limits", {"max_context_bytes": 33554432, "max_total_tokens": None})
        return ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session,
                                compaction_policy=self.policy, **options)

    def submit(self, backend, call, prompt):
        return backend.submit(call, prompt, self.events.append, lambda *args: True)

    def next_call(self):
        return replace(self.call, turn_id="b" * 32, operation_id="b" * 32)

    def legacy_without_settings(self):
        """Load the old journal representation without rewriting its policy."""
        with closing(sqlite3.connect(self.root / "harness.sqlite")) as db:
            for key, raw in db.execute("SELECT turn_key,document FROM turns"):
                document = json.loads(raw)
                document.pop("settings", None)
                db.execute("UPDATE turns SET document=? WHERE turn_key=?", (json.dumps(document), key))
            db.commit()

    def test_next_turn_compacts_and_continues_without_rewriting_original_evidence(self):
        model = ScriptedModel(with_usage(final("Prior observations: " + "x" * 18000),
                                  input_tokens=20, output_tokens=4500),
                              final("Keep the validated result 42 and finish the report."), final("Report: 42"))
        backend = self.backend(model)
        self.assertEqual(self.submit(backend, self.call, "Validate result 42.").state, "completed")
        original = backend.inspect(self.call)
        following = self.next_call()
        objective = "Finish the report using the validated result."
        result = self.submit(backend, following, objective)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(model.requests[1]["tools"], [])
        self.assertIn({"role": "user", "content": objective}, model.requests[2]["input_items"])
        self.assertNotIn("x" * 18000, repr(model.requests[2]["input_items"]))
        self.assertEqual(backend.inspect(self.call), original)
        journal = backend.inspect(following)
        self.assertEqual(journal["compactions"][0]["state"], "completed")
        self.assertIn("x" * 18000, repr(journal["compactions"][0]["source_context"]))
        self.assertEqual(result.usage, {"input_tokens": 8, "output_tokens": 4})
        replay = self.backend(model).resume(following, self.events.append, lambda *args: True)
        self.assertEqual(replay.state, "completed")
        self.assertEqual(len(model.requests), 3)

    def test_malformed_summary_usage_closes_the_original_step_without_replacement_or_replay(self):
        call = replace(self.call, history=(
            {"role": "user", "content": "Earlier observations."}, final("x" * 18000)["output"][0]))
        model = ScriptedModel({**final("Malformed summary."), "usage": []}, final("Unexpected."))
        result = self.submit(self.backend(model), call, "Finish.")
        self.assertEqual((result.state, result.reason), ("failed", "invalid_compaction_output"))
        reopened = self.backend(model)
        saved = reopened.inspect(call)
        step, = saved["steps"]
        nested, = saved["compactions"][-1]["steps"]
        self.assertEqual(step["dispatch_id"], nested["dispatch_id"])
        for receipt in (step, nested):
            self.assertEqual(receipt["phase"], "completed")
            self.assertNotIn("usage", receipt)
            self.assertNotIn("output", receipt)
        self.assertIn("x" * 18000, repr(saved["context"]))
        self.assertEqual(self.submit(reopened, call, "Finish.").state, "failed")
        self.assertEqual(len(model.requests), 1)

    def test_failed_summary_write_keeps_usage_without_replacing_history_or_retrying(self):
        self.check_failed_summary_write(final("Summary payload refused by storage"))

    def test_truncated_summary_write_keeps_verified_usage_if_the_full_receipt_fails(self):
        self.check_failed_summary_write({**final("Summary payload refused by storage"),
                                         "status": "incomplete", "stop_reason": "max_tokens"})

    def check_failed_summary_write(self, summary):
        model = ScriptedModel(with_usage(final("Prior " + "x" * 18000),
                                  input_tokens=20, output_tokens=4500),
                              summary, final("Must not run"))
        backend = self.backend(model)
        self.assertEqual(self.submit(backend, self.call, "Prior.").state, "completed")
        with closing(sqlite3.connect(self.root / "harness.sqlite")) as db, db:
            db.execute("""CREATE TRIGGER reject_summary BEFORE UPDATE ON turns
                WHEN instr(NEW.document,'Summary payload refused by storage') > 0
                BEGIN SELECT RAISE(ABORT,'fixture write failure'); END""")
        following = self.next_call()
        result = self.submit(backend, following, "Follow up.")
        self.assertEqual((result.state, result.reason), ("failed", "model_result_storage_unavailable"))
        self.assertEqual(result.usage, {"input_tokens": 4, "output_tokens": 2})
        restarted = self.backend(model)
        saved = restarted.inspect(following)
        self.assertEqual(saved["compactions"][-1]["state"], "failed")
        self.assertEqual(saved["usage"], result.usage)
        self.assertEqual(saved["steps"][-1]["usage"], result.usage)
        self.assertNotIn("Summary payload refused", repr(saved))
        self.assertIn("x" * 18000, repr(saved["context"]))
        self.assertEqual(self.submit(restarted, following, "Follow up.").state, "failed")
        self.assertEqual(len(model.requests), 2)

    def test_saved_compaction_reconciles_notification_before_new_inference(self):
        pending, notifications = set(), []
        unavailable = [True]

        def admit(call, kind, dispatch_id):
            if pending and dispatch_id not in pending:
                return False
            pending.add(dispatch_id)
            return True

        def report(call, kind, dispatch_id, state):
            notifications.append((kind, dispatch_id, state))
            if kind == "compaction" and unavailable[0]:
                raise RuntimeError("Resource notification unavailable")
            pending.discard(dispatch_id)

        model = ScriptedModel(with_usage(final("Prior evidence: " + "x" * 18000),
                                         input_tokens=20, output_tokens=4500),
                              final("Retain the validated result."), final("Finished."))
        backend = self.backend(model, dispatch_admission=admit, dispatch_result=report)
        self.assertEqual(self.submit(backend, self.call, "Validate evidence.").state, "completed")
        following = self.next_call()
        with self.assertRaises(RuntimeError):
            self.submit(backend, following, "Finish the report.")
        self.assertEqual(len(model.requests), 2)
        unavailable[0] = False
        resumed = self.backend(model, dispatch_admission=admit, dispatch_result=report).resume(
            following, self.events.append, lambda *args: True)
        self.assertEqual(resumed.state, "completed")
        self.assertEqual(len(model.requests), 3)
        compactions = [item for item in notifications if item[0] == "compaction"]
        self.assertEqual(len(compactions), 2)
        self.assertEqual(compactions[0], compactions[1])
        self.assertEqual(pending, set())

    def test_large_cross_turn_history_is_summarized_in_bounded_batches(self):
        history = []
        for index in range(4):
            history.extend([{"role": "user", "content": "Check part %d." % index},
                            final("Observed: " + str(index) * 12000)["output"][0]])
        call = replace(self.call, history=tuple(history))
        summary_requests = []

        def respond(request):
            if request["input_items"][0].get("role") == "developer":
                material = json.loads(request["input_items"][1]["content"])
                summary_requests.append(material)
                if len(summary_requests) > 1:
                    self.assertEqual(material["previous_summary"], "Checked batch %d." % (len(summary_requests) - 1))
                return final("Checked batch %d." % len(summary_requests))
            return final("Finished")

        model = ScriptedModel(*[respond] * 6)
        backend = self.backend(model, execution_limits={"max_context_bytes": 32768, "max_total_tokens": None})
        result = self.submit(backend, call, "Finish all checked parts.")
        self.assertEqual(result.state, "completed")
        self.assertGreater(len(summary_requests), 1)
        self.assertEqual(len(model.requests), len(summary_requests) + 1)
        for request in model.requests:
            envelope = {"input_items": request["input_items"], "tools": request["tools"]}
            self.assertLessEqual(len(json.dumps(envelope, ensure_ascii=False,
                separators=(",", ":")).encode("utf-8")), 32768)
        for index in range(4):
            self.assertEqual(sum(str(index) * 12000 in repr(material["historical_items"])
                                 for material in summary_requests), 1)
        plan = self.backend(model).inspect(call)["compactions"][0]
        self.assertEqual(len(plan["steps"]), len(summary_requests))
        self.assertEqual(plan["chunks"], [step["input_items"] for step in plan["steps"]])
        with closing(sqlite3.connect(self.root / "harness.sqlite")) as db:
            documents = [*db.execute("SELECT document FROM turns"),
                         *db.execute("SELECT payload FROM turn_audit WHERE section='compactions'")]
        for (raw,) in documents:
            self.assertFalse('"chunks":' in raw, "The step already holds the accepted input batch")

    def test_inspection_counts_only_accepted_summary_batches_after_a_rate_limit(self):
        history = []
        for index in range(4):
            history.extend([{"role": "user", "content": "Part %d" % index},
                            final(str(index) * 12000)["output"][0]])
        call = replace(self.call, history=tuple(history))
        accepted = []

        def refuse(request):
            raise ModelStepError("model_rate_limited", delivery="response_received")

        def respond(request):
            if request["input_items"][0].get("role") == "developer":
                accepted.append(request["input_items"])
                return final("Summary %d" % len(accepted))
            return final("Done")

        model = ScriptedModel(refuse, *[respond] * 6)
        limits = {"max_context_bytes": 32768, "max_total_tokens": None}
        held = self.submit(self.backend(model, execution_limits=limits), call, "Finish.")
        self.assertEqual(held.state, "held")
        resumed = self.backend(model, execution_limits=limits).resume(call, self.events.append, lambda *args: True)
        self.assertEqual(resumed.state, "completed")
        plan = self.backend(model, execution_limits=limits).inspect(call)["compactions"][0]
        self.assertGreater(len(accepted), 1)
        self.assertEqual(plan["steps"][0]["rejection_reason"], "model_rate_limited")
        self.assertEqual(plan["next_chunk"], len(accepted))
        self.assertEqual(plan["chunks"], accepted)

    def test_single_oversize_exchange_fails_without_discarding_or_sending_it(self):
        call = replace(self.call, history=({"role": "user", "content": "Earlier task."},
                                           final("x" * 40000)["output"][0]))
        model = ScriptedModel()
        backend = self.backend(model)
        result = self.submit(backend, call, "Continue.")
        self.assertEqual((result.state, result.reason), ("failed", "compaction_input_too_large"))
        self.assertEqual(model.requests, [])
        self.assertIn("x" * 40000, repr(backend.inspect(call)["context"]))

    def test_completed_tool_exchange_is_kept_paired_and_never_executed_twice(self):
        adapter = CounterAdapter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        history = ({"role": "user", "content": "Earlier observations."},
                   final("x" * 15000)["output"][0])
        call = replace(self.call, history=history)
        model = ScriptedModel(with_usage(choose("counter.add", {"amount": 7}),
            input_tokens=3950, output_tokens=20), final("Counter is seven."), final("Seven"))
        backend = self.backend(model)
        result = self.submit(backend, call, "Add seven once.")
        self.assertEqual(result.state, "completed")
        self.assertEqual(adapter.total, 7)
        self.assertEqual(len(adapter.dispatches), 1)
        self.assertEqual(len(model.requests), 3, [len(json.dumps({"input_items": request["input_items"],
            "tools": request["tools"]}, separators=(",", ":"))) for request in model.requests])
        continued = model.requests[-1]["input_items"]
        calls = [item["call_id"] for item in continued if item.get("type") == "function_call"]
        results = [item["call_id"] for item in continued if item.get("type") == "function_call_output"]
        self.assertEqual(calls, ["call-1"])
        self.assertEqual(results, calls)
        self.assertEqual(backend.inspect(call)["calls"][0]["operation_id"], adapter.dispatches[0])

    def test_crashes_at_compaction_checkpoints_do_not_repeat_sent_requests(self):
        for index, phase in enumerate(("compaction_planned", "compaction_intent",
                                        "compaction_response_saved", "compaction_applied"), 1):
            with self.subTest(phase=phase):
                call = replace(self.call, generation=index, history=(
                    {"role": "user", "content": "Earlier task."}, final("x" * 18000)["output"][0]))
                model = ScriptedModel(final("Keep result 42."), final("Finished"))

                def crash(event):
                    if event == phase:
                        raise SystemExit("Simulated worker death")

                backend = self.backend(model, checkpoint=crash)
                with self.assertRaises(SystemExit):
                    self.submit(backend, call, "Finish.")
                restarted = self.backend(model)
                result = restarted.resume(call, self.events.append, lambda *args: True)
                if phase == "compaction_intent":
                    self.assertEqual(result.state, "unknown")
                    self.assertEqual(model.requests, [])
                    self.assertIn("x" * 18000, repr(restarted.inspect(call)["context"]))
                else:
                    self.assertEqual(result.state, "completed")
                    self.assertEqual(len(model.requests), 2)
                    self.assertEqual(restarted.inspect(call)["compactions"][0]["state"], "completed")

    def test_pinned_policy_and_execution_limits_survive_operator_changes(self):
        saved_policy = self.policy
        for index, configured in enumerate((None, ContextCompactionPolicy(context_window_tokens=1000)), 1):
            with self.subTest(configured=configured):
                self.policy = saved_policy
                call = replace(self.call, generation=index, history=(
                    {"role": "user", "content": "Earlier task."}, final("x" * 18000)["output"][0]))
                model = ScriptedModel(final("Keep result 42."), final("Finished"))

                def crash(event):
                    if event == "compaction_planned":
                        raise SystemExit()

                with self.assertRaises(SystemExit):
                    self.submit(self.backend(model, checkpoint=crash), call, "Finish.")
                self.policy = configured
                restarted = self.backend(model, execution_limits={"max_context_bytes": 1024,
                    "max_total_tokens": 1})
                result = restarted.resume(call, self.events.append, lambda *args: True)
                self.assertEqual(result.state, "completed")
                self.assertEqual(len(model.requests), 2)
                journal = restarted.inspect(call)
                self.assertEqual(journal["compaction_policy"]["context_window_tokens"], 10000)
                self.assertEqual(journal["settings"]["max_context_bytes"], 33554432)
                self.assertIsNone(journal["settings"]["max_total_tokens"])

    def test_summary_consumes_request_and_usage_budgets_before_more_work(self):
        for options, reason in (({"max_model_steps": 1}, "model_step_budget_exceeded"),
                                 ({"max_total_tokens": 6}, "observed_token_budget_exceeded")):
            with self.subTest(reason=reason):
                call = replace(self.call, generation=1 if "max_model_steps" in options else 2,
                    connection=replace(self.call.connection, options={"max_context_bytes": 32768, **options}),
                    history=({"role": "user", "content": "Earlier task."}, final("x" * 18000)["output"][0]))
                model = ScriptedModel(final("Keep result 42."))
                backend = self.backend(model, execution_limits={"max_context_bytes": 33554432})
                result = self.submit(backend, call, "Finish.")
                self.assertEqual((result.state, result.reason), ("failed", reason))
                self.assertEqual(len(model.requests), 1)
                self.assertEqual(result.usage, {"input_tokens": 4, "output_tokens": 2})

    def test_explicit_auth_repair_resumes_summary_without_changing_original_context(self):
        call = replace(self.call, history=({"role": "user", "content": "Earlier task."},
                                           final("x" * 18000)["output"][0]))

        def missing(request):
            raise AuthRequired("credential_missing")

        model = ScriptedModel(missing, final("Keep result 42."), final("Finished"))
        backend = self.backend(model)
        result = self.submit(backend, call, "Finish.")
        self.assertEqual(result.state, "auth_required")
        self.assertIn("x" * 18000, repr(backend.inspect(call)["context"]))
        result = self.backend(model).resume(call, self.events.append, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(model.requests), 3)

    def test_remote_credential_rejection_preserves_spent_step_in_both_phases(self):
        def denied(request):
            raise AuthRequired("model_credential_rejected")

        history = ({"role": "user", "content": "Earlier task."}, final("x" * 18000)["output"][0])
        for generation, prior in enumerate(((), history), 1):
            with self.subTest(compaction=bool(prior)):
                call = replace(self.call, generation=generation, history=prior,
                    connection=replace(self.call.connection, options={"max_model_steps": 1}))
                model = ScriptedModel(denied, final("Should never be sent"))
                backend = self.backend(model)
                result = self.submit(backend, call, "Finish.")
                self.assertEqual((result.state, result.reason), ("held", "credential_required"))
                resumed = backend.resume(call, self.events.append, lambda *args: True)
                self.assertEqual(resumed.reason, "model_step_budget_exceeded")
                self.assertEqual(len(model.requests), 1)

    def test_refused_summary_after_tools_resumes_the_same_batch_without_repeating_tools(self):
        for generation, (error, reason) in enumerate((
                (AuthRequired("private detail"), "credential_required"),
                (ModelStepError("credential_exchange_unconfirmed"), "credential_exchange_unconfirmed"),
                (ModelStepError("model_http_402"), "model_http_402"),
                (ModelStepError("model_rate_limited"), "model_rate_limited")), 1):
            with self.subTest(reason=reason):
                def refuse(request):
                    raise error

                counter = CounterAdapter(self.session.context)
                self.session = Session(self.session.context, [counter], authorize=lambda *args: True)
                call = replace(self.call, generation=generation, history=(
                    {"role": "user", "content": "Earlier observations."}, final("x" * 15000)["output"][0]))
                model = ScriptedModel(with_usage(choose("counter.add", {"amount": 7}),
                    input_tokens=3950, output_tokens=20), refuse, final("Counter is seven."), final("Seven"))
                reports = []

                def report(call, kind, dispatch_id, state):
                    reports.append((kind, dispatch_id, state))

                backend = self.backend(model, dispatch_result=report)
                result = self.submit(backend, call, "Add seven once.")
                self.assertEqual((result.state, result.reason), ("held", reason))
                self.assertEqual((reports[-1][0], reports[-1][2]), ("compaction", "settled"))
                self.assertNotIn("private detail", repr(backend.inspect(call)))
                restored = self.backend(model, dispatch_result=report)
                self.assertEqual(self.submit(restored, call, "Add seven once.").state, "held")
                self.assertEqual(len(model.requests), 2)
                result = restored.resume(call, self.events.append, lambda *args: True)
                self.assertEqual(result.state, "completed")
                self.assertEqual(json.loads(model.requests[1]["input_items"][1]["content"]),
                                 json.loads(model.requests[2]["input_items"][1]["content"]))
                self.assertEqual(model.requests[2]["tools"], [])
                self.assertEqual(len({dispatch for _, dispatch, _ in reports}), 5)
                self.assertEqual(counter.total, 7)

    def test_uncertain_summary_or_credential_exchange_is_never_replayed(self):
        for generation, error in enumerate((RefreshUnknown("secret"),
                ModelStepError("model_rate_limited", uncertain=True)), 1):
            with self.subTest(error=type(error).__name__):
                def fail(request):
                    raise error

                call = replace(self.call, generation=generation, history=(
                    {"role": "user", "content": "Earlier task."}, final("x" * 18000)["output"][0]))
                model = ScriptedModel(fail, final("Do not replay."))
                first = self.submit(self.backend(model), call, "Finish.")
                self.assertEqual(first.state, "unknown")
                result = self.backend(model).resume(call, self.events.append, lambda *args: True)
                self.assertEqual((result.state, result.reason), ("unknown", first.reason))
                self.assertEqual(len(model.requests), 1)

    def test_large_new_objective_that_still_fits_is_not_discarded_or_summarized(self):
        objective = "Keep this exact new request: " + "x" * 18000
        model = ScriptedModel(final("Finished"))
        result = self.submit(self.backend(model), self.call, objective)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(model.requests[0]["input_items"], [{"role": "user", "content": objective}])

    def test_current_context_usage_is_not_the_accumulated_inference_cost(self):
        adapter = CounterAdapter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        steps = [with_usage(choose("counter.add", {"amount": 1}, call_id="add-%d" % index),
                            input_tokens=1000, output_tokens=20) for index in range(6)]
        model = ScriptedModel(*steps, with_usage(final("Six additions completed."),
            input_tokens=1000, output_tokens=20))
        backend = self.backend(model)
        result = self.submit(backend, self.call, "Add one six times.")
        self.assertEqual(result.state, "completed")
        self.assertEqual(result.usage, {"input_tokens": 7000, "output_tokens": 140})
        self.assertGreater(sum(result.usage.values()), self.policy.trigger_tokens)
        self.assertEqual(adapter.total, 6)
        self.assertEqual(len(model.requests), 7)
        journal = backend.inspect(self.call)
        self.assertEqual(journal["compactions"], [])
        self.assertEqual(journal["context_usage"]["tokens"], 1020)

    def test_server_usage_plus_new_tool_result_triggers_compaction(self):
        adapter = CounterAdapter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        call = replace(self.call, history=({"role": "user", "content": "Earlier task."},
            final("Verified historical observations: " + "x" * 400)["output"][0]))
        model = ScriptedModel(with_usage(choose("counter.add", {"amount": 7}),
            input_tokens=3950, output_tokens=20), final("Counter is seven."), final("Seven"))
        backend = self.backend(model)
        result = self.submit(backend, call, "Add seven once.")
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(model.requests[1]["tools"], [])
        self.assertEqual(adapter.total, 7)
        self.assertEqual(len(adapter.dispatches), 1)
        record = backend.inspect(call)["compactions"][0]
        self.assertLess(3970, self.policy.trigger_tokens)
        self.assertGreaterEqual(record["before_tokens"], self.policy.trigger_tokens)
        self.assertLess(record["before_bytes"], 4000)
        self.assertLess(record["after_tokens"], self.policy.trigger_tokens)

    def test_new_execution_limits_allow_tools_after_usage_exceeds_legacy_budget(self):
        self.policy = ContextCompactionPolicy(context_window_tokens=100000)
        adapter = CounterAdapter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        model = ScriptedModel(with_usage(choose("counter.add", {"amount": 7}),
            input_tokens=40000, output_tokens=20), with_usage(final("Seven"),
                input_tokens=40060, output_tokens=10))
        backend = self.backend(model)
        result = self.submit(backend, self.call, "Add seven once.")
        self.assertEqual(result.state, "completed")
        self.assertEqual(adapter.total, 7)
        self.assertEqual(len(adapter.dispatches), 1)
        self.assertEqual(len(model.requests), 2)
        self.assertEqual(result.usage, {"input_tokens": 80060, "output_tokens": 30})
        journal = backend.inspect(self.call)
        self.assertIsNone(journal["settings"]["max_total_tokens"])
        self.assertEqual(journal["compactions"], [])

    def test_legacy_turn_retains_original_total_token_budget_on_resume(self):
        self.policy = ContextCompactionPolicy(context_window_tokens=100000)
        adapter = CounterAdapter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        model = ScriptedModel(with_usage(choose("counter.add", {"amount": 7}),
            input_tokens=40000, output_tokens=20))

        def crash(event):
            if event == "turn_created":
                raise SystemExit()

        old = ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session, checkpoint=crash)
        with self.assertRaises(SystemExit):
            self.submit(old, self.call, "Add seven once.")
        self.legacy_without_settings()
        before = old.inspect(self.call)
        self.assertNotIn("settings", before)
        self.assertNotIn("compaction_policy", before)
        restarted = self.backend(model)
        result = restarted.resume(self.call, self.events.append, lambda *args: True)
        self.assertEqual((result.state, result.reason), ("failed", "observed_token_budget_exceeded"))
        self.assertEqual(adapter.total, 0)
        self.assertEqual(adapter.dispatches, [])
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(restarted.inspect(self.call)["settings"]["max_total_tokens"], 32768)
        self.assertEqual(result.usage, {"input_tokens": 40000, "output_tokens": 20})

    def test_uncertain_tool_must_reconcile_before_compaction(self):
        adapter = CounterAdapter(self.session.context)
        adapter.uncertain = True
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        call = replace(self.call, history=({"role": "user", "content": "Earlier task."},
                                           final("x" * 15000)["output"][0]))
        model = ScriptedModel(with_usage(choose("counter.add", {"amount": 7}),
            input_tokens=3950, output_tokens=20), final("Counter is seven."), final("Seven"))
        backend = self.backend(model)
        first = self.submit(backend, call, "Add seven once.")
        self.assertEqual(first.state, "unknown")
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(backend.inspect(call)["compactions"], [])
        complete = adapter.operation_complete
        adapter.operation_complete = lambda *args: False
        still_pending = self.backend(model).resume(call, self.events.append, lambda *args: True)
        self.assertEqual(still_pending.state, "unknown")
        self.assertEqual(len(model.requests), 1)
        adapter.operation_complete = complete
        result = self.backend(model).resume(call, self.events.append, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(adapter.total, 7)
        self.assertEqual(len(adapter.dispatches), 1)

    def test_old_turn_without_policy_is_not_retroactively_compacted(self):
        model = ScriptedModel(final("Done"))

        def crash(event):
            if event == "turn_created":
                raise SystemExit()

        backend = ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session, checkpoint=crash)
        with self.assertRaises(SystemExit):
            self.submit(backend, self.call, "x" * 18000)
        self.legacy_without_settings()
        before = backend.inspect(self.call)
        self.assertNotIn("compaction_policy", before)
        self.assertNotIn("settings", before)
        result = self.backend(model).resume(self.call, self.events.append, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(model.requests[0]["input_items"], before["context"])
        self.assertNotIn("compaction_policy", self.backend(model).inspect(self.call))
        self.assertEqual(self.backend(model).inspect(self.call)["settings"]["max_model_steps"], 12)
        self.assertEqual(self.backend(model).inspect(self.call)["settings"]["max_journal_bytes"], 128 * 1024**2)

    def test_interruption_before_summary_send_is_cancelled_without_provider_call(self):
        call = replace(self.call, history=({"role": "user", "content": "Earlier task."},
                                           final("x" * 18000)["output"][0]))
        model = ScriptedModel()

        def interrupt(event):
            if event == "compaction_intent":
                self.backend(model).interrupt(call, self.events.append, lambda *args: True)

        backend = self.backend(model, checkpoint=interrupt)
        result = self.submit(backend, call, "Finish.")
        self.assertEqual((result.state, result.reason), ("cancelled", "interrupted"))
        self.assertEqual(model.requests, [])
        self.assertIn("x" * 18000, repr(backend.inspect(call)["context"]))

    def test_unlimited_turn_compaction_keeps_request_timeout_and_dispatch_attribution(self):
        now = [0.0]
        calls, outcomes = [], []
        call = replace(self.call,
            connection=replace(self.call.connection, options={"max_context_bytes": 32768,
                "max_model_steps": None, "max_elapsed_seconds": None, "timeout_seconds": 9}),
            history=({"role": "user", "content": "Earlier task."}, final("x" * 18000)["output"][0]))

        def summary(request):
            now[0] += 700
            self.assertEqual(request["timeout_seconds"], 9)
            return final("Retain the verified outcome.")

        def answer(request):
            self.assertEqual(request["timeout_seconds"], 9)
            return final("Finished.")

        def admit(original, kind, operation_id):
            calls.append((original.turn_id, kind, operation_id))
            return True

        backend = self.backend(ScriptedModel(summary, answer), clock=lambda: now[0],
            dispatch_admission=admit,
            dispatch_result=lambda original, kind, operation_id, state: outcomes.append((kind, operation_id, state)))
        result = self.submit(backend, call, "Finish.")
        self.assertEqual(result.state, "completed")
        self.assertEqual([kind for _, kind, _ in calls], ["compaction", "model"])
        self.assertEqual([kind for kind, _, _ in outcomes], ["compaction", "model"])
        self.assertTrue(all(state == "settled" for _, _, state in outcomes))
        self.assertEqual([operation_id for _, _, operation_id in calls],
                         [operation_id for _, operation_id, _ in outcomes])

    def test_summary_retries_only_before_send_and_keeps_one_logical_dispatch(self):
        from reef.brains import ModelRequestPolicy
        from reef.brains._impl.inference import Transient

        def timeout(request):
            raise Transient("model_first_response_timeout", sent=False)

        call = replace(self.call, history=({"role": "user", "content": "Earlier task."},
                                          final("x" * 18000)["output"][0]))
        model = ScriptedModel(timeout, final("Keep the prior result."), final("Reply."))
        outcomes = []
        backend = self.backend(model, request_policy=ModelRequestPolicy(backoff_seconds=.05),
            dispatch_result=lambda original, kind, op, state: outcomes.append((kind, op, state)))
        self.assertEqual(self.submit(backend, call, "Finish.").state, "completed")
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(model.requests[0]["input_items"], model.requests[1]["input_items"])
        self.assertEqual(model.requests[0]["tools"], [])
        self.assertEqual([(kind, state) for kind, _, state in outcomes],
                         [("compaction", "settled"), ("model", "settled")])
        plan, = backend.inspect(call)["compactions"]
        self.assertFalse(plan["steps"][0]["possible_duplicate_charge"])

    def test_one_task_can_complete_after_more_than_eight_compactions(self):
        class LargeCounter(CounterAdapter):
            def execute(self, action, arguments, operation_id):
                outcome = super().execute(action, arguments, operation_id)
                outcome.result["details"] = "x" * 17000
                return outcome

        adapter = LargeCounter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        call = replace(self.call, connection=replace(self.call.connection,
            options={"max_model_steps": 32, "max_context_bytes": 32768}))
        steps = []
        for index in range(9):
            steps.extend((choose("counter.add", {"amount": 1}, call_id="add-%d" % index),
                          final("The counter is now %d; keep adding until nine." % (index + 1))))
        model = ScriptedModel(*steps, final("Nine additions completed."))
        backend = self.backend(model)
        result = self.submit(backend, call, "Add one nine times and report the total.")
        self.assertEqual(result.state, "completed", result)
        self.assertEqual(adapter.total, 9)
        self.assertEqual(len(adapter.dispatches), 9)
        journal = backend.inspect(call)
        self.assertEqual(len(journal["compactions"]), 9)
        self.assertTrue(all(record["state"] == "completed" for record in journal["compactions"]))
        self.assertEqual(journal["model_steps"], 19)
        self.assertEqual(len(model.requests), 19)
        self.assertIsNone(journal["settings"]["max_total_tokens"])

    def test_unsent_auth_attempt_is_audited_without_spending_a_model_step(self):
        class LargeCounter(CounterAdapter):
            def execute(self, action, arguments, operation_id):
                outcome = super().execute(action, arguments, operation_id)
                outcome.result["details"] = "x" * 17000
                return outcome

        adapter = LargeCounter(self.session.context)
        self.session = Session(self.session.context, [adapter], authorize=lambda *args: True)
        call = replace(self.call, history=({"role": "user", "content": "Earlier task."},
                                           final("x" * 18000)["output"][0]))

        def missing(request):
            raise AuthRequired("credential_missing")

        model = ScriptedModel(missing, final("Keep prior observations."),
                              choose("counter.add", {"amount": 7}), final("Counter is seven."), final("Seven"))
        backend = self.backend(model)
        self.assertEqual(self.submit(backend, call, "Add seven once.").state, "auth_required")
        result = self.backend(model).resume(call, self.events.append, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertEqual(adapter.total, 7)
        self.assertEqual(len(adapter.dispatches), 1)
        records = backend.inspect(call)["compactions"]
        self.assertEqual(len(records), 2)
        self.assertEqual([step["phase"] for step in records[0]["steps"]], ["not_sent", "completed"])
        self.assertEqual(records[1]["state"], "completed")
        self.assertEqual(backend.inspect(call)["model_steps"], 4)


if __name__ == "__main__":
    unittest.main()
