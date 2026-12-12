"""Core may continue past missing guest evidence without retrying a tool."""

from dataclasses import replace
import json
import unittest

from reef.capabilities import Session
from reef.capabilities.contracts import CommandSpec, Field, Outcome
from tests.brains import test_harness as fixtures


class GuestWorkspace:
    name, version = "workspace", 1
    commands = {
        "run": CommandSpec("Run a guest command.", {"command": Field(list)}, mutating=True),
        "list": CommandSpec("List guest files.", {}),
    }

    def __init__(self, context):
        self.context = context
        self.dispatches = []
        self.lookups = []
        self.reply = Outcome("unknown", reason="lost_reply")

    def execute(self, action, arguments, operation_id):
        self.dispatches.append(operation_id)
        return self.reply

    def lookup(self, operation_id):
        self.lookups.append(operation_id)
        return Outcome("unknown", reason="journal_unavailable")


class GuestEvidenceTests(unittest.TestCase):
    backend = fixtures.HarnessTests.backend

    def setUp(self):
        fixtures.HarnessTests.setUp(self)
        self.guest = GuestWorkspace(self.member_context)
        self.session = Session(self.member_context, [self.guest], authorize=lambda *args: True)
        self.model = fixtures.ScriptedModel(fixtures.choose("workspace.run", {"command": ["effect"]}),
                                            fixtures.final("Outcome unavailable."))

    def test_lost_reply_settles_host_dispatch_but_keeps_guest_effect_unknown(self):
        notifications = []
        backend = self.backend(self.model, guest_workspace=True,
            dispatch_result=lambda call, kind, op, state: notifications.append((kind, op, state)))
        result = backend.submit(self.call, "Run once.", self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        observed = json.loads(self.model.requests[1]["input_items"][-1]["output"])
        self.assertEqual(observed["status"], "unknown")
        operation_id = observed["operation"]["operation_id"]
        self.assertEqual(self.guest.dispatches, [operation_id])
        self.assertEqual(self.guest.lookups, [])
        self.assertEqual(backend.inspect(self.call)["calls"][0]["result"], observed)
        self.assertIn(("tool", operation_id, "settled"), notifications)
        self.assertEqual(self.backend(self.model, guest_workspace=True).resume(
            self.call, self.events.append, self.guard).state, "completed")
        self.assertEqual(self.guest.dispatches, [operation_id])
        self.assertEqual(len(self.model.requests), 2)

    def test_nonterminal_reply_does_not_turn_into_success(self):
        self.guest.reply = Outcome("known", {"operation_state": "running", "partial": "private"})
        backend = self.backend(self.model, guest_workspace=True)
        result = backend.submit(self.call, "Run once.", self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        observed = json.loads(self.model.requests[1]["input_items"][-1]["output"])
        self.assertEqual((observed["status"], observed["result"]), ("unknown", None))
        self.assertEqual(self.guest.dispatches, [observed["operation"]["operation_id"]])

    def test_policy_excludes_host_workspaces_and_other_capabilities(self):
        strict = self.backend(self.model)
        self.assertEqual(strict.submit(self.call, "Run once.", self.events.append, self.guard).state, "unknown")
        self.assertEqual(len(self.model.requests), 1)
        counter = fixtures.HarnessTests.counter(self)
        counter.uncertain = True
        model = fixtures.ScriptedModel(fixtures.choose("counter.add", {"amount": 1}))
        other = self.backend(model, guest_workspace=True)
        self.assertEqual(other.submit(replace(self.call, operation_id="b" * 32, turn_id="b" * 32),
            "Add once.", self.events.append, self.guard).state, "unknown")
        self.assertEqual(len(model.requests), 1)

    def _crash(self, phase):
        def exit_at(event):
            if event == phase:
                raise SystemExit("Core exited")

        with self.assertRaises(SystemExit):
            self.backend(self.model, guest_workspace=True, checkpoint=exit_at).submit(
                self.call, "Run once.", self.events.append, self.guard)

    def test_resume_with_missing_journal_never_resends_mutation(self):
        self._crash("tool_returned")
        backend = self.backend(self.model, guest_workspace=True)
        result = backend.resume(self.call, self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        observed = json.loads(self.model.requests[1]["input_items"][-1]["output"])
        self.assertEqual(observed["status"], "unknown")
        self.assertEqual(self.guest.dispatches, [observed["operation"]["operation_id"]])
        self.assertEqual(self.guest.lookups, self.guest.dispatches)

    def test_resume_after_lost_query_does_not_require_operation_reference(self):
        self.model = fixtures.ScriptedModel(fixtures.choose("workspace.list", {}), fixtures.final("Unknown."))
        self._crash("tool_returned")
        backend = self.backend(self.model, guest_workspace=True)
        result = backend.resume(self.call, self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        observed = json.loads(self.model.requests[1]["input_items"][-1]["output"])
        self.assertEqual((observed["status"], observed["operation"]), ("unknown", None))
        self.assertEqual(self.guest.dispatches, [None])
        self.assertEqual(self.guest.lookups, [])

    def test_resume_after_intent_does_not_create_an_effect_or_claim_admission(self):
        self._crash("tool_intent")
        reports = []
        backend = self.backend(self.model, guest_workspace=True,
            dispatch_result=lambda call, kind, op, state: reports.append(kind))
        result = backend.resume(self.call, self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(self.guest.dispatches, [])
        self.assertEqual(self.guest.lookups, [])
        self.assertNotIn("tool", reports)
        self.assertEqual(json.loads(self.model.requests[1]["input_items"][-1]["output"])["status"], "unknown")

    def test_interrupt_after_crash_cancels_only_the_turn_even_without_the_guest(self):
        self._crash("tool_returned")
        reports = []
        self.session = None
        backend = self.backend(self.model, guest_workspace=True,
            dispatch_result=lambda call, kind, op, state: reports.append((kind, op, state)))
        result = backend.interrupt(self.call, self.events.append, self.guard)
        self.assertEqual(result.state, "cancelled")
        self.assertEqual(backend.inspect(self.call)["calls"][0]["result"]["status"], "unknown")
        self.assertEqual(self.guest.lookups, [])
        self.assertEqual(len(self.guest.dispatches), 1)
        self.assertEqual(reports, [("tool", self.guest.dispatches[0], "settled")])
        self.assertEqual(len(self.model.requests), 1)
