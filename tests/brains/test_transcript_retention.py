"""Ordinary chat working copies expire without replaying original effects."""

from dataclasses import replace
import json
import threading
import time
import unittest

from reef.brains import BackendResult, BrainManager, ModelStepError, ReefAgentBackend
from reef.capabilities import Session
from tests.brains import test_harness as harness_fixtures
from tests.brains import test_manager as manager_fixtures
from tests.brains import test_memory_context as memory_fixtures


class OrdinaryContext(memory_fixtures.MemoryContext):
    def __init__(self, expiry=20):
        super().__init__()
        self.expiry = expiry
        self.source = "chat:" + "1" * 32 + ":" + "2" * 32 + ":1:" + "3" * 64
        self.context_dependencies = []

    def prepare(self, call, session):
        result = super().prepare(call, session)
        if self.expiry is not None:
            result["manifest"]["eligible_dependencies"].append(self.source)
            result["manifest"]["selection"][0]["dependencies"].append(self.source)
        return result

    def prepare_for_context(self, call, session, dependencies):
        self.context_dependencies.append(list(dependencies))
        return self.prepare(call, session)

    def transcript_deadline(self, call, session, dependencies):
        return self.expiry if self.source in dependencies else None


class HarnessTranscriptTests(unittest.TestCase):
    def setUp(self):
        memory_fixtures.MemoryContextTests.setUp(self)
        self.now = [10.0]
        self.memory = OrdinaryContext()

    def backend(self, model, **options):
        return ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session,
                                clock=lambda: self.now[0], memory_context=self.memory, **options)

    def submit(self, backend, call=None, prompt="Private chat input"):
        return backend.submit(call or self.call, prompt, self.events.append, lambda *args: True)

    def test_completed_chat_body_expires_but_identity_usage_and_terminal_state_survive(self):
        model = memory_fixtures.GuardedModel(harness_fixtures.final("Private chat answer"))
        backend = self.backend(model)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(backend.inspect(self.call)["transcript_expires"], 20)
        self.assertEqual(ReefAgentBackend.expire_transcripts(self.root, now=19), [])
        self.now[0] = 20
        expired = ReefAgentBackend.expire_transcripts(self.root, now=20)
        self.assertEqual(expired, [{"member_id": "member", "operation_id": "a" * 32}])
        document = backend.inspect(self.call)
        self.assertEqual(document["state"], "completed")
        self.assertEqual(document["usage"], {"input_tokens": 4, "output_tokens": 2})
        self.assertEqual(document["steps"][0]["phase"], "completed")
        self.assertEqual(document["steps"][0].get("usage"), document["usage"])
        for secret in ("Private chat input", "Private chat answer", "cedar"):
            self.assertNotIn(secret, json.dumps(document))
            self.assertNotIn(secret.encode(), (self.root / "harness.sqlite").read_bytes())
        self.events.clear()
        result = backend.resume(replace(self.call, operation_id="b" * 32), self.events.append, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertEqual(self.events, [])
        self.assertEqual(len(model.requests), 1)

        stopped = backend.interrupt(replace(self.call, operation_id="d" * 32),
                                    self.events.append, lambda *args: True)
        self.assertEqual(stopped.state, "completed")
        self.assertEqual(backend.inspect(self.call)["state"], "completed")
        self.assertEqual(len(model.requests), 1)

    def test_terminal_clear_keeps_only_numeric_usage_with_the_dispatch(self):
        self.memory.clear_terminal_content = True
        answer = harness_fixtures.final("Private chat answer")
        answer.update(usage={"input_tokens": 15}, response_id="private-response-id")
        model = memory_fixtures.GuardedModel(answer)
        self.assertEqual(self.submit(self.backend(model)).state, "completed")
        saved = self.backend(model).inspect(self.call)
        self.assertTrue(saved["content_cleared"])
        step, = saved["steps"]
        self.assertEqual(step.get("usage"), {"input_tokens": 15})
        self.assertEqual(step["dispatch_state"], "settled")
        for body in ("Private chat answer", "private-response-id", "Private chat input", "cedar"):
            self.assertNotIn(body, json.dumps(saved))
        self.assertEqual(len(model.requests), 1)

    def test_cleared_truncation_receipt_preserves_the_reason_without_the_partial_action(self):
        self.memory.clear_terminal_content = True
        answer = harness_fixtures.final("Private partial answer")
        answer.update(status="incomplete", stop_reason="max_output_tokens", response_id="private-response-id")
        answer["output"].append({"type": "function_call", "arguments": "private-arguments"})
        model = memory_fixtures.GuardedModel(answer)
        self.assertEqual(self.submit(self.backend(model)).reason, "output_truncated")
        saved = self.backend(model).inspect(self.call)
        self.assertTrue(saved["content_cleared"])
        step, = saved["steps"]
        self.assertEqual((step["status"], step["stop_reason"]), ("incomplete", "max_output_tokens"))
        self.assertEqual(step["usage"], {"input_tokens": 4, "output_tokens": 2})
        self.assertEqual(saved["calls"], [])
        for field in ("private-response-id", "Private partial answer", "private-arguments", "Private chat input"):
            self.assertNotIn(field, json.dumps(saved))
        self.assertEqual(len(model.requests), 1)

    def test_inflight_result_cannot_restore_swept_body_or_release_the_original_turn(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def delayed(request):
            entered.set()
            if not release.wait(5):
                raise AssertionError("Model barrier expired")
            return harness_fixtures.final("Late private response")

        model = memory_fixtures.GuardedModel(delayed)
        backend = self.backend(model)
        results = []
        worker = threading.Thread(target=lambda: results.append(self.submit(backend)))
        worker.start()
        self.assertTrue(entered.wait(3))
        self.now[0] = 20
        ReefAgentBackend.expire_transcripts(self.root, now=20)
        release.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0].state, "held")
        document = backend.inspect(self.call)
        self.assertTrue(document["transcript_expired"])
        self.assertNotIn("Late private response", json.dumps(document))
        self.assertEqual(document["steps"][0]["dispatch_state"], "settled")
        self.assertEqual(backend.resume(replace(self.call, operation_id="b" * 32),
            self.events.append, lambda *args: True).state, "held")
        self.assertEqual(self.events, [])
        self.assertEqual(len(model.requests), 1)
        stopped = backend.interrupt(replace(self.call, operation_id="d" * 32),
                                    self.events.append, lambda *args: True)
        self.assertEqual(stopped.state, "cancelled")
        self.assertEqual(backend.inspect(self.call)["state"], "cancelled")
        self.assertEqual(len(model.requests), 1)

    def test_invalidated_chat_source_scrubs_before_its_time_deadline(self):
        model = memory_fixtures.GuardedModel(harness_fixtures.final("Source-derived private answer"))
        backend = self.backend(model)
        self.submit(backend)
        observed = []
        expired = ReefAgentBackend.expire_transcripts(self.root, now=11,
            source_valid=lambda member, token: observed.append((member, token)) or False)
        self.assertEqual(len(expired), 1)
        self.assertEqual(observed, [("member", self.memory.source)])
        self.assertNotIn("Source-derived", json.dumps(backend.inspect(self.call)))

    def test_expiry_at_final_model_guard_prevents_the_external_request(self):
        sends = []
        clock = self.now
        class Model:
            def step(self, **request):
                clock[0] = 20
                if not request["guard"]("model_request", {}):
                    raise ModelStepError("permission_denied")
                sends.append(request)
                return harness_fixtures.final("Should not send")
        backend = self.backend(Model())
        self.assertEqual(self.submit(backend).state, "held")
        self.assertEqual(sends, [])
        self.assertTrue(backend.inspect(self.call)["transcript_expired"])

    def test_tool_result_after_expiry_keeps_original_effect_identity_without_body(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        class Counter(harness_fixtures.CounterAdapter):
            def execute(self, action, arguments, operation_id):
                result = super().execute(action, arguments, operation_id)
                entered.set()
                if not release.wait(5):
                    raise AssertionError("Tool barrier expired")
                return result
        counter = Counter(self.member_context)
        self.session = Session(self.member_context, [counter], authorize=lambda *args: True)
        model = memory_fixtures.GuardedModel(harness_fixtures.choose("counter.add", {"amount": 7},
                                            call_id="untrusted-secret-829"))
        backend = self.backend(model)
        results = []
        worker = threading.Thread(target=lambda: results.append(self.submit(backend)))
        worker.start()
        self.assertTrue(entered.wait(3))
        self.now[0] = 20
        ReefAgentBackend.expire_transcripts(self.root, now=20)
        release.set()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0].state, "held")
        document = backend.inspect(self.call)
        effect = document["calls"][0]
        self.assertEqual(effect["operation_id"], counter.dispatches[0])
        self.assertEqual(effect["reference"]["operation_id"], counter.dispatches[0])
        self.assertEqual(effect["phase"], "complete")
        self.assertEqual(effect["arguments"], "{}")
        self.assertNotIn("untrusted-secret-829", json.dumps(document))
        self.assertEqual(effect["result"], {"status": "known"})
        self.assertEqual(counter.total, 7)
        self.assertEqual(len(model.requests), 1)

    def test_independent_ordinary_turn_has_no_seven_day_elapsed_deadline(self):
        self.memory.expiry = None
        def after_eight_days(request):
            self.now[0] += 8 * 86400
            return harness_fixtures.final("Independent work completed")
        model = memory_fixtures.GuardedModel(after_eight_days)
        backend = self.backend(model, execution_limits={"max_elapsed_seconds": None, "max_model_steps": None})
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertIsNone(backend.inspect(self.call)["transcript_expires"])
        self.assertEqual(ReefAgentBackend.expire_transcripts(self.root, now=self.now[0]), [])

    def test_legacy_synthetic_turn_is_not_enrolled_or_scrubbed(self):
        memory = memory_fixtures.MemoryContext()
        model = memory_fixtures.GuardedModel(harness_fixtures.final("Synthetic archive remains"))
        backend = ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session,
                                   memory_context=memory, clock=lambda: self.now[0])
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(ReefAgentBackend.expire_transcripts(self.root, now=10000000), [])
        self.assertIn("Synthetic archive remains", json.dumps(backend.inspect(self.call)))

    def test_legacy_synthetic_store_does_not_receive_the_ordinary_physical_cap(self):
        memory = memory_fixtures.MemoryContext()
        model = memory_fixtures.GuardedModel(harness_fixtures.final("S" * 70000))
        backend = ReefAgentBackend(self.root, model=model, sessions=lambda call: self.session,
                                   memory_context=memory, clock=lambda: self.now[0])
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertNotIn("transcript_expires", backend.inspect(self.call))

    def test_expired_unknown_model_effect_still_cannot_be_released_by_stop(self):
        def uncertain(request):
            raise ModelStepError("model_lost", uncertain=True)
        model = memory_fixtures.GuardedModel(uncertain)
        backend = self.backend(model)
        self.assertEqual(self.submit(backend).state, "unknown")
        self.now[0] = 20
        ReefAgentBackend.expire_transcripts(self.root, now=20)
        stopped = backend.interrupt(replace(self.call, operation_id="d" * 32),
                                    self.events.append, lambda *args: True)
        self.assertEqual(stopped.state, "held")
        self.assertEqual(backend.inspect(self.call)["steps"][0]["dispatch_state"], "unknown")
        self.assertEqual(len(model.requests), 1)

    def test_local_deadline_during_a_long_reply_stops_emission_after_the_first_chunk(self):
        model = memory_fixtures.GuardedModel(harness_fixtures.final("x" * 12000))
        backend = self.backend(model)

        def expire(event):
            self.events.append(event)
            self.now[0] = 21

        backend.submit(self.call, "Private", expire, lambda *args: True)
        self.assertEqual(len(self.events), 1)
        self.assertTrue(backend.inspect(self.call)["transcript_expired"])

    def test_committed_source_revocation_during_emission_blocks_the_next_chunk(self):
        model = memory_fixtures.GuardedModel(harness_fixtures.final("y" * 12000))
        backend = self.backend(model)

        def revoke(event):
            self.events.append(event)
            ReefAgentBackend.expire_transcripts(self.root, now=11, source_valid=lambda *args: False)

        backend.submit(self.call, "Private", revoke, lambda *args: True)
        self.assertEqual(len(self.events), 1)
        self.assertTrue(backend.inspect(self.call)["transcript_expired"])

    def test_independent_turns_share_disk_without_claiming_whole_future_journals(self):
        self.memory.expiry = None
        model = memory_fixtures.GuardedModel(harness_fixtures.final("History"),
                                             harness_fixtures.final("Independent"))
        held = replace(self.call, turn_id="b" * 32, operation_id="b" * 32)
        fresh = replace(self.call, turn_id="c" * 32, operation_id="c" * 32)
        backend = self.backend(model, dispatch_admission=lambda call, *_: call != held)
        self.assertEqual(self.submit(backend).state, "completed")
        self.assertEqual(self.submit(backend, held).state, "held")
        self.assertEqual(self.submit(backend, fresh).state, "completed")
        self.assertEqual(backend.inspect(held)["state"], "held")
        self.assertEqual(len(model.requests), 2)

    def test_reopen_preserves_prior_step_evidence_until_its_chat_source_expires(self):
        counter = harness_fixtures.CounterAdapter(self.member_context)
        self.session = Session(self.member_context, [counter], authorize=lambda *args: True)
        model = memory_fixtures.GuardedModel(harness_fixtures.choose("counter.add", {"amount": 7}),
                                             harness_fixtures.final("Finished"))
        secret = "Private source on first step"
        self.assertEqual(self.submit(self.backend(model), prompt=secret).state, "completed")
        reopened = self.backend(model)
        before = reopened.inspect(self.call)
        self.assertIn(secret, json.dumps(before["steps"][0]["input_items"]))
        self.assertEqual(before["steps"][0]["output"][0]["type"], "function_call")
        self.now[0] = 21
        ReefAgentBackend.expire_transcripts(self.root, now=21)
        after = reopened.inspect(self.call)
        self.assertNotIn(secret, json.dumps(after))
        self.assertNotIn(secret.encode(), (self.root / "harness.sqlite").read_bytes())
        self.assertEqual(after["calls"][0]["operation_id"], counter.dispatches[0])
        self.assertEqual(len(model.requests), 2)
        self.assertEqual(counter.total, 7)


