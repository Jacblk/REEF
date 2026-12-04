"""Explicit operator rotation preserves original unknown work and fences dispatch."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import (BrainConnection, BrainManager, BrainsAdapter, ModelStepError,
                         ProtocolRegistry, ReefAgentBackend)
from reef.capabilities import Context, Session
from reef.members import MemberRegistry
from tests.brains.test_harness import CounterAdapter, ScriptedModel, choose, final


class RotationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-rotation-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.allowed = True
        self.authorize = lambda *args: self.allowed
        MemberRegistry.provision(self.root / "members")
        self.members = MemberRegistry(self.root / "members", authorize=self.authorize)
        self.context = Context("operator", "members:" + self.members.config["registry_id"], str(uuid4()))
        created = self.members.execute(self.context, "create", {"name": "Existing member",
            "initial_note": "Keep the original identity.", "storage_bytes": 1048576,
            "retention_seconds": 3600}, uuid4().hex)
        self.member_id = created.result["member"]["member_id"]
        self.member_context = Context(self.member_id, self.context.scope, self.context.guest_boot)
        self.tools = Session(self.member_context, [], authorize=self.authorize)
        BrainManager.provision(self.root / "brains")
        ReefAgentBackend.provision(self.root / "harness")
        self.model = ScriptedModel()
        self.session_calls = []

        def sessions(call):
            self.session_calls.append(call)
            return self.tools

        self.backend = ReefAgentBackend(self.root / "harness", model=self.model, sessions=sessions)
        self.protocols = ProtocolRegistry()
        self.protocols.register("reef_agent", "1", "reef_loop", self.backend)
        self.old_connection = BrainConnection("original", 1, "fixture", "none", None,
            "reef_agent", "1", "reef_loop", "local", model="original-model",
            options={"timeout_seconds": 5}, capabilities=("resume", "interrupt", "usage"))
        self.new_connection = replace(self.old_connection, connection_id="replacement", model="next-model",
                                      options={"timeout_seconds": 5, "reasoning_effort": "xhigh"})
        self.managers = []
        self.release = threading.Event()
        self.addCleanup(self.close)
        self.session = self.reopen()
        bound = self.session.execute("brains", self.command("bind", connection_id="original", revision=1,
                                                             expected_generation=0))
        self.assertEqual(bound["status"], "known", bound)
        opened = self.session.execute("brains", self.command("open", generation=1))
        self.wait(self.session, opened["operation"], "ready")

    def close(self):
        self.release.set()
        for manager in self.managers:
            manager.close()

    def reopen(self, *, context=None, **options):
        manager = BrainManager(self.root / "brains", members=self.members,
            connections=[self.old_connection, self.new_connection], protocols=self.protocols,
            authorize=self.authorize, **options)
        self.managers.append(manager)
        context = context or self.context
        return Session(context, [BrainsAdapter(context, manager)], authorize=self.authorize)

    def command(self, action, *, operation_id=None, **arguments):
        result = {"version": 1, "action": action, "arguments": {"member_id": self.member_id, **arguments}}
        if action not in {"read", "events"}:
            result["operation_id"] = operation_id or uuid4().hex
        return result

    def wait(self, session, reference, state):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            observed = session.lookup(reference)
            if observed.get("result", {}).get("operation_state") == state:
                return observed
            time.sleep(.005)
        self.fail("Original operation did not reach " + state + ": " + repr(observed))

    @staticmethod
    def uncertain(request):
        raise ModelStepError("model_stream_unconfirmed", uncertain=True)

    def unknown(self):
        self.model.steps.append(self.uncertain)
        command = self.command("submit", generation=1, prompt="Original uncertain objective")
        submitted = self.session.execute("brains", command)
        observed = self.wait(self.session, submitted["operation"], "unknown")
        return command, observed

    def rotation(self, **changes):
        return self.command("rotate", connection_id="replacement", revision=1,
                            expected_generation=1, **changes)

    def read(self, session=None):
        return (session or self.session).execute("brains", self.command("read"))["result"]["brain"]

    def test_rotation_preserves_unknown_receipt_and_starts_a_distinct_generation(self):
        original_command, original = self.unknown()
        original_call = self.session_calls[-1]
        document = self.backend.inspect(original_call)
        sessions_before = len(self.session_calls)
        command = self.rotation()
        rotated = self.session.execute("brains", command)
        self.assertEqual(rotated["status"], "known", rotated)
        self.assertEqual(rotated["result"]["brain"]["generation"], 2)
        self.assertEqual(rotated["result"]["brain"]["connection"]["reasoning_effort"], "xhigh")
        self.assertEqual(rotated["result"]["previous_brain"], original["result"]["brain"])
        self.assertNotIn("reasoning_effort", rotated["result"]["previous_brain"]["connection"])
        self.assertEqual(rotated["result"]["previous_operation"], original["operation"])
        self.assertEqual(len(self.session_calls), sessions_before)
        self.assertEqual(len(self.model.requests), 1)
        self.assertEqual(self.backend.inspect(original_call), document)
        fresh = self.reopen()
        self.assertEqual(fresh.lookup(original["operation"]), original)
        self.assertEqual(fresh.execute("brains", original_command), original)
        self.assertEqual(fresh.execute("brains", command), rotated)
        self.assertEqual(fresh.execute("brains", self.command("resume", generation=1))["reason"],
                         "stale_generation")
        self.model.steps.append(final("A new independent task"))
        opened = fresh.execute("brains", self.command("open", generation=2))
        ready = self.wait(fresh, opened["operation"], "ready")
        self.assertNotEqual(ready["result"]["brain"]["session_id"], original["result"]["brain"]["session_id"])
        submitted = fresh.execute("brains", self.command("submit", generation=2, prompt="New objective"))
        self.wait(fresh, submitted["operation"], "completed")
        self.assertEqual(self.model.requests[-1]["model"], "next-model")
        self.assertNotIn("Original uncertain", json.dumps(self.model.requests[-1]["input_items"]))
        self.assertEqual(fresh.lookup(original["operation"]), original)
        self.assertEqual(len(self.model.requests), 2)

    def test_ordinary_bind_still_rejects_unknown_and_rotation_requires_exact_generation(self):
        self.unknown()
        ordinary = self.session.execute("brains", self.command("bind", connection_id="replacement", revision=1,
                                                                expected_generation=1))
        self.assertEqual(ordinary["reason"], "active_brain_unresolved")
        stale = self.rotation()
        stale["arguments"]["expected_generation"] = 2
        with patch.object(self.backend, "fence", wraps=self.backend.fence) as fence:
            self.assertEqual(self.session.execute("brains", stale)["reason"], "stale_generation")
            fence.assert_not_called()
        self.assertEqual(self.read()["generation"], 1)

    def test_member_and_revoked_operator_cannot_fence_or_rotate(self):
        self.unknown()
        member_session = self.reopen(context=self.member_context)
        with patch.object(self.backend, "fence", wraps=self.backend.fence) as fence:
            self.assertEqual(member_session.execute("brains", self.rotation())["reason"], "management_required")
            self.allowed = False
            self.assertEqual(self.session.execute("brains", self.rotation())["reason"], "not_authorized")
            self.allowed = True
            fence.assert_not_called()
        self.assertEqual(self.read()["generation"], 1)

    def test_rotation_requires_strict_affirmative_fencing_from_the_registered_adapter(self):
        self.unknown()
        for hook, expected in ((None, "runtime_fencing_unsupported"),
                               (lambda *args, **kwargs: 1, "runtime_not_quiescent")):
            with self.subTest(expected=expected), patch.object(self.backend, "fence", hook):
                self.assertEqual(self.session.execute("brains", self.rotation())["reason"], expected)
        self.assertEqual(self.read()["generation"], 1)

    def test_missing_harness_journal_cannot_be_treated_as_stopped_work(self):
        with patch.object(self.backend, "submit", side_effect=RuntimeError("Lost before original journal")):
            submitted = self.session.execute("brains", self.command("submit", generation=1, prompt="Lost turn"))
            self.wait(self.session, submitted["operation"], "unknown")
        result = self.session.execute("brains", self.rotation())
        self.assertEqual(result["reason"], "runtime_not_quiescent")
        self.assertEqual(self.read()["generation"], 1)
        self.assertEqual(self.model.requests, [])

    def test_uncertain_guest_effect_blocks_rotation_without_lookup_or_reexecution(self):
        counter = CounterAdapter(self.member_context)
        counter.uncertain = True
        self.tools = Session(self.member_context, [counter], authorize=self.authorize)
        self.model.steps.append(choose("counter.add", {"amount": 7}))
        submitted = self.session.execute("brains", self.command("submit", generation=1, prompt="Count once"))
        original = self.wait(self.session, submitted["operation"], "unknown")
        before = len(self.session_calls)
        result = self.session.execute("brains", self.rotation())
        self.assertEqual(result["reason"], "runtime_not_quiescent")
        self.assertEqual(len(self.session_calls), before)
        self.assertEqual(counter.total, 7)
        self.assertEqual(len(counter.dispatches), 1)
        self.assertEqual(counter.lookups, [])
        self.assertEqual(self.session.lookup(original["operation"]), original)

    def test_live_local_worker_cannot_be_rotated_from_another_manager(self):
        entered = threading.Event()

        def blocked(request):
            entered.set()
            if not self.release.wait(5):
                raise AssertionError("Fixture barrier expired")
            return self.uncertain(request)

        self.model.steps.append(blocked)
        submitted = self.session.execute("brains", self.command("submit", generation=1, prompt="Still running"))
        self.assertTrue(entered.wait(2))
        fresh = self.reopen()
        self.assertEqual(self.read(fresh)["state"], "unknown")
        self.assertEqual(fresh.execute("brains", self.rotation())["reason"], "rotation_requires_settled_unknown")
        self.assertFalse(self.backend.fence(self.session_calls[-1], guard=lambda *args: True))
        self.release.set()
        self.wait(self.session, submitted["operation"], "unknown")
        self.assertEqual(fresh.execute("brains", self.rotation())["status"], "known")

    def test_pending_original_control_blocks_rotation(self):
        self.unknown()
        entered = threading.Event()

        def checkpoint(event):
            if event == "dispatch_intent":
                entered.set()
                if not self.release.wait(5):
                    raise AssertionError("Fixture barrier expired")

        control = self.reopen(checkpoint=checkpoint)
        resumed = control.execute("brains", self.command("resume", generation=1))
        self.assertTrue(entered.wait(2))
        self.assertEqual(self.session.execute("brains", self.rotation())["reason"], "control_operation_pending")
        self.release.set()
        self.wait(control, resumed["operation"], "unknown")
        self.assertEqual(self.session.execute("brains", self.rotation())["status"], "known")

    def test_loss_after_durable_fence_does_not_change_original_result_and_retry_is_idempotent(self):
        _, original = self.unknown()
        command = self.rotation()

        def crash(event):
            if event == "turn_fenced":
                raise RuntimeError("Lost after local fence")

        with patch.object(self.backend, "checkpoint", crash):
            result = self.session.execute("brains", command)
        self.assertEqual(result["reason"], "runtime_fence_unavailable")
        self.assertEqual(self.read()["generation"], 1)
        self.assertEqual(self.session.lookup(original["operation"]), original)
        result = self.reopen().execute("brains", command)
        self.assertEqual(result["status"], "known", result)
        self.assertEqual(self.reopen().execute("brains", command), result)
        self.assertEqual(self.session.lookup(original["operation"]), original)
        self.assertEqual(len(self.model.requests), 1)

    def test_revocation_after_fence_prevents_new_binding(self):
        _, original = self.unknown()
        fence = self.backend.fence

        def revoke(call, *, guard):
            result = fence(call, guard=guard)
            self.allowed = False
            return result

        with patch.object(self.backend, "fence", revoke):
            result = self.session.execute("brains", self.rotation())
        self.allowed = True
        self.assertEqual(result["reason"], "not_authorized")
        self.assertEqual(self.read()["generation"], 1)
        self.assertEqual(self.session.lookup(original["operation"]), original)

    def test_old_callbacks_and_argument_conflicts_cannot_modify_the_new_generation(self):
        callbacks = {}
        submit = self.backend.submit

        def capture(call, prompt, emit, guard):
            callbacks.update(emit=emit, guard=guard)
            return submit(call, prompt, emit, guard)

        with patch.object(self.backend, "submit", capture):
            _, original = self.unknown()
        command = self.rotation()
        rotated = self.session.execute("brains", command)
        self.assertEqual(rotated["status"], "known", rotated)
        self.assertFalse(callbacks["guard"]("model_request", {"model": "original-model"}))
        with self.assertRaisesRegex(PermissionError, "Stale runtime event"):
            callbacks["emit"]({"kind": "output", "text": "Late old-generation text"})
        events = self.session.execute("brains", self.command("events", generation=1, cursor=0, limit=32))
        self.assertEqual(events["result"]["events"], [])
        changed = {**command, "arguments": {**command["arguments"], "connection_id": "original"}}
        self.assertEqual(self.session.execute("brains", changed)["reason"], "operation_conflict")
        self.assertEqual(self.session.lookup(original["operation"]), original)
        self.assertEqual(self.read()["generation"], 2)

    def test_removed_member_retains_readable_unknown_audit_but_cannot_dispatch(self):
        self.model.steps.append(final("Retained original event"))
        completed = self.session.execute("brains", self.command("submit", generation=1, prompt="Initial task"))
        self.wait(self.session, completed["operation"], "completed")
        _, original = self.unknown()
        events_command = self.command("events", generation=1, cursor=0, limit=32)
        events = self.session.execute("brains", events_command)
        removed = self.members.execute(self.context, "remove", {"member_id": self.member_id}, uuid4().hex)
        self.assertEqual(removed.status, "known", removed)
        self.assertEqual(removed.result["member"]["identity_state"], "removed")
        fresh = self.reopen()
        self.assertEqual(self.read(fresh), original["result"]["brain"])
        self.assertEqual(fresh.lookup(original["operation"]), original)
        self.assertEqual(fresh.execute("brains", events_command), events)
        commands = [self.rotation(), self.command("bind", connection_id="replacement", revision=1,
                                                  expected_generation=1),
                    self.command("submit", generation=1, prompt="Never dispatch after removal")]
        commands.extend(self.command(action, generation=1) for action in ("open", "resume", "interrupt"))
        for command in commands:
            with self.subTest(action=command["action"]):
                self.assertEqual(fresh.execute("brains", command)["reason"], "member_unavailable")
        self.assertEqual(len(self.model.requests), 2)

    def test_removal_revokes_inflight_dispatch_and_late_events_without_erasing_the_outcome(self):
        entered, callbacks = threading.Event(), {}
        submit = self.backend.submit

        def blocked(request):
            entered.set()
            if not self.release.wait(5):
                raise AssertionError("Fixture barrier expired")
            return self.uncertain(request)

        def capture(call, prompt, emit, guard):
            callbacks.update(emit=emit, guard=guard)
            return submit(call, prompt, emit, guard)

        self.model.steps.append(blocked)
        with patch.object(self.backend, "submit", capture):
            submitted = self.session.execute("brains", self.command("submit", generation=1, prompt="Pending reply"))
            self.assertTrue(entered.wait(2))
            removed = self.members.execute(self.context, "remove", {"member_id": self.member_id}, uuid4().hex)
            self.assertEqual(removed.status, "known", removed)
            self.assertFalse(callbacks["guard"]("model_request", {"model": "original-model"}))
            with self.assertRaises(ValueError):
                callbacks["emit"]({"kind": "output", "text": "Removed member output"})
            self.release.set()
            original = self.wait(self.session, submitted["operation"], "unknown")
        fresh = self.reopen()
        self.assertEqual(fresh.lookup(original["operation"]), original)
        self.assertEqual(self.read(fresh)["state"], "unknown")
        events = fresh.execute("brains", self.command("events", generation=1, cursor=0, limit=32))
        self.assertEqual(events["result"]["events"], [])


if __name__ == "__main__":
    unittest.main()
