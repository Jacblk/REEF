"""Original-turn policy and final dispatch admission through the harness seam."""

from dataclasses import replace
from contextlib import closing
import json
import sqlite3
import unittest
from unittest.mock import patch

from reef.brains.contracts import ModelStepError
from reef.capabilities.contracts import Outcome
from tests.brains import test_harness as fixtures

ScriptedModel, choose, final = fixtures.ScriptedModel, fixtures.choose, fixtures.final


class ActivityPolicyTests(unittest.TestCase):
    setUp = fixtures.HarnessTests.setUp
    backend = fixtures.HarnessTests.backend
    counter = fixtures.HarnessTests.counter

    def test_less_than_a_transport_interval_left_never_dispatches_an_invalid_request(self):
        now = [0]
        call = replace(self.call, connection=replace(self.connection, options={"max_elapsed_seconds": 1}))
        def guard(action, args):
            if action == "agent_step":
                now[0] = .98
            return True
        model = ScriptedModel(final("Should not send."))
        reply = self.backend(model, clock=lambda: now[0]).submit(call, "Answer.", self.events.append, guard)
        self.assertEqual((reply.state, reply.reason), ("failed", "elapsed_budget_exceeded"))
        self.assertEqual(model.requests, [])

    def test_live_request_polls_current_interrupts_without_reopening_the_store(self):
        from reef.brains import BrainManager

        manager = self.root.parent / "manager"
        BrainManager.provision(manager)
        opened = []

        def poll(request):
            with patch.object(sqlite3, "connect", wraps=sqlite3.connect) as connect:
                for _ in range(32):
                    self.assertFalse(request["interrupted"]())
                    self.assertTrue(request["guard"]("model_request", {"model": request["model"]}))
                opened.extend(call.args[0] for call in connect.call_args_list)
            return final("Finished")
        model = ScriptedModel(poll)
        reply = self.backend(model, manager_root=manager).submit(self.call, "Observe.", self.events.append, self.guard)
        self.assertEqual(reply.state, "completed")
        self.assertEqual(opened, [(manager / "brains.sqlite").as_uri() + "?mode=ro"])
        with self.assertRaises(OSError):
            model.requests[0]["interrupted"]()
        with self.assertRaises(OSError):
            model.requests[0]["guard"]("model_request", {})

    def test_reused_request_readers_see_an_interrupt_committed_between_polls(self):
        checks = []

        def poll(request):
            for index in range(2):
                if index:
                    with closing(sqlite3.connect(self.root / "harness.sqlite")) as db, db:
                        db.execute("INSERT INTO interruptions SELECT turn_key FROM turns")
                checks.append((request["interrupted"](), request["guard"]("model_request", {})))
            raise ModelStepError("model_interrupted", uncertain=True, delivery="possibly_sent")

        model = ScriptedModel(poll)
        self.backend(model).submit(self.call, "Observe.", self.events.append, self.guard)
        self.assertEqual(checks, [(False, True), (True, False)])
        self.assertEqual(len(model.requests), 1)

    def test_live_capacity_check_retries_only_a_busy_read_and_rechecks_available_space(self):
        from reef.brains._impl import journal_capacity

        def poll(request):
            arguments = {"model": request["model"]}
            busy = sqlite3.OperationalError("database is locked")
            with patch.object(journal_capacity, "remaining", side_effect=[busy, 1, busy, busy]) as measure:
                self.assertTrue(request["guard"]("model_request", arguments))
                self.assertEqual(measure.call_count, 2)
                with self.assertRaises(OSError):
                    request["guard"]("model_request", arguments)
                self.assertEqual(measure.call_count, 4)
            raise ModelStepError("model_authority_unavailable", uncertain=True, delivery="possibly_sent")

        model = ScriptedModel(poll)
        reply = self.backend(model).submit(self.call, "Observe.", self.events.append, self.guard)
        self.assertEqual((reply.state, reply.reason), ("unknown", "model_authority_unavailable"))
        self.assertEqual(len(model.requests), 1)

    def test_unlimited_turn_passes_former_deadline_and_model_step_limit(self):
        self.counter()
        now = [0.0]

        def response(request):
            now[0] += 601
            self.assertEqual(request["timeout_seconds"], 7)
            return choose("counter.add", {"amount": 1}, "call-" + str(now[0]))(request)

        model = ScriptedModel(*([response] * 17), final("Finished"))
        call = replace(self.call, connection=replace(self.connection, options={
            "max_model_steps": None, "max_elapsed_seconds": None, "timeout_seconds": 7}))
        backend = self.backend(model, clock=lambda: now[0], execution_limits={
            "max_model_steps": None, "max_elapsed_seconds": None})
        result = backend.submit(call, "Continue under the original policy.", self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(model.requests), 18)
        self.assertEqual(backend.inspect(call)["settings"]["max_elapsed_seconds"], None)

    def test_unlimited_tool_batch_resumes_at_first_undispatched_call(self):
        counter = self.counter()

        def batch(request):
            return {"output": [choose("counter.add", {"amount": 1}, f"add-{i}")(request)["output"][0]
                               for i in range(34)]}

        model = ScriptedModel(batch, final("Finished"))
        backend = self.backend(model, dispatch_admission=lambda call, kind, op: counter.total < 32)
        held = backend.submit(self.call, "Add each once.", self.events.append, self.guard)
        self.assertEqual((held.state, held.reason), ("held", "dispatch_admission_denied"))
        self.assertEqual(counter.total, 32)
        restarted = self.backend(model)
        resumed = restarted.resume(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(resumed.state, "completed")
        self.assertEqual((len(set(counter.dispatches)), counter.total), (34, 34))
        self.assertEqual(restarted.inspect(self.call)["tool_calls"], 34)
        self.assertEqual(len(model.requests), 2)

    def test_explicit_tool_limit_of_an_existing_turn_is_not_rewritten_or_replenished(self):
        counter = self.counter()
        call = replace(self.call, connection=replace(self.connection, options={"max_tool_calls": 1}))
        model = ScriptedModel(choose("counter.add", {"amount": 1}),
                              choose("counter.add", {"amount": 2}, "next"), final("Finished"))

        def crash(event):
            if event == "tool_saved":
                raise SystemExit("Process lost after the first effect")

        with self.assertRaises(SystemExit):
            self.backend(model, checkpoint=crash).submit(call, "Count.", self.events.append, self.guard)
        restarted = self.backend(model, execution_limits={"max_tool_calls": None})
        for op in ("b", "c"):
            result = restarted.resume(replace(call, operation_id=op * 32), self.events.append, self.guard)
            self.assertEqual((result.state, result.reason), ("failed", "tool_budget_exceeded"))
        self.assertEqual(counter.total, 1)
        self.assertEqual(len(counter.dispatches), 1)
        self.assertEqual(len(model.requests), 2)

    def test_finite_turn_keeps_original_clock_and_limits_after_restart(self):
        now = [0.0]
        model = ScriptedModel(final("Must not run"))

        def crash(event):
            if event == "turn_created":
                raise SystemExit("Process lost before dispatch")

        call = replace(self.call, connection=replace(self.connection, options={"max_elapsed_seconds": 4}))
        with self.assertRaises(SystemExit):
            self.backend(model, clock=lambda: now[0], checkpoint=crash).submit(
                call, "Keep the deadline.", self.events.append, self.guard)
        now[0] = 5
        backend = self.backend(model, clock=lambda: now[0], execution_limits={
            "max_model_steps": None, "max_elapsed_seconds": None})
        result = backend.resume(replace(call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual((result.state, result.reason), ("failed", "elapsed_budget_exceeded"))
        self.assertEqual(model.requests, [])
        self.assertEqual(backend.inspect(call)["settings"]["max_elapsed_seconds"], 4)

    def tool_checkpoint(self):
        adapter = self.counter()
        original = adapter.execute
        blob = "receipt-marker-" * 1024

        def execute(action, arguments, operation):
            original(action, arguments, operation)
            adapter.operations[operation] = {"blob": blob}
            return Outcome("known", adapter.operations[operation])

        adapter.execute = execute
        model = ScriptedModel(choose("counter.add", {"amount": 3}), final("Done"))

        def crash(event):
            if event == "tool_saved":
                raise SystemExit

        with self.assertRaises(SystemExit):
            self.backend(model, checkpoint=crash).submit(self.call, "Record.", self.events.append, self.guard)
        return model, adapter, blob

    def test_tool_receipt_has_one_durable_body_and_resumes_the_exact_observation(self):
        model, adapter, blob = self.tool_checkpoint()
        with closing(sqlite3.connect(self.root / "harness.sqlite")) as db:
            live = db.execute("SELECT document FROM turns").fetchone()[0]
            self.assertNotIn("receipt-marker", live)
            rows = db.execute("SELECT payload FROM turn_audit WHERE payload LIKE '%receipt-marker%'").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][0].count(blob), 1)
        fresh = self.backend(model)
        self.assertEqual(fresh.inspect(self.call)["calls"][0]["result"]["result"]["blob"], blob)
        result = fresh.resume(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(adapter.dispatches), 1)
        output = next(item["output"] for item in model.requests[-1]["input_items"]
                      if item.get("type") == "function_call_output")
        self.assertEqual(json.loads(output)["result"]["blob"], blob)

    def test_compaction_and_inspection_expand_a_single_original_receipt(self):
        from reef.brains import ContextCompactionPolicy

        marker = "tool-result-字-" * 500
        counter = self.counter()

        def execute(action, arguments, operation_id):
            counter.dispatches.append(operation_id)
            counter.operations[operation_id] = {"blob": marker}
            return Outcome("known", counter.operations[operation_id])

        counter.execute = execute
        policy = ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=1200, retained_history_tokens=50)
        model = ScriptedModel(choose("counter.add", {"amount": 4}), final("Four"), final("Finished"))
        backend = self.backend(model, compaction_policy=policy)
        self.assertEqual(backend.submit(self.call, "Count.", self.events.append, self.guard).state, "completed")
        self.assertEqual(len(counter.dispatches), 1)
        saved = self.backend(model, compaction_policy=policy).inspect(self.call)
        plan, = saved["compactions"]
        self.assertEqual(plan["chunks"], [model.requests[1]["input_items"]])
        self.assertEqual(saved["steps"][1]["input_items"], model.requests[1]["input_items"])
        source = next(item for item in plan["source_context"] if item.get("type") == "function_call_output")
        self.assertEqual(json.loads(source["output"])["result"]["blob"], marker)
        with closing(sqlite3.connect(self.root / "harness.sqlite")) as db:
            rows = db.execute("SELECT payload FROM turn_audit UNION ALL SELECT document FROM turns")
            self.assertEqual(sum(str(json.loads(row[0])).count("tool-result-") for row in rows), 500)

    def test_compaction_receipts_preserve_legacy_text_and_reject_a_broken_reference(self):
        from reef.brains._impl import journal_evidence
        from reef.brains._impl.compaction import summary_input

        result = {"status": "known", "result": {"count": 1}}
        call = {"phase": "complete", "operation_id": "a" * 32, "call_id": "original", "result": result}
        output = {"type": "function_call_output", "call_id": "original", "output": json.dumps(result)}
        messages = summary_input([output], "old", "new")
        document = {"settings": {"max_journal_bytes": None}, "calls": [call], "context": [output],
                    "steps": [{"kind": "compaction", "input_items": messages}]}
        stored, additions = journal_evidence.pack_receipts(document, {})
        compact = stored["steps"][0]["input_items"][1]
        self.assertIn("summary_receipts", compact)
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE turn_audit(turn_key, section, position, payload)")
            db.executemany("INSERT INTO turn_audit VALUES ('turn','receipts',?,?)", additions)
            restored = json.loads(json.dumps(stored))
            journal_evidence.restore_receipts(db, "turn", restored)
            self.assertEqual(restored, document)
            for text in ('old "function_call_output" marker', '["function_call_output"]',
                         '{"historical_items":"function_call_output"}', '{}'):
                with self.subTest(text=text):
                    legacy = json.loads(json.dumps(document))
                    legacy["steps"][0]["input_items"][1]["content"] = text
                    untouched, _ = journal_evidence.pack_receipts(legacy, {})
                    self.assertEqual(untouched["steps"][0]["input_items"], legacy["steps"][0]["input_items"])
                    damaged = json.loads(json.dumps(stored))
                    damaged["steps"][0]["input_items"][1]["content"] = text
                    with self.assertRaises(ValueError):
                        journal_evidence.restore_receipts(db, "turn", damaged)

    def test_missing_receipt_refuses_reconstruction_without_repeating_the_tool(self):
        model, adapter, blob = self.tool_checkpoint()
        with closing(sqlite3.connect(self.root / "harness.sqlite")) as db:
            db.execute("DELETE FROM turn_audit WHERE payload LIKE '%receipt-marker%'")
            db.commit()
        fresh = self.backend(model)
        with self.assertRaises(ValueError):
            fresh.inspect(self.call)
        with self.assertRaises(ValueError):
            fresh.resume(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(len(adapter.dispatches), 1)
        self.assertEqual(len(model.requests), 1)

    def test_optional_meter_uses_turn_creation_time_and_cannot_lose_a_tool_receipt(self):
        adapter = self.counter()
        now = [1000]

        def request(inputs):
            now[0] += 60
            return choose("counter.add", {"amount": 1}, "count-" + str(now[0]))(inputs)

        model = ScriptedModel(request, request, final("Two"))
        backend = self.backend(model, turn_meter=True, clock=lambda: now[0])
        with patch("reef.brains._impl.harness.estimate_cost_usd", side_effect=[None, ValueError("private")]):
            result = backend.submit(self.call, "Count.", self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertIn("1.0 min elapsed", json.dumps(model.requests[1]["input_items"]))
        self.assertNotIn("private", json.dumps(model.requests[2]["input_items"]))
        self.assertEqual(adapter.total, 2)

    def test_new_turn_has_no_automatic_journal_ceiling_or_next_request_allocation(self):
        model = ScriptedModel(final("Small reply"))
        backend = self.backend(model, execution_limits={"max_context_bytes": 32 * 1024**2})
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 12 * 1024**2
            result = backend.submit(self.call, "One short step", self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertIsNone(backend.inspect(self.call)["settings"]["max_journal_bytes"])

    def test_unsafe_storage_after_tool_intent_holds_until_explicit_recovery(self):
        counter = self.counter()
        model = ScriptedModel(choose("counter.add", {"amount": 3}), final("Three"))
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 32 * 1024**2

            def lose_space(event):
                if event == "tool_intent":
                    usage.side_effect = OSError("No observation")

            backend = self.backend(model, checkpoint=lose_space)
            result = backend.submit(self.call, "Add once.", self.events.append, self.guard)
            self.assertEqual((result.state, result.reason), ("held", "turn_storage_unavailable"))
            self.assertEqual(counter.dispatches, [])
        resumed = self.backend(model).resume(replace(self.call, operation_id="b" * 32),
                                             self.events.append, self.guard)
        self.assertEqual(resumed.state, "completed")
        self.assertEqual(counter.total, 3)
        self.assertEqual(len(model.requests), 2)

    def test_known_initial_record_needs_room_for_rollback_as_well_as_insertion(self):
        model = ScriptedModel(final("No dispatch"))
        backend = self.backend(model)
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 4 * 1024**2 + 150000
            result = backend.submit(self.call, "x" * 100000, self.events.append, self.guard)
        self.assertEqual((result.state, result.reason), ("failed", "turn_storage_unavailable"))
        self.assertIsNone(backend.inspect(self.call))
        self.assertEqual(model.requests, [])

    def test_insufficient_resume_space_leaves_the_checkpoint_unchanged(self):
        model = ScriptedModel(final("One send"))
        paused = self.backend(model, dispatch_admission=lambda *args: False)
        self.assertEqual(paused.submit(self.call, "x" * 100000, self.events.append, self.guard).state, "held")
        before = paused.inspect(self.call)
        fresh = self.backend(model)
        retry = replace(self.call, operation_id="b" * 32)
        with patch("shutil.disk_usage") as usage:
            usage.return_value.free = 4 * 1024**2 + 50000
            result = fresh.resume(retry, self.events.append, self.guard)
        self.assertEqual((result.state, result.reason), ("held", "turn_storage_unavailable"))
        self.assertEqual(fresh.inspect(self.call), before)
        self.assertEqual(model.requests, [])
        self.assertEqual(fresh.resume(retry, self.events.append, self.guard).state, "completed")
        self.assertEqual(len(model.requests), 1)

    def test_explicit_finite_journal_holds_before_any_provider_dispatch(self):
        model = ScriptedModel(final("Never"))
        backend = self.backend(model, execution_limits={"max_journal_bytes": 65536})
        result = backend.submit(self.call, "Keep bounded evidence.", self.events.append, self.guard)
        self.assertEqual((result.state, result.reason), ("held", "turn_storage_unavailable"))
        self.assertEqual(model.requests, [])
        self.assertEqual(backend.inspect(self.call)["settings"]["max_journal_bytes"], 65536)

    def test_final_admission_denial_is_known_unsent_and_resume_keeps_original_turn(self):
        admissions = []
        allow = [False]

        def admit(call, kind, operation_id):
            admissions.append((call.original_operation_id or call.turn_id, kind, operation_id))
            return allow[0]

        model = ScriptedModel(final("Allowed later"))
        backend = self.backend(model, dispatch_admission=admit)
        denied = backend.submit(self.call, "Use the account.", self.events.append, self.guard)
        self.assertEqual((denied.state, denied.reason), ("held", "dispatch_admission_denied"))
        self.assertEqual(model.requests, [])
        allow[0] = True
        result = backend.resume(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(admissions[0][:2], admissions[1][:2])
        self.assertNotEqual(admissions[0][2], admissions[1][2])
        self.assertEqual(admissions[0][:2], ("a" * 32, "model"))

    def test_stopped_held_turn_never_resumes_after_admission_recovers(self):
        allow = [False]
        model = ScriptedModel(final("Never"))
        backend = self.backend(model, dispatch_admission=lambda *args: allow[0])
        self.assertEqual(backend.submit(self.call, "Stop while held.", self.events.append,
                                       self.guard).state, "held")
        stopped = backend.interrupt(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(stopped.state, "cancelled")
        allow[0] = True
        resumed = backend.resume(replace(self.call, operation_id="c" * 32), self.events.append, self.guard)
        self.assertEqual(resumed.state, "cancelled")
        self.assertEqual(model.requests, [])

    def test_tool_denial_holds_without_effect_then_original_request_resumes(self):
        counter = self.counter()
        allow = [False]
        outcomes = []
        model = ScriptedModel(choose("counter.add", {"amount": 3}), final("Three"))
        backend = self.backend(model,
            dispatch_admission=lambda call, kind, operation_id: kind != "tool" or allow[0],
            dispatch_result=lambda call, kind, operation_id, state: outcomes.append((kind, operation_id, state)))
        first = backend.submit(self.call, "Add once.", self.events.append, self.guard)
        self.assertEqual((first.state, first.reason), ("held", "dispatch_admission_denied"))
        self.assertEqual(counter.dispatches, [])
        allow[0] = True
        resumed = backend.resume(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(resumed.state, "completed")
        self.assertEqual(counter.total, 3)
        self.assertEqual([(kind, state) for kind, _, state in outcomes],
                         [("model", "settled"), ("tool", "settled"), ("model", "settled")])

    def test_unknown_tool_reconciliation_settles_same_dispatch_without_repeating(self):
        counter = self.counter()
        counter.uncertain = True
        outcomes = []
        model = ScriptedModel(choose("counter.add", {"amount": 8}), final("Eight"))
        backend = self.backend(model, dispatch_admission=lambda *args: True,
            dispatch_result=lambda call, kind, operation_id, state: outcomes.append((kind, operation_id, state)))
        self.assertEqual(backend.submit(self.call, "Add eight.", self.events.append, self.guard).state, "unknown")
        resumed = backend.resume(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(resumed.state, "completed")
        tool_outcomes = [value for value in outcomes if value[0] == "tool"]
        self.assertEqual([value[2] for value in tool_outcomes], ["unknown", "settled"])
        self.assertEqual(tool_outcomes[0][1], tool_outcomes[1][1])
        self.assertEqual(len(counter.dispatches), 1)

    def test_uncertain_model_outcome_remains_occupied_and_never_replays(self):
        outcomes = []

        def uncertain(request):
            raise ModelStepError("model_timeout", uncertain=True)

        model = ScriptedModel(uncertain)
        backend = self.backend(model, dispatch_admission=lambda *args: True,
            dispatch_result=lambda call, kind, operation_id, state: outcomes.append((kind, state)))
        result = backend.submit(self.call, "Wait for confirmation.", self.events.append, self.guard)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(outcomes, [("model", "unknown")])
        self.assertEqual(backend.resume(self.call, self.events.append, self.guard).state, "unknown")
        self.assertEqual(len(model.requests), 1)

    def test_transport_recheck_after_stop_denies_send_with_original_dispatch_id(self):
        admissions = []
        outcomes = []
        allow = [True]

        def admit(call, kind, operation_id):
            admissions.append(operation_id)
            return allow[0]

        def after_initial_admission(request):
            allow[0] = False
            if not request["guard"]("model_request", {"model": request["model"]}):
                raise ModelStepError("model_permission_revoked")
            self.fail("Transport sent after effective stop")

        backend = self.backend(ScriptedModel(after_initial_admission), dispatch_admission=admit,
            dispatch_result=lambda call, kind, operation_id, state: outcomes.append(state))
        result = backend.submit(self.call, "Stop before send.", self.events.append, self.guard)
        self.assertEqual((result.state, result.reason), ("held", "dispatch_admission_denied"))
        self.assertEqual(admissions[0], admissions[1])
        self.assertEqual(outcomes, ["settled"])

    def test_result_notification_failure_keeps_completed_output_and_never_replays(self):
        notified = []

        def unavailable(*args):
            notified.append(args[1:])
            raise RuntimeError("Resource ledger unavailable")

        model = ScriptedModel(final("Preserve this result."))
        backend = self.backend(model, dispatch_admission=lambda *args: True, dispatch_result=unavailable)
        with self.assertRaises(RuntimeError):
            backend.submit(self.call, "Finish once.", self.events.append, self.guard)
        saved = backend.inspect(self.call)
        self.assertEqual(saved["state"], "completed")
        self.assertEqual(saved["final"], "Preserve this result.")
        self.assertEqual(len(saved["steps"][-1]["dispatch_id"]), 32)
        resumed = self.backend(model, dispatch_result=lambda *args: notified.append(args[1:])).resume(
            self.call, self.events.append, self.guard)
        self.assertEqual(resumed.state, "completed")
        self.assertEqual(len(notified), 2)
        self.assertEqual(notified[0], notified[1])
        self.assertEqual(len(model.requests), 1)

    def test_known_unsent_result_is_saved_before_notification_failure(self):
        notifications = []

        def denied(request):
            raise ModelStepError("model_permission_revoked")

        def unavailable(*args):
            notifications.append(args[1:])
            raise RuntimeError("Resource ledger unavailable")

        model = ScriptedModel(denied)
        backend = self.backend(model, dispatch_admission=lambda *args: True, dispatch_result=unavailable)
        with self.assertRaises(RuntimeError):
            backend.submit(self.call, "Do not send.", self.events.append, self.guard)
        saved = backend.inspect(self.call)
        self.assertEqual((saved["state"], saved["phase"]), ("failed", "failed"))
        self.assertEqual(saved["steps"][-1]["dispatch_state"], "settled")
        resumed = self.backend(model, dispatch_result=lambda *args: notifications.append(args[1:])).resume(
            self.call, self.events.append, self.guard)
        self.assertEqual(resumed.state, "failed")
        self.assertEqual(notifications[0], notifications[1])
        self.assertEqual(len(model.requests), 1)

    def test_known_tool_result_notification_recovers_without_repeating_effect(self):
        counter = self.counter()
        notifications = []

        def unavailable(call, kind, operation_id, state):
            notifications.append((kind, operation_id, state))
            if kind == "tool":
                raise RuntimeError("Resource ledger unavailable")

        model = ScriptedModel(choose("counter.add", {"amount": 7}), final("Seven"))
        backend = self.backend(model, dispatch_admission=lambda *args: True, dispatch_result=unavailable)
        with self.assertRaises(RuntimeError):
            backend.submit(self.call, "Add seven once.", self.events.append, self.guard)
        self.assertEqual(counter.total, 7)
        resumed = self.backend(model, dispatch_result=lambda *args: notifications.append(args[1:])).resume(
            self.call, self.events.append, self.guard)
        self.assertEqual(resumed.state, "completed")
        self.assertEqual(counter.total, 7)
        self.assertEqual(len(counter.dispatches), 1)
        tool_notifications = [item for item in notifications if item[0] == "tool"]
        self.assertEqual(len(tool_notifications), 2)
        self.assertEqual(tool_notifications[0], tool_notifications[1])