class ManagerTranscriptTests(unittest.TestCase):
    setUp = manager_fixtures.BrainManagerTests.setUp
    close_managers = manager_fixtures.BrainManagerTests.close_managers
    open_session = manager_fixtures.BrainManagerTests.open_session
    command = manager_fixtures.BrainManagerTests.command
    bind = manager_fixtures.BrainManagerTests.bind
    wait_state = manager_fixtures.BrainManagerTests.wait_state
    open_brain = manager_fixtures.BrainManagerTests.open_brain

    def test_only_one_manager_copy_survives_completion_and_none_returns_after_expiry(self):
        now = [time.time_ns()]
        session = self.open_session(clock=lambda: now[0], transcript_retention_seconds=5)
        self.open_brain(session)
        args = {"member_id": self.member_id, "generation": 1}
        receipt = session.execute("brains", self.command("submit", {**args, "prompt": "Temporary input"}))
        self.wait_state(session, {"completed"})
        self.assertEqual((self.brain_root / "brains.sqlite").read_bytes().count(b"Reply 0"), 1)
        now[0] += 6_000_000_000
        fresh = self.open_session(clock=lambda: now[0], transcript_retention_seconds=5)
        self.assertEqual(fresh.lookup(receipt["operation"])["result"]["operation_state"], "completed")
        self.assertNotIn(b"Reply 0", (self.brain_root / "brains.sqlite").read_bytes())
        fresh.execute("brains", self.command("submit", {**args, "prompt": "New input"}))
        self.wait_state(fresh, {"completed"})
        self.assertEqual(self.backend.calls[-1][1].history, ())

    def test_expiry_can_read_a_compact_ready_receipt_after_auth_recovery(self):
        now = [time.time_ns()]
        session = self.open_session(clock=lambda: now[0], transcript_retention_seconds=5)
        self.open_brain(session)
        self.backend.mode = "auth_required"
        args = {"member_id": self.member_id, "generation": 1}
        original = session.execute("brains", self.command("submit", {**args, "prompt": "Temporary"}))
        self.wait_state(session, {"auth_required"})
        session.execute("brains", self.command("resume", args))
        self.wait_state(session, {"ready"})
        now[0] += 6_000_000_000
        result = session.lookup(original["operation"])
        self.assertEqual(result["result"]["operation_state"], "held")
        self.assertEqual(result["result"]["brain"]["reason"], "transcript_expired")

    def test_manager_clears_prompt_answer_and_event_text_after_retention(self):
        now = [time.time_ns()]
        session = self.open_session(clock=lambda: now[0], transcript_retention_seconds=5)
        self.open_brain(session)
        command = self.command("submit", {"member_id": self.member_id, "generation": 1, "prompt": "private prompt"})
        session.execute("brains", command)
        self.wait_state(session, {"completed"})
        now[0] += 6_000_000_000
        expired = BrainManager.expire_transcripts(self.brain_root, now=now[0] / 1_000_000_000)
        self.assertEqual(expired, [{"member_id": self.member_id, "operation_id": command["operation_id"]}])
        events = session.execute("brains", self.command("events", {"member_id": self.member_id,
            "generation": 1, "cursor": 0, "limit": 32}))
        self.assertNotIn("Reply 0", json.dumps(events))
        self.assertNotIn(b"private prompt", (self.brain_root / "brains.sqlite").read_bytes())
        self.assertEqual(session.execute("brains", self.command("read", {"member_id": self.member_id}))
                         ["result"]["brain"]["state"], "completed")

    def test_manager_drops_late_output_and_completion_after_inflight_expiry(self):
        now = [time.time_ns()]
        session = self.open_session(clock=lambda: now[0], transcript_retention_seconds=5)
        self.open_brain(session)
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)
        def delayed(call, prompt, emit, guard):
            emit({"kind": "output", "text": "Private early output"})
            entered.set()
            if not release.wait(5):
                raise AssertionError("Protocol barrier expired")
            emit({"kind": "output", "text": "Private late output"})
            return BackendResult("completed", session_id=call.session_id, turn_id=call.turn_id)
        self.backend.submit = delayed
        command = self.command("submit", {"member_id": self.member_id, "generation": 1, "prompt": "Private request"})
        session.execute("brains", command)
        self.assertTrue(entered.wait(3))
        now[0] += 6_000_000_000
        BrainManager.expire_transcripts(self.brain_root, now=now[0] / 1_000_000_000)
        release.set()
        self.wait_state(session, {"held"})
        for manager in self.managers:
            manager.close(wait=True)
        events = session.execute("brains", self.command("events", {"member_id": self.member_id,
            "generation": 1, "cursor": 0, "limit": 32}))
        self.assertNotIn("Private", json.dumps(events))
        resumed = session.execute("brains", self.command("resume", {"member_id": self.member_id, "generation": 1}))
        self.assertEqual(resumed["reason"], "transcript_expired")

    def test_manager_enrolls_an_independent_turn_that_later_read_chat(self):
        self.open_brain()
        command = self.command("submit", {"member_id": self.member_id, "generation": 1, "prompt": "Later chat reader"})
        self.session.execute("brains", command)
        self.wait_state(self.session, {"completed"})
        self.assertEqual(BrainManager.expire_transcripts(self.brain_root, now=time.time() + 8 * 86400), [])
        expired = BrainManager.expire_transcripts(self.brain_root,
            [{"member_id": self.member_id, "operation_id": command["operation_id"]}])
        self.assertEqual(len(expired), 1)
        self.assertNotIn(b"Later chat reader", (self.brain_root / "brains.sqlite").read_bytes())

    def test_unmarked_manager_does_not_receive_the_ordinary_physical_cap(self):
        self.open_brain()
        def output(call, prompt, emit, guard):
            for _ in range(20):
                emit({"kind": "output", "text": "S" * 4000})
            return BackendResult("completed", session_id=call.session_id, turn_id=call.turn_id)
        self.backend.submit = output
        self.session.execute("brains", self.command("submit", {
            "member_id": self.member_id, "generation": 1, "prompt": "Legacy input"}))
        self.wait_state(self.session, {"completed"})


if __name__ == "__main__":
    unittest.main()
