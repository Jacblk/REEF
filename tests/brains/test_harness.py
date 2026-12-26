"""Behavior of the durable member-bound harness through its backend contract."""

from dataclasses import replace
from contextlib import closing
import json
from pathlib import Path
import tempfile
import subprocess
import sqlite3
import sys
import threading
import time
import unittest
from uuid import uuid4

from reef.brains import (AuthRequired, BackendCall, BrainConnection, ModelStepError,
                         ReefAgentBackend, RefreshUnknown)
from reef.capabilities import Context, Session, WorkspaceAdapter
from reef.capabilities.contracts import CommandSpec, Field, Outcome
from tests.brains._harness_recovery_fixture import fixture as recovery_fixture


def final(text):
    return {"output": [{"type": "message", "role": "assistant", "content": [
        {"type": "output_text", "text": text}]}], "usage": {"input_tokens": 4, "output_tokens": 2},
        "response_id": "response-fixture"}


class ScriptedModel:
    def __init__(self, *steps):
        self.steps = list(steps)
        self.requests = []

    def step(self, **request):
        self.requests.append(request)
        step = self.steps.pop(0)
        return step(request) if callable(step) else step


class CounterAdapter:
    name, version = "counter", 1
    commands = {"add": CommandSpec("Add to the durable counter", {"amount": Field(int)}, mutating=True)}

    def __init__(self, context):
        self.context = context
        self.total = 0
        self.operations = {}
        self.dispatches = []
        self.uncertain = False
        self.lookups = []

    def execute(self, action, arguments, operation_id):
        self.dispatches.append(operation_id)
        if arguments["amount"] < 0:
            return Outcome("rejected", reason="negative_amount")
        self.total += arguments["amount"]
        self.operations[operation_id] = {"total": self.total}
        if self.uncertain:
            return Outcome("unknown", reason="ack_lost")
        return Outcome("known", self.operations[operation_id])

    def lookup(self, operation_id):
        self.lookups.append(operation_id)
        if operation_id not in self.operations:
            return Outcome("unknown", reason="not_observed")
        return Outcome("known", self.operations[operation_id])

    def operation_complete(self, operation_id, outcome):
        return (outcome.get("status") == "known" and operation_id in self.operations
                and outcome.get("result") == self.operations[operation_id])


def choose(action, arguments, call_id="call-1"):
    def step(request):
        tool = next(tool for tool in request["tools"] if tool["description"].startswith(action + ":"))
        return {"output": [{"type": "function_call", "name": tool["name"], "call_id": call_id,
                            "arguments": json.dumps(arguments)}]}
    return step


class HarnessTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-harness-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "harness"
        ReefAgentBackend.provision(self.root)
        self.context = Context("operator", "delegated", str(uuid4()))
        self.member_context = Context("member-fern", "delegated", self.context.guest_boot)
        self.connection = BrainConnection("agent", 1, "fixture", "none", None,
            "reef_agent", "1", "reef_loop", "local", model="fixture-model",
            capabilities=("resume", "interrupt", "usage"))
        self.call = BackendCall(self.connection, "member-fern", 1, "session-fern", "a" * 32,
                                "a" * 32, context=self.context)
        self.session = Session(self.member_context, [], authorize=lambda *args: True)
        self.events = []
        self.guard = lambda *args: True

    def backend(self, model, **kwargs):
        return ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session, **kwargs)

    def test_rejection_scrubs_only_the_current_call_when_a_later_turn_reuses_its_id(self):
        counter = self.counter()
        following = replace(self.call, turn_id="b" * 32, operation_id="b" * 32)
        model = ScriptedModel(choose("counter.add", {"amount": 3}, "call_0"), final("Three"),
                              choose("counter.add", {"amount": 7, "note": "a" * 16000}, "call_0"),
                              final("Finished"))
        first = self.backend(model).submit(self.call, "Add three.", self.events.append, self.guard)
        self.assertEqual(first.state, "completed")
        second = self.backend(model).submit(following, "Continue.", self.events.append, self.guard)
        self.assertEqual(second.state, "completed")
        self.assertEqual((counter.total, len(counter.dispatches)), (3, 1))
        arguments = [json.loads(item["arguments"]) for item in model.requests[-1]["input_items"]
                     if item.get("type") == "function_call"]
        self.assertEqual(arguments, [{"amount": 3}, {}])
        saved = self.backend(model).inspect(following)
        self.assertIn("a" * 16000, saved["calls"][-1]["arguments"])

    def test_no_tool_completion_is_persisted_without_repeating_inference(self):
        model = ScriptedModel(final("The answer is 42."))
        backend = self.backend(model)
        result = backend.submit(self.call, "Give an answer.", self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual("".join(event["text"] for event in self.events), "The answer is 42.")
        restarted = self.backend(model)
        result = restarted.resume(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertTrue(result.confirms_turn)
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(self.events[0]["item_id"], self.events[1]["item_id"])

    def counter(self, authorize=lambda *args: True):
        adapter = CounterAdapter(self.member_context)
        self.session = Session(self.member_context, [adapter], authorize=authorize)
        return adapter

    def test_model_selects_multiple_tool_steps_then_final_output(self):
        adapter = self.counter()
        model = ScriptedModel(choose("counter.add", {"amount": 3}),
                              choose("counter.add", {"amount": 8}, "call-2"), final("Total: 11"))
        result = self.backend(model).submit(self.call, "Calculate a total.", self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(adapter.total, 11)
        self.assertEqual(len(set(adapter.dispatches)), 2)
        self.assertEqual(len(model.requests), 3)
        self.assertEqual(model.requests[1]["input_items"][-1]["type"], "function_call_output")
        self.assertEqual(json.loads(model.requests[2]["input_items"][-1]["output"])["result"], {"total": 11})

    def test_each_successful_dispatch_keeps_its_own_usage_through_tool_followups(self):
        counter = self.counter()

        def action(request):
            return {**choose("counter.add", {"amount": 1}, "first")(request),
                    "usage": {"input_tokens": 13}}

        model = ScriptedModel(action, choose("counter.add", {"amount": 2}, "second"), final("Done"))
        result = self.backend(model).submit(self.call, "Add.", self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(result.usage, {"input_tokens": 17, "output_tokens": 2})
        reopened = self.backend(model)
        steps = reopened.inspect(self.call)["steps"]
        self.assertEqual(len({step["dispatch_id"] for step in steps}), 3)
        self.assertEqual([step.get("usage") for step in steps],
                         [{"input_tokens": 13}, {}, {"input_tokens": 4, "output_tokens": 2}])
        self.assertEqual(reopened.resume(self.call, self.events.append, self.guard).usage, result.usage)
        self.assertEqual((len(model.requests), counter.total), (3, 3))

    def test_client_post_receive_revocation_records_usage_without_disclosing_content_or_replay(self):
        from reef.brains import CopilotModel, ModelRequestPolicy

        received = []
        usage = {"input_tokens": 7, "output_tokens": 51}

        def exchange(data, deadline, limit, interrupted, check):
            check()
            received.append(True)
            return {"status": "completed", "model": self.connection.model,
                    "output": {"role": "assistant", "content": "withheld by the operator"},
                    "usage": usage}

        def guard(action, arguments):
            return action != "model_request" or not received

        model = CopilotModel(exchange)
        backend = self.backend(model, request_policy=ModelRequestPolicy())
        result = backend.submit(self.call, "One request.", self.events.append, guard)
        self.assertEqual((result.state, result.reason), ("unknown", "model_permission_revoked"))
        self.assertEqual(result.usage, usage)
        reopened = self.backend(model, request_policy=ModelRequestPolicy())
        saved = reopened.inspect(self.call)
        self.assertEqual(saved["steps"][-1]["usage"], usage)
        self.assertFalse(saved["steps"][-1]["stream_observation"]["usage_unknown"])
        self.assertNotIn("withheld by the operator", repr(saved))
        self.assertEqual((self.events, saved["calls"]), ([], []))
        self.assertEqual(reopened.resume(self.call, self.events.append, self.guard).usage, usage)
        self.assertEqual(received, [True])

    def test_control_stop_after_reply_retains_usage_without_releasing_a_tool(self):
        from reef.brains import ModelRequestPolicy

        counter, observations = self.counter(), []

        class Control:
            identity = uuid4().hex

            def check(self, *args):
                return not observations

            handoff = check

            def observe(self, operation, status):
                observations.append((operation, status))
                return False

        def answer(request):
            request["attempt"].handoff()
            result = choose("counter.add", {"amount": 7}, "withheld-call")(request)
            return {**result, "usage": {"input_tokens": 4, "output_tokens": 2}}

        model = ScriptedModel(answer, final("Must not send"))
        options = dict(request_policy=ModelRequestPolicy(), dispatch_control=Control())
        backend = self.backend(model, **options)
        result = backend.submit(self.call, "One action.", self.events.append, self.guard)
        self.assertEqual((result.state, result.reason), ("failed", "dispatch_admission_denied"))
        self.assertEqual(result.usage, {"input_tokens": 4, "output_tokens": 2})
        reopened = self.backend(model, **options)
        saved = reopened.inspect(self.call)
        step, = saved["steps"]
        self.assertEqual(observations, [(step["dispatch_id"], "known")])
        self.assertEqual(step["usage"], result.usage)
        self.assertFalse(step["stream_observation"]["usage_unknown"])
        self.assertNotIn("withheld-call", repr(saved))
        self.assertEqual(reopened.resume(self.call, self.events.append, self.guard).usage, result.usage)
        self.assertEqual((len(model.requests), counter.dispatches, self.events), (1, [], []))

    def test_withheld_partial_usage_stays_unknown_after_reopening_without_replay(self):
        from reef.brains import ModelRequestPolicy

        for cause in ("revoked", "overflow"):
            for usage in ({"input_tokens": 4}, {"output_tokens": 0}, {"input_tokens": 0, "output_tokens": 0}):
                with self.subTest(cause=cause, usage=usage):
                    def answer(request):
                        if cause == "revoked":
                            error = ModelStepError("model_permission_revoked", uncertain=True,
                                                   delivery="response_received")
                            error.verified_usage = usage
                            raise error
                        return {**final("withheld" * 512), "usage": usage}

                    ident = uuid4().hex
                    call = replace(self.call, operation_id=ident, turn_id=ident)
                    model = ScriptedModel(answer)
                    options = dict(request_policy=ModelRequestPolicy(max_result_bytes=1024))
                    result = self.backend(model, **options).submit(call, "One request.", self.events.append, self.guard)
                    reopened = self.backend(model, **options)
                    step, = reopened.inspect(call)["steps"]
                    self.assertEqual(step["usage"], usage)
                    self.assertIs(step["stream_observation"]["usage_unknown"], len(usage) != 2)
                    self.assertEqual(reopened.resume(call, self.events.append, self.guard).usage, result.usage)
                    self.assertEqual((len(model.requests), self.events), (1, []))

    def test_observer_failure_does_not_erase_a_confirmed_tool_result(self):
        from reef.brains import ModelRequestPolicy

        counter = self.counter()

        class Control:
            identity = uuid4().hex

            def check(self, *args):
                return True

            handoff = check

            def observe(self, operation, status):
                if operation in counter.operations:
                    raise OSError("private observer detail")
                return True

        def add(request):
            request["attempt"].handoff()
            return choose("counter.add", {"amount": 2})(request)

        def done(request):
            request["attempt"].handoff()
            return final("Done")

        model = ScriptedModel(add, done)
        settings = dict(dispatch_control=Control(), request_policy=ModelRequestPolicy())
        backend = self.backend(model, **settings)
        result = backend.submit(self.call, "Add.", self.events.append, self.guard)
        self.assertEqual((result.state, result.reason), ("held", "dispatch_control_unavailable"))
        saved = backend.inspect(self.call)
        self.assertNotIn("private observer detail", repr(saved))
        self.assertEqual(saved["calls"][0]["result"]["status"], "known")
        self.assertEqual(len(model.requests), 1)
        resumed = self.backend(model, **settings).resume(self.call, self.events.append, self.guard)
        self.assertEqual(resumed.state, "completed")
        self.assertEqual((counter.total, len(counter.dispatches), counter.lookups), (2, 1, []))

    def test_lookup_observer_failure_keeps_the_confirmed_original_effect(self):
        from reef.brains import ModelRequestPolicy
        counter = self.counter()
        counter.uncertain = True

        class Control:
            identity = uuid4().hex

            def check(self, *args):
                return True

            handoff = check

            def observe(self, operation, status):
                if operation in counter.lookups:
                    raise OSError("lookup diagnostic")
                return True

        def add(request):
            request["attempt"].handoff()
            return choose("counter.add", {"amount": 5})(request)

        def done(request):
            request["attempt"].handoff()
            return final("Done")

        model = ScriptedModel(add, done)
        options = dict(dispatch_control=Control(), request_policy=ModelRequestPolicy())
        self.assertEqual(self.backend(model, **options).submit(
            self.call, "Add.", self.events.append, self.guard).state, "unknown")
        backend = self.backend(model, **options)
        result = backend.resume(self.call, self.events.append, self.guard)
        self.assertEqual((result.state, result.reason), ("held", "dispatch_control_unavailable"))
        self.assertEqual(backend.inspect(self.call)["calls"][0]["result"]["status"], "known")
        self.assertEqual(backend.resume(self.call, self.events.append, self.guard).state, "completed")
        self.assertEqual(counter.dispatches, counter.lookups)
        self.assertEqual((counter.total, len(counter.dispatches)), (5, 1))

    def test_verified_response_settles_before_local_rejection_or_observer_failure(self):
        from reef.brains import ModelRequestPolicy

        observed = []

        class Control:
            identity = uuid4().hex

            def check(self, *args):
                return True

            handoff = check

            def observe(self, operation, status):
                observed.append(status)
                raise OSError("private observer detail")

        for size, reason in ((2048, "model_result_too_large"), (10, "dispatch_control_unavailable")):
            def respond(request):
                request["attempt"].handoff()
                return final("x" * size)
            with self.subTest(reason=reason):
                ident = uuid4().hex
                call = replace(self.call, operation_id=ident, turn_id=ident)
                adapter = ScriptedModel(respond)
                backend = self.backend(adapter, request_policy=ModelRequestPolicy(max_result_bytes=1024),
                                       dispatch_control=Control())
                reply = backend.submit(call, "Answer.", self.events.append, self.guard)
                self.assertEqual((reply.state, reply.reason), ("failed", reason))
                self.assertEqual(reply.usage, {"input_tokens": 4, "output_tokens": 2})
                self.assertEqual(observed, ["known"])
                observed.clear()
                self.assertEqual((len(adapter.requests), self.events), (1, []))

    def test_opaque_guest_lookup_on_resume_closes_control_before_the_next_request(self):
        from reef.brains import ModelRequestPolicy

        observed = []

        class Control:
            identity = uuid4().hex

            def check(self, *args):
                return not any(status == "unknown" for _, status in observed)

            handoff = check

            def observe(self, op, status):
                observed.append((op, status))
                return self.check()

        class Guest(CounterAdapter):
            name = "workspace"

            def execute(self, action, arguments, operation_id):
                super().execute(action, arguments, operation_id)
                raise KeyboardInterrupt

            def lookup(self, operation_id):
                self.lookups.append(operation_id)
                return Outcome("unknown", reason="guest_operation_unconfirmed")

        def request(args):
            args["attempt"].handoff()
            return choose("workspace.add", {"amount": 1})(args)

        guest = Guest(self.member_context)
        self.session = Session(self.member_context, [guest], authorize=lambda *_: True)
        model = ScriptedModel(request, final("Must not send"))
        options = dict(guest_workspace=True, request_policy=ModelRequestPolicy(), dispatch_control=Control())
        with self.assertRaises(KeyboardInterrupt):
            self.backend(model, **options).submit(self.call, "One action", self.events.append, self.guard)
        result = self.backend(model, **options).resume(
            replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(observed[-1], (guest.dispatches[0], "unknown"))
        self.assertEqual(result.state, "held")
        self.assertEqual(guest.lookups, guest.dispatches)
        self.assertEqual((len(model.requests), guest.total), (1, 1))

    def test_only_a_proven_original_refusal_can_settle_a_guest_recovery(self):
        class Guest(CounterAdapter):
            name = "workspace"

            def lookup(self, operation_id):
                self.lookups.append(operation_id)
                return Outcome("rejected", reason="invalid_workspace_path")

            def operation_refused(self, operation_id, outcome):
                return operation_id in self.dispatches and self.proven

        def crash(event):
            if event == "tool_returned":
                raise SystemExit

        for proven in (True, False):
            with self.subTest(proven=proven):
                guest = Guest(self.member_context)
                guest.proven = proven
                self.session = Session(self.member_context, [guest], authorize=lambda *_: True)
                operation = uuid4().hex
                call = replace(self.call, turn_id=operation, operation_id=operation)
                model = ScriptedModel(choose("workspace.add", {"amount": -1}), final("Stopped."))
                backend = self.backend(model, guest_workspace=True, checkpoint=crash)
                with self.assertRaises(SystemExit):
                    backend.submit(call, "One attempt.", self.events.append, self.guard)
                backend = self.backend(model, guest_workspace=True)
                backend.resume(replace(call, operation_id=uuid4().hex), self.events.append, self.guard)
                item, = backend.inspect(call)["calls"]
                self.assertEqual(guest.lookups, guest.dispatches)
                self.assertEqual(len(guest.dispatches), 1)
                self.assertEqual(item["result"]["status"], "rejected" if proven else "unknown")

    def test_timeout_after_a_real_tool_result_does_not_repeat_the_tool(self):
        from reef.brains import ModelRequestPolicy
        from reef.brains._impl.inference import Transient

        def timeout(request):
            raise Transient("model_first_response_timeout", sent=True)

        adapter = self.counter()
        model = ScriptedModel(choose("counter.add", {"amount": 3}), timeout, final("Recorded."))
        backend = self.backend(model, request_policy=ModelRequestPolicy(backoff_seconds=.05))
        self.assertEqual(backend.submit(self.call, "Count.", self.events.append, self.guard).state, "unknown")
        self.assertEqual(len(model.requests), 2)
        self.assertEqual(adapter.total, 3)
        self.assertEqual(len(adapter.dispatches), 1)

    def test_model_recovers_from_ordinary_tool_error(self):
        adapter = self.counter()
        model = ScriptedModel(choose("counter.add", {"amount": -3}),
                              choose("counter.add", {"amount": 3}, "call-2"), final("Recovered"))
        self.assertEqual(self.backend(model).submit(self.call, "Try alternatives.", self.events.append,
                                                    self.guard).state, "completed")
        error = json.loads(model.requests[1]["input_items"][-1]["output"])
        self.assertEqual(error["reason"], "negative_amount")
        self.assertEqual(adapter.total, 3)

    def test_authorization_is_rechecked_after_discovery_before_execution(self):
        policy = {"allowed": True}
        adapter = self.counter(lambda *args: policy["allowed"])

        def revoke(request):
            response = choose("counter.add", {"amount": 50})(request)
            policy["allowed"] = False
            return response

        model = ScriptedModel(revoke, final("Permission revoked"))
        self.assertEqual(self.backend(model).submit(self.call, "Attempt the action.", self.events.append,
                                                    self.guard).state, "completed")
        self.assertEqual(adapter.total, 0)
        self.assertEqual(json.loads(model.requests[1]["input_items"][-1]["output"])["reason"], "not_authorized")

    def test_unknown_effect_reconciles_original_without_duplicate_execution(self):
        adapter = self.counter()
        adapter.uncertain = True
        model = ScriptedModel(choose("counter.add", {"amount": 7}), final("Reconciled total: 7"))
        backend = self.backend(model)
        result = backend.submit(self.call, "Add seven once.", self.events.append, self.guard)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(model.requests), 1)
        before = backend.inspect(self.call)
        child = before["calls"][0]["operation_id"]
        result = self.backend(model).resume(replace(self.call, operation_id="b" * 32),
                                            self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(adapter.dispatches, [child])
        self.assertEqual(adapter.lookups, [child])
        self.assertEqual(adapter.total, 7)

    def test_lost_local_read_finishes_after_restart_without_reissuing_it(self):
        self.check_lost_read("resume", "failed")

    def test_interrupt_can_settle_lost_local_read(self):
        self.check_lost_read("interrupt", "cancelled")

    def check_lost_read(self, action, expected):
        calls = []
        self.session = Session(self.member_context, [], authorize=lambda *args: True,
                               discover=lambda: calls.append("read") or [])
        model = ScriptedModel(choose("tools.discover", {}))

        def crash(event):
            if event == "tool_returned":
                raise SystemExit("lost read result")

        with self.assertRaises(SystemExit):
            self.backend(model, checkpoint=crash).submit(self.call, "Discover.", self.events.append, self.guard)
        backend = self.backend(model)
        result = getattr(backend, action)(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(result.state, expected)
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(calls, ["read"])
        tool, = backend.inspect(self.call)["calls"]
        self.assertEqual((tool["phase"], tool["dispatch_state"]), ("complete", "settled"))
        self.assertEqual(tool["result"]["status"], "unknown")

    def test_restart_after_dispatch_intent_never_repeats_uncertain_tool(self):
        adapter = self.counter()
        model = ScriptedModel(choose("counter.add", {"amount": 7}))

        def crash(event):
            if event == "tool_intent":
                raise SystemExit("simulated process exit")

        with self.assertRaises(SystemExit):
            self.backend(model, checkpoint=crash).submit(self.call, "Add once.", self.events.append, self.guard)
        result = self.backend(model).resume(replace(self.call, operation_id="b" * 32),
                                            self.events.append, self.guard)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(adapter.dispatches, [])
        self.assertEqual(len(adapter.lookups), 1)

    def test_restart_after_model_response_continues_saved_tool_call(self):
        adapter = self.counter()
        model = ScriptedModel(choose("counter.add", {"amount": 9}), final("Nine"))

        def crash(event):
            if event == "model_saved":
                raise SystemExit("simulated process exit")

        with self.assertRaises(SystemExit):
            self.backend(model, checkpoint=crash).submit(self.call, "Add nine.", self.events.append, self.guard)
        result = self.backend(model).resume(replace(self.call, operation_id="b" * 32),
                                            self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(adapter.total, 9)
        self.assertEqual(len(model.requests), 2)

    def test_malformed_arguments_are_tool_errors_not_host_execution(self):
        adapter = self.counter()

        def malformed(request):
            result = choose("counter.add", {})(request)
            result["output"][0]["arguments"] = '{"amount": 1, "amount": 99}'
            return result

        model = ScriptedModel(malformed, final("Invalid arguments rejected"))
        result = self.backend(model).submit(self.call, "Inspect an invalid action.", self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(adapter.dispatches, [])
        self.assertEqual(json.loads(model.requests[1]["input_items"][-1]["output"])["reason"], "invalid_arguments")

    def test_member_discovers_and_connects_an_additional_runtime_capability(self):
        available = []
        adapter = CounterAdapter(self.member_context)
        self.session = Session(self.member_context, [], authorize=lambda *args: True,
                               discover=lambda: available)

        def discover(request):
            available.append(adapter)
            return choose("tools.discover", {})(request)

        model = ScriptedModel(discover, choose("tools.connect", {"capability": "counter"}, "call-2"),
                              choose("counter.add", {"amount": 12}, "call-3"), final("Twelve"))
        result = self.backend(model).submit(self.call, "Find a tool for this calculation.",
                                            self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(adapter.total, 12)
        self.assertFalse(any(tool["description"].startswith("counter.") for tool in model.requests[0]["tools"]))
        self.assertTrue(any(tool["description"].startswith("counter.") for tool in model.requests[2]["tools"]))

    def test_member_creates_tests_and_uses_a_script_in_delegated_workspace(self):
        workspace = Path(self.temporary.name) / "workspace"
        workspace.mkdir()
        journal = Path(self.temporary.name) / "journal"
        journal.mkdir(mode=0o700)
        commands = []

        def runner(command, *, cwd, timeout_seconds):
            # Deterministic fixture runner: only this test-created script may execute.
            self.assertEqual(command, ["python", "calculate.py"])
            commands.append(command)
            result = subprocess.run([sys.executable, "-I", "-B", "calculate.py"], cwd=cwd,
                capture_output=True, text=True, timeout=timeout_seconds,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return {"exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}

        adapter = WorkspaceAdapter(self.member_context, workspace, journal_root=journal, runner=runner)
        self.session = Session(self.member_context, [adapter], authorize=lambda *args: True)
        script = ('from pathlib import Path\n'
                  'def total(values):\n    return sum(value * value for value in values)\n'
                  'assert total([2, 3]) == 13\n'
                  'Path("result.txt").write_text(str(total(range(1, 6))), encoding="utf-8")\n'
                  'print("Self-test passed")\n')
        model = ScriptedModel(choose("workspace.write", {"path": "calculate.py", "content": script}),
            choose("workspace.run", {"command": ["python", "calculate.py"], "timeout_seconds": 5}, "call-2"),
            choose("workspace.read", {"path": "result.txt"}, "call-3"), final("The result is 55."))
        result = self.backend(model).submit(self.call, "Compute the sum of squares from 1 through 5.",
                                            self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual((workspace / "result.txt").read_text(), "55")
        self.assertEqual(commands, [["python", "calculate.py"]])
        self.assertIn("Self-test passed", model.requests[2]["input_items"][-1]["output"])

    def test_tool_budget_stops_before_extra_side_effect(self):
        adapter = self.counter()
        call = replace(self.call, connection=replace(self.connection, options={"max_tool_calls": 1}))
        model = ScriptedModel(choose("counter.add", {"amount": 1}),
                              choose("counter.add", {"amount": 99}, "call-2"))
        result = self.backend(model).submit(call, "Bounded work.", self.events.append, self.guard)
        self.assertEqual(result.state, "failed")
        self.assertEqual(result.reason, "tool_budget_exceeded")
        self.assertEqual(adapter.total, 1)

    def test_model_budget_and_observed_usage_are_local_checks(self):
        for options, reason in (({"max_model_steps": 1}, "model_step_budget_exceeded"),
                                 ({"max_total_tokens": 3}, "observed_token_budget_exceeded")):
            with self.subTest(reason=reason):
                adapter = self.counter()
                call = replace(self.call, operation_id=uuid4().hex, turn_id=uuid4().hex,
                               connection=replace(self.connection, options=options))

                def one(request):
                    result = choose("counter.add", {"amount": 1})(request)
                    result["usage"] = {"input_tokens": 5, "output_tokens": 4}
                    return result

                model = ScriptedModel(one)
                result = self.backend(model).submit(call, "Bounded inference.", self.events.append, self.guard)
                self.assertEqual(result.reason, reason)
                self.assertEqual(len(model.requests), 1)
                if reason == "observed_token_budget_exceeded":
                    self.assertEqual(adapter.dispatches, [])
                    self.assertEqual(adapter.total, 0)

    def test_initial_expiry_can_resume_same_operation_after_explicit_auth_repair(self):
        def expired(request):
            raise AuthRequired("credential_expired_SECRET")

        model = ScriptedModel(expired, final("Authenticated"))
        backend = self.backend(model)
        result = backend.submit(self.call, "Use authentication.", self.events.append, self.guard)
        self.assertEqual(result.state, "auth_required")
        self.assertNotIn("SECRET", repr(backend.inspect(self.call)))
        self.assertEqual(backend.submit(self.call, "Use authentication.", self.events.append,
                                        self.guard).state, "completed")

    def test_expiry_after_tools_retains_original_turn_and_resumes_without_repeating(self):
        adapter = self.counter()

        def expired(request):
            raise AuthRequired("secret_credential")

        model = ScriptedModel(choose("counter.add", {"amount": 5}), expired, final("Five"))
        result = self.backend(model).submit(self.call, "Continue after expiry.", self.events.append, self.guard)
        self.assertEqual((result.state, result.reason), ("held", "credential_required"))
        restored = self.backend(model)
        self.assertNotIn("secret_credential", repr(restored.inspect(self.call)))
        self.assertEqual(restored.submit(self.call, "Continue after expiry.", self.events.append,
                                         self.guard).state, "held")
        self.assertEqual(len(model.requests), 2)
        self.assertEqual(self.backend(model).resume(replace(self.call, operation_id="b" * 32),
                         self.events.append, self.guard).state, "completed")
        self.assertEqual(adapter.total, 5)
        self.assertEqual(len(adapter.dispatches), 1)

    def test_provider_refusal_waits_for_explicit_resume_of_the_original_turn(self):
        for reason in ("model_access_denied", "model_http_402", "model_rate_limited",
                       "model_quota_exhausted", "subscription_expired",
                       "subscription_sharing_usage_limit_exceeded", "subscription_sharing_usage_unavailable",
                       "subscription_sharing_user_not_eligible", "subscription_sharing_invalid_user",
                       "subscription_sharing_user_unavailable", "chatpass_v2_scope_not_authorized",
                       "chatpass_v2_invalid_authorization_context"):
            with self.subTest(reason=reason):
                def reject(request):
                    raise ModelStepError(reason)

                reports = []

                def report(call, kind, dispatch_id, state):
                    reports.append((kind, dispatch_id, state))

                call = replace(self.call, turn_id=uuid4().hex)
                counter = self.counter()
                model = ScriptedModel(choose("counter.add", {"amount": 3}), reject, final("Three"))
                backend = self.backend(model, dispatch_result=report)
                result = backend.submit(call, "Add once.", self.events.append, self.guard)
                self.assertEqual((result.state, result.reason), ("held", reason))
                self.assertEqual([(kind, state) for kind, _, state in reports],
                                 [("model", "settled"), ("tool", "settled"), ("model", "settled")])
                restored = self.backend(model, dispatch_result=report)
                self.assertEqual(restored.submit(call, "Add once.", self.events.append, self.guard).state, "held")
                self.assertEqual(len(model.requests), 2)
                result = restored.resume(replace(call, operation_id=uuid4().hex), self.events.append, self.guard)
                self.assertEqual((result.turn_id, result.state), (call.turn_id, "completed"))
                self.assertEqual(model.requests[-1]["input_items"], model.requests[1]["input_items"])
                self.assertEqual(len({dispatch for _, dispatch, _ in reports}), 4)
                self.assertEqual(counter.total, 3)

    def test_restart_reconciles_a_saved_hold_before_resuming_the_turn(self):
        def reject(request):
            raise ModelStepError("model_quota_exhausted")

        def crash(event):
            if event == "memory_held":
                raise SystemExit()

        reports = []

        def report(call, kind, dispatch_id, state):
            reports.append((dispatch_id, state))

        model = ScriptedModel(reject, final("Recovered"))
        with self.assertRaises(SystemExit):
            self.backend(model, checkpoint=crash, dispatch_result=report).submit(
                self.call, "Finish.", self.events.append, self.guard)
        self.assertEqual(reports, [])
        restarted = self.backend(model, dispatch_result=report)
        denied = restarted.resume(self.call, self.events.append, lambda *args: False)
        self.assertEqual((denied.state, denied.reason), ("held", "model_quota_exhausted"))
        self.assertEqual([state for _, state in reports], ["settled"])
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(restarted.resume(self.call, self.events.append, self.guard).state, "completed")
        self.assertEqual(len({dispatch for dispatch, _ in reports}), 2)

    def test_pre_send_credential_hold_preserves_the_request_budget(self):
        def pending(request):
            raise ModelStepError("credential_exchange_unconfirmed")

        call = replace(self.call, connection=replace(self.connection, options={"max_model_steps": 1}))
        model = ScriptedModel(pending, final("Completed after credential repair"))
        result = self.backend(model).submit(call, "Finish.", self.events.append, self.guard)
        self.assertEqual((result.state, result.reason), ("held", "credential_exchange_unconfirmed"))
        self.assertEqual(self.backend(model).resume(call, self.events.append, self.guard).state, "completed")
        self.assertEqual(len(model.requests), 2)

    def test_unsupported_route_and_capability_remain_terminal(self):
        for reason in ("subscription_sharing_route_not_supported", "subscription_sharing_unsupported_capability"):
            with self.subTest(reason=reason):
                def reject(request):
                    raise ModelStepError(reason)

                call = replace(self.call, turn_id=uuid4().hex)
                model = ScriptedModel(reject)
                result = self.backend(model).submit(call, "Check.", self.events.append, self.guard)
                self.assertEqual((result.state, result.reason), ("failed", reason))
                self.assertEqual(self.backend(model).resume(call, self.events.append, self.guard).state, "failed")
                self.assertEqual(len(model.requests), 1)

    def test_uncertain_model_stream_never_runs_partial_tools_or_retries(self):
        adapter = self.counter()

        def lost_stream(request):
            error = ModelStepError("model_stream_interrupted", uncertain=True, delivery="response_received")
            error.stream_observation = {
                "code": "model_stream_interrupted", "phase": "response_body",
                "delivery": "response_received", "http_status": 200, "received_bytes": 12,
                "usage_unknown": True, "tool_side_effects": False}
            raise error

        model = ScriptedModel(lost_stream)
        backend = self.backend(model)
        result = backend.submit(self.call, "Incomplete stream.", self.events.append, self.guard)
        self.assertEqual(result.state, "unknown")
        observation = backend.inspect(self.call)["steps"][-1]["stream_observation"]
        self.assertEqual(observation["operation_id"], self.call.operation_id)
        self.assertEqual(observation["model"], "fixture-model")
        self.assertEqual(observation["http_status"], 200)
        self.assertNotIn("Incomplete stream.", json.dumps(observation))
        result = backend.resume(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(adapter.dispatches, [])

    def test_model_error_text_and_refresh_failures_never_enter_journal(self):
        for exception, reason in ((RuntimeError("SECRET response body"), "model_outcome_unknown"),
                                  (ModelStepError("model_http_402", uncertain=True), "model_http_402"),
                                  (RefreshUnknown("SECRET token"), "credential_exchange_unconfirmed")):
            with self.subTest(reason=reason):
                call = replace(self.call, turn_id=uuid4().hex)

                def fail(request):
                    raise exception

                model = ScriptedModel(fail, final("Do not replay."))
                backend = self.backend(model)
                result = backend.submit(call, "Fail safely.", self.events.append, self.guard)
                self.assertEqual(result.state, "unknown")
                self.assertEqual(result.reason, reason)
                self.assertNotIn("SECRET", repr(backend.inspect(call)))
                self.assertEqual(self.backend(model).resume(call, self.events.append, self.guard).state, "unknown")
                self.assertEqual(len(model.requests), 1)

    def test_interrupt_during_model_step_prevents_selected_tool_dispatch(self):
        adapter = self.counter()
        entered, release = threading.Event(), threading.Event()

        def paused(request):
            entered.set()
            self.assertTrue(release.wait(5))
            return choose("counter.add", {"amount": 10})(request)

        backend = self.backend(ScriptedModel(paused))
        results = []
        worker = threading.Thread(target=lambda: results.append(backend.submit(
            self.call, "Interrupt this work.", self.events.append, self.guard)))
        worker.start()
        try:
            self.assertTrue(entered.wait(5))
            interrupted = backend.interrupt(replace(self.call, operation_id="b" * 32),
                                             self.events.append, self.guard)
            self.assertEqual(interrupted.state, "running")
        finally:
            release.set()
            worker.join(5)
        self.assertEqual(results[0].state, "cancelled")
        self.assertEqual(adapter.dispatches, [])

    def test_interrupt_unknown_tool_does_not_claim_effect_was_cancelled(self):
        adapter = self.counter()
        adapter.uncertain = True
        backend = self.backend(ScriptedModel(choose("counter.add", {"amount": 2})))
        self.assertEqual(backend.submit(self.call, "Uncertain work.", self.events.append,
                                        self.guard).state, "unknown")
        self.assertEqual(backend.interrupt(replace(self.call, operation_id="b" * 32),
                                          self.events.append, self.guard).state, "unknown")
        self.assertEqual(backend.resume(replace(self.call, operation_id="c" * 32),
                                       self.events.append, self.guard).state, "cancelled")
        self.assertEqual(adapter.total, 2)
        self.assertEqual(len(adapter.dispatches), 1)

    def test_rejects_operator_principal_or_foreign_scope_as_member_tools(self):
        for context in (self.context, Context(self.call.member_id, "foreign", self.context.guest_boot)):
            with self.subTest(context=context):
                self.session = Session(context, [], authorize=lambda *args: True)
                with self.assertRaises(ValueError):
                    self.backend(ScriptedModel(final("No"))).open(self.call, self.events.append, self.guard)

    def test_malformed_usage_never_releases_an_otherwise_valid_tool_batch(self):
        for usage in (False, 0, "", [], {"output_tokens": True}):
            with self.subTest(usage=usage):
                adapter = self.counter()

                def invalid(request):
                    return {**choose("counter.add", {"amount": 1})(request), "usage": usage}

                ident = uuid4().hex
                call = replace(self.call, operation_id=ident, turn_id=ident)
                model = ScriptedModel(invalid, final("Unexpected follow-up"))
                result = self.backend(model).submit(call, "One request.", self.events.append, self.guard)
                self.assertEqual(result.reason, "invalid_model_output")
                self.assertEqual((len(model.requests), adapter.dispatches), (1, []))
                step, = self.backend(model).inspect(call)["steps"]
                self.assertEqual((step["phase"], step["dispatch_state"]), ("completed", "settled"))
                self.assertNotIn("usage", step)
                self.assertNotIn("output", step)

    def test_duplicate_call_ids_fail_closed_before_any_tool_executes(self):
        adapter = self.counter()

        def duplicated(request):
            result = choose("counter.add", {"amount": 1})(request)
            result["usage"] = {"input_tokens": 13, "output_tokens": 2}
            result["output"] *= 2
            return result

        model = ScriptedModel(duplicated)
        result = self.backend(model).submit(self.call, "Malformed tool sequence.", self.events.append, self.guard)
        self.assertEqual(result.reason, "invalid_model_output")
        self.assertEqual(result.usage, {"input_tokens": 13, "output_tokens": 2})
        reopened = self.backend(model)
        step, = reopened.inspect(self.call)["steps"]
        self.assertEqual((step["phase"], step["usage"]), ("completed", result.usage))
        self.assertNotIn("output", step)
        self.assertEqual(reopened.resume(self.call, self.events.append, self.guard).usage, result.usage)
        self.assertEqual((len(model.requests), adapter.dispatches), (1, []))

    def test_outer_brain_tool_guard_also_blocks_side_effect(self):
        adapter = self.counter()
        model = ScriptedModel(choose("counter.add", {"amount": 30}), final("Denied"))
        result = self.backend(model).submit(self.call, "Respect both policies.", self.events.append,
                                            lambda action, arguments: action != "tool")
        self.assertEqual(result.state, "completed")
        self.assertEqual(adapter.dispatches, [])
        self.assertEqual(json.loads(model.requests[1]["input_items"][-1]["output"])["reason"], "not_authorized")

    def test_next_turn_retains_tool_evidence_in_member_context(self):
        self.counter()
        model = ScriptedModel(choose("counter.add", {"amount": 11}), final("Eleven"), final("Still eleven"))
        backend = self.backend(model)
        self.assertEqual(backend.submit(self.call, "Calculate.", self.events.append, self.guard).state, "completed")
        later = replace(self.call, operation_id="c" * 32, turn_id="c" * 32,
                        history=({"role": "assistant", "content": "Text-only fallback"},))
        self.assertEqual(backend.submit(later, "Explain the tool result.", self.events.append,
                                        self.guard).state, "completed")
        context = model.requests[2]["input_items"]
        outputs = [item for item in context if item.get("type") == "function_call_output"]
        self.assertEqual(json.loads(outputs[0]["output"])["result"], {"total": 11})
        self.assertNotIn("Text-only fallback", json.dumps(context))

    def test_cli_preflight_and_first_output_are_separate_but_share_the_total_deadline(self):
        from unittest.mock import patch
        from reef.brains import CodingCliModel, ModelRequestPolicy
        from reef.brains._impl.inference import Attempt
        from reef.brains._impl import request_clock

        observed = []
        now = 10

        def exchange(model, data, deadline, limit, interrupted, check):
            nonlocal now
            now += 4
            check()
            observed.append((deadline, check.response_clock.deadline))
            check()
            return '{"answer":"OK"}', {"input_tokens": 1, "output_tokens": 1}

        adapter = CodingCliModel(exchange, endpoint="fixture-cli", serialize=lambda data: (data, len(data)))
        with patch.object(request_clock, "time") as clock:
            clock.monotonic.side_effect = lambda: now
            for total in (None, 17):
                now = 10
                adapter.step(model="test", input_items=[{"role": "user", "content": "Hi"}], tools=[],
                    timeout_seconds=5, guard=lambda *_: True,
                    attempt=Attempt(ModelRequestPolicy(first_response_seconds=5), total))
        self.assertEqual(observed, [(15, 19), (15, 17)])

    def test_oversized_serialized_client_request_holds_without_charging_a_model_step(self):
        from reef.brains import CodingCliModel, ModelRequestPolicy
        measured, sent = [], []

        def serialize(data):
            body = json.dumps({"content": data.decode("utf8")}).encode()
            measured.append(len(body))
            return body, len(body)

        model = CodingCliModel(lambda *args: sent.append(True), endpoint="fixture-cli", serialize=serialize)
        backend = self.backend(model, request_policy=ModelRequestPolicy(max_request_bytes=1024))
        result = backend.submit(self.call, "Offline " + "x" * 500, self.events.append, self.guard)
        self.assertGreater(measured[0], 1024)
        self.assertEqual(sent, [])
        self.assertEqual((result.state, result.reason), ("held", "context_budget_exceeded"))
        journal = backend.inspect(self.call)
        self.assertEqual(journal["model_steps"], 0)
        self.assertEqual(journal["steps"][0]["phase"], "not_sent")

    def test_standalone_request_capacity_matches_the_managed_request_ceiling(self):
        for size in (16, 32):
            call = replace(self.call, turn_id=uuid4().hex, operation_id=uuid4().hex,
                           connection=replace(self.connection, options={"max_context_bytes": size * 1024**2}))
            backend = self.backend(ScriptedModel(final("ok")))
            self.assertEqual(backend.submit(call, "Hello", self.events.append, self.guard).state, "completed")
            self.assertEqual(backend.inspect(call)["settings"]["max_context_bytes"], size * 1024**2)
        with self.assertRaises(ValueError):
            backend.validate(replace(self.connection, options={"max_context_bytes": 32 * 1024**2 + 1}))

    def test_oversized_initial_context_fails_without_model_dispatch(self):
        model = ScriptedModel()
        call = replace(self.call, connection=replace(self.connection, options={"max_context_bytes": 20}))
        result = self.backend(model).submit(call, "More than twenty bytes of context.", self.events.append, self.guard)
        self.assertEqual(result.reason, "context_budget_exceeded")
        self.assertEqual(model.requests, [])

    def test_real_process_loss_recovers_original_tools_without_duplicate_side_effect(self):
        for phase in ("model_saved", "tool_returned", "output_emitted"):
            with self.subTest(phase=phase):
                root = Path(self.temporary.name) / phase
                root.mkdir()
                ReefAgentBackend.provision(root / "harness")
                process = subprocess.Popen([sys.executable, "-B", "-m", "tests.brains._harness_recovery_fixture",
                    str(root), phase], cwd=Path(__file__).resolve().parents[2],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                try:
                    deadline = time.monotonic() + 8
                    while not (root / "barrier.txt").exists() and time.monotonic() < deadline:
                        if process.poll() is not None:
                            self.fail(str(process.communicate()))
                        time.sleep(.01)
                    self.assertTrue((root / "barrier.txt").exists())
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.communicate(timeout=5)
                backend, call = recovery_fixture(root)
                result = backend.resume(replace(call, operation_id="b" * 32), self.events.append, self.guard)
                self.assertEqual(result.state, "completed")
                effects = (root / "effects.jsonl").read_text().splitlines()
                self.assertEqual(len(effects), 1)
                self.assertEqual(json.loads(effects[0])["value"], "once")
                self.assertEqual(len((root / "models.jsonl").read_text().splitlines()), 2)

    def test_interrupt_at_tool_intent_still_blocks_known_unsent_dispatch(self):
        adapter = self.counter()
        model = ScriptedModel(choose("counter.add", {"amount": 12}))
        backend = None

        def checkpoint(event):
            if event == "tool_intent":
                backend.interrupt(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)

        backend = self.backend(model, checkpoint=checkpoint)
        result = backend.submit(self.call, "Interrupt before dispatch.", self.events.append, self.guard)
        self.assertEqual(result.state, "cancelled")
        self.assertEqual(adapter.dispatches, [])

    def test_revoked_lookup_retains_unknown_effect_without_reexecution(self):
        policy = {"lookup": True}
        adapter = self.counter(lambda context, capability, action, *args: action != "lookup" or policy["lookup"])
        adapter.uncertain = True
        model = ScriptedModel(choose("counter.add", {"amount": 6}))
        backend = self.backend(model)
        self.assertEqual(backend.submit(self.call, "Preserve original effect.", self.events.append,
                                       self.guard).state, "unknown")
        policy["lookup"] = False
        self.assertEqual(backend.resume(replace(self.call, operation_id="b" * 32), self.events.append,
                                        self.guard).state, "unknown")
        self.assertEqual(adapter.total, 6)
        self.assertEqual(adapter.lookups, [])
        self.assertEqual(len(adapter.dispatches), 1)

    def test_known_lookup_of_pending_original_is_not_terminal_evidence(self):
        class AsyncCounter(CounterAdapter):
            state = "unknown"

            def lookup(self, operation_id):
                self.lookups.append(operation_id)
                return Outcome("known", {"operation_state": self.state, "total": self.total})

            def operation_complete(self, operation_id, outcome):
                return outcome.get("result", {}).get("operation_state") == "completed"

        adapter = AsyncCounter(self.member_context)
        adapter.uncertain = True
        self.session = Session(self.member_context, [adapter], authorize=lambda *args: True)
        model = ScriptedModel(choose("counter.add", {"amount": 8}), final("Eight, after confirmation"))
        backend = self.backend(model)
        self.assertEqual(backend.submit(self.call, "Reconcile until terminal.", self.events.append,
                                        self.guard).state, "unknown")
        child = adapter.dispatches[0]
        for state in ("unknown", "running", "queued"):
            adapter.state = state
            result = backend.resume(replace(self.call, operation_id=uuid4().hex), self.events.append, self.guard)
            self.assertEqual(result.state, "unknown")
            self.assertEqual(len(model.requests), 1)
            self.assertEqual(backend.inspect(self.call)["calls"][0]["phase"], "dispatched")
        adapter.state = "completed"
        result = backend.resume(replace(self.call, operation_id=uuid4().hex), self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(adapter.dispatches, [child])
        self.assertEqual(adapter.lookups, [child] * 4)

    def test_known_dispatch_with_pending_operation_state_stops_for_reconciliation(self):
        class AsyncCounter(CounterAdapter):
            def execute(self, action, arguments, operation_id):
                super().execute(action, arguments, operation_id)
                return Outcome("known", {"operation_state": "running", "total": self.total})

            def operation_complete(self, operation_id, outcome):
                return outcome.get("result", {}).get("operation_state") == "completed"

        adapter = AsyncCounter(self.member_context)
        self.session = Session(self.member_context, [adapter], authorize=lambda *args: True)
        model = ScriptedModel(choose("counter.add", {"amount": 6}))
        result = self.backend(model).submit(self.call, "Wait for the operation.", self.events.append, self.guard)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(adapter.total, 6)

    def test_mutating_adapter_without_terminal_evidence_hook_stays_unknown(self):
        adapter = self.counter()
        adapter.operation_complete = None
        model = ScriptedModel(choose("counter.add", {"amount": 4}))
        backend = self.backend(model)
        result = backend.submit(self.call, "Require terminal evidence.", self.events.append, self.guard)
        self.assertEqual(result.state, "unknown")
        result = backend.resume(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(adapter.total, 4)
        self.assertEqual(len(adapter.dispatches), 1)

    def test_interrupt_before_first_turn_record_survives_backend_restart(self):
        model = ScriptedModel()
        backend = self.backend(model)
        result = backend.interrupt(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(result.reason, "interruption_recorded")
        self.assertIsNone(backend.inspect(self.call))
        restarted = self.backend(model)
        result = restarted.submit(self.call, "Never start cancelled work.", self.events.append, self.guard)
        self.assertEqual(result.state, "cancelled")
        self.assertEqual(model.requests, [])

    def test_interrupt_at_model_intent_prevents_inference_dispatch(self):
        model = ScriptedModel()
        backend = None

        def checkpoint(event):
            if event == "model_intent":
                backend.interrupt(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)

        backend = self.backend(model, checkpoint=checkpoint)
        result = backend.submit(self.call, "Cancel before inference.", self.events.append, self.guard)
        self.assertEqual(result.state, "cancelled")
        self.assertEqual(model.requests, [])

    def test_version_one_journal_migrates_without_losing_original_evidence(self):
        model = ScriptedModel(final("Original durable answer"))
        backend = self.backend(model)
        self.assertEqual(backend.submit(self.call, "Complete an old-format turn.", self.events.append,
                                       self.guard).state, "completed")
        # The version-one fixture predates independent cancellation records.
        with closing(sqlite3.connect(self.root / "harness.sqlite", isolation_level=None)) as db:
            db.execute("DROP TABLE interruptions")
            db.execute("PRAGMA user_version=1")
        restarted = self.backend(model)
        result = restarted.resume(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(model.requests), 1)
        self.assertEqual(restarted.inspect(self.call)["final"], "Original durable answer")
        later = replace(self.call, turn_id="c" * 32, operation_id="c" * 32)
        restarted.interrupt(replace(later, operation_id="d" * 32), self.events.append, self.guard)
        self.assertEqual(restarted.submit(later, "Cancelled after migration.", self.events.append,
                                         self.guard).state, "cancelled")

    def _pin_old_timeout(self):
        from dataclasses import asdict
        from reef._foundation import canonical, digest

        legacy = replace(self.call, connection=replace(self.connection, options={"timeout_seconds": .04}))
        # Older standalone harnesses accepted 10–49 ms and persisted these
        # options in the connection fingerprint as well as the turn settings.
        with closing(sqlite3.connect(self.root / "harness.sqlite")) as db, db:
            saved = json.loads(db.execute("SELECT document FROM turns").fetchone()[0])
            saved["connection_hash"] = digest(asdict(legacy.connection))
            saved["settings"]["timeout_seconds"] = .04
            db.execute("UPDATE turns SET document=?", (canonical(saved),))
        return legacy

    def test_old_short_timeout_allows_only_the_original_receipt(self):
        model = ScriptedModel(final("Saved before upgrade"))
        self.backend(model).submit(self.call, "Original", self.events.append, self.guard)
        legacy = self._pin_old_timeout()
        reopened = self.backend(model)
        for reply in (reopened.resume(legacy, self.events.append, self.guard),
                      reopened.submit(legacy, "Original", self.events.append, self.guard)):
            self.assertEqual((reply.state, reply.usage), ("completed", {"input_tokens": 4, "output_tokens": 2}))
        self.assertEqual(reopened.inspect(legacy)["settings"]["timeout_seconds"], .04)
        other = replace(legacy, turn_id="b" * 32, operation_id="b" * 32)
        changed = replace(legacy, connection=replace(self.connection, options={"timeout_seconds": .03}))
        with self.assertRaises(ValueError):
            reopened.submit(other, "New", self.events.append, self.guard)
        with self.assertRaises(ValueError):
            reopened.resume(changed, self.events.append, self.guard)
        self.assertEqual(len(model.requests), 1)

    def test_a_busy_legacy_turn_requires_the_same_options_for_resume_and_interrupt(self):
        model = ScriptedModel(final("Saved"))
        backend = self.backend(model)
        backend.submit(self.call, "Original", self.events.append, self.guard)
        legacy = self._pin_old_timeout()
        changed = replace(legacy, connection=replace(self.connection, options={"timeout_seconds": .03}))
        with backend._lock(backend._turn_key(legacy)) as acquired:
            self.assertTrue(acquired)
            for action in (backend.resume, backend.interrupt):
                with self.subTest(action=action.__name__), self.assertRaises(ValueError):
                    action(changed, self.events.append, self.guard)
            self.assertEqual(backend.resume(legacy, self.events.append, self.guard).state, "running")
        with closing(sqlite3.connect(self.root / "harness.sqlite")) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM interruptions").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT interrupted FROM turns").fetchone()[0], 0)

    def test_an_unstarted_legacy_custom_step_keeps_its_short_timeout_on_resume(self):
        def stop(phase):
            if phase == "turn_created":
                raise RuntimeError("Paused before starting the first step")

        model = ScriptedModel(final("Resumed"))
        with self.assertRaises(RuntimeError):
            self.backend(model, checkpoint=stop).submit(self.call, "Original", self.events.append, self.guard)
        legacy = self._pin_old_timeout()
        resumed = self.backend(model).resume(legacy, self.events.append, self.guard)
        self.assertEqual(resumed.state, "completed")
        self.assertEqual([row["timeout_seconds"] for row in model.requests], [.04])


if __name__ == "__main__":
    unittest.main()
