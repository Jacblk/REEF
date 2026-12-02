"""Codex backend acceptance through a real, bounded stdio fixture process."""

from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.brains import BrainManager, BrainsAdapter
from reef.brains.contracts import BackendCall, BrainConnection, ProtocolRegistry
from reef.brains._impl.codex_backend import CodexAppServerBackend
from reef.members import MemberRegistry, MembersAdapter


class CodexBackendTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-codex-backend-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "codex-profile"
        self.home.mkdir(mode=0o700)
        self.audit = self.root / "wire.jsonl"
        self.backend = CodexAppServerBackend()
        self.addCleanup(self.backend.close)
        self.events = []

    def call(self, mode="echo", **changes):
        connection = BrainConnection("codex", 1, "OpenAI", "oauth", "codex-managed",
            "codex_app_server", "2", "external_runtime", "local", options={
                "command": [sys.executable, "-B", "-u", str(Path(__file__).with_name("_codex_backend_fixture.py")),
                            "--mode", mode, "--audit", str(self.audit)],
                "cwd": str(self.root), "codex_home": str(self.home), "timeout_seconds": 2,
                "turn_timeout_seconds": 3}, capabilities=tuple(sorted(self.backend.capabilities)))
        return BackendCall(connection, "a" * 32, 1, None, None, "b" * 32, **changes)

    @staticmethod
    def allow(action, arguments):
        return True

    def open(self, mode="echo"):
        call = self.call(mode)
        result = self.backend.open(call, self.events.append, self.allow)
        self.assertEqual(result.state, "ready", result)
        return replace(call, session_id=result.session_id, turn_id="c" * 32, operation_id="c" * 32)

    def wire(self):
        if not self.audit.exists():
            return []
        return [json.loads(line) for line in self.audit.read_text().splitlines()]

    def test_thread_and_turn_preserve_restrictions_and_original_identity(self):
        call = self.open()
        result = self.backend.submit(call, "Hello", self.events.append, self.allow)
        self.assertEqual(result.state, "completed")
        self.assertEqual(result.turn_id, call.turn_id)
        self.assertEqual(self.events, [{"kind": "output", "text": "Hello"}])
        wire = self.wire()
        thread = next(item["params"] for item in wire if item.get("method") == "thread/start")
        self.assertEqual(thread, {"cwd": str(self.root), "sandbox": "read-only",
                                  "approvalPolicy": "never", "modelProvider": "openai"})
        turn = next(item["params"] for item in wire if item.get("method") == "turn/start")
        self.assertEqual(turn["sandboxPolicy"], {"type": "readOnly", "networkAccess": False})
        self.assertEqual(turn["approvalPolicy"], "never")
        self.assertNotIn("turnId", turn)
        self.assertTrue(all(item["params"] == {"refreshToken": False} for item in wire
                            if item.get("method") == "account/read"))

    def test_early_notifications_wait_for_the_start_response_binding(self):
        call = self.open("early")
        self.assertEqual(self.backend.submit(call, "Early", self.events.append, self.allow).state, "completed")
        self.assertEqual(self.events, [{"kind": "output", "text": "Early"}])

    def test_foreign_thread_and_turn_notifications_do_not_finish_or_emit(self):
        call = self.open("foreign")
        self.assertEqual(self.backend.submit(call, "Original", self.events.append, self.allow).state, "completed")
        self.assertEqual(self.events, [{"kind": "output", "text": "Original"}])

    def test_authentication_required_replays_only_after_explicit_login(self):
        call = self.call("auth")
        result = self.backend.open(call, self.events.append, self.allow)
        self.assertEqual(result.state, "auth_required")
        self.assertNotIn("thread/start", [item.get("method") for item in self.wire()])
        (self.home / "fixture-login").write_text("Fixture account authenticated")
        self.assertEqual(self.backend.open(call, self.events.append, self.allow).state, "ready")
        methods = [item.get("method") for item in self.wire()]
        self.assertEqual(methods.count("initialize"), 1)
        self.assertEqual(methods.count("thread/start"), 1)
        self.assertNotIn("account/login/start", methods)

    def test_unsafe_effective_thread_policy_never_allows_a_turn(self):
        call = self.call("unsafe")
        result = self.backend.open(call, self.events.append, self.allow)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(self.backend.open(call, self.events.append, self.allow).state, "unknown")
        self.assertEqual([item.get("method") for item in self.wire()].count("thread/start"), 1)

    def test_fresh_resume_can_replay_after_explicit_oauth_login(self):
        call = replace(self.call("auth"), session_id="original-thread")
        result = self.backend.resume(call, self.events.append, self.allow)
        self.assertEqual(result.state, "auth_required")
        self.assertNotIn("thread/resume", [item.get("method") for item in self.wire()])
        (self.home / "fixture-login").write_text("Fixture account authenticated")
        result = self.backend.resume(call, self.events.append, self.allow)
        self.assertEqual(result.state, "ready", result)
        self.assertEqual(result.session_id, "original-thread")
        methods = [item.get("method") for item in self.wire()]
        self.assertEqual(methods.count("initialize"), 1)
        self.assertEqual(methods.count("thread/resume"), 1)
        self.assertNotIn("turn/start", methods)

    def test_submit_authentication_replay_preserves_original_turn(self):
        (self.home / "fixture-login").write_text("Fixture account authenticated")
        call = self.open("auth")
        (self.home / "fixture-login").unlink()
        result = self.backend.submit(call, "Original", self.events.append, self.allow)
        self.assertEqual(result.state, "auth_required")
        self.assertNotIn("turn/start", [item.get("method") for item in self.wire()])
        (self.home / "fixture-login").write_text("Fixture account authenticated")
        result = self.backend.submit(call, "Original", self.events.append, self.allow)
        self.assertEqual(result.state, "completed", result)
        self.assertEqual([item.get("method") for item in self.wire()].count("turn/start"), 1)

    def test_completed_replay_does_not_start_again_and_changed_prompt_is_rejected(self):
        call = self.open()
        original = self.backend.submit(call, "Original", self.events.append, self.allow)
        self.assertEqual(self.backend.submit(call, "Original", self.events.append, self.allow), original)
        self.assertEqual(self.backend.submit(call, "Changed", self.events.append, self.allow).reason,
                         "turn_binding_mismatch")
        self.assertEqual([item.get("method") for item in self.wire()].count("turn/start"), 1)

    def test_timeout_and_exit_preserve_unknown_without_replacement(self):
        for mode in ("ack-only", "exit"):
            with self.subTest(mode=mode):
                call = self.call(mode)
                call = replace(call, connection=replace(call.connection, options={**call.connection.options,
                    "turn_timeout_seconds": .15}))
                opened = self.backend.open(call, self.events.append, self.allow)
                call = replace(call, session_id=opened.session_id, turn_id="d" * 32)
                result = self.backend.submit(call, "Do once", self.events.append, self.allow)
                self.assertEqual(result.state, "unknown", result)
                before = len(self.wire())
                self.assertEqual(self.backend.submit(call, "Do once", self.events.append, self.allow), result)
                self.assertEqual(self.backend.resume(call, self.events.append, self.allow).state, "unknown")
                replacement = replace(call, turn_id="e" * 32, operation_id="e" * 32)
                self.assertEqual(self.backend.submit(replacement, "Replacement", self.events.append, self.allow)
                                 .state, "unknown")
                self.assertEqual(len(self.wire()), before)

    def test_fresh_resume_never_guesses_the_native_turn_or_resends(self):
        call = self.open()
        self.backend.submit(call, "Completed", self.events.append, self.allow)
        self.backend.close()
        self.backend = CodexAppServerBackend()
        self.addCleanup(self.backend.close)
        before = len(self.wire())
        self.assertEqual(self.backend.resume(call, self.events.append, self.allow).state, "unknown")
        self.assertEqual(len(self.wire()), before)
        ready = self.backend.resume(replace(call, turn_id=None), self.events.append, self.allow)
        self.assertEqual(ready.state, "ready", ready)
        methods = [item.get("method") for item in self.wire()]
        self.assertEqual(methods.count("thread/resume"), 1)
        self.assertEqual(methods.count("turn/start"), 1)

    def test_interrupt_ack_is_not_terminal_and_targets_the_native_turn(self):
        call = self.open("wait")
        results = []
        thread = threading.Thread(target=lambda: results.append(
            self.backend.submit(call, "Wait", self.events.append, self.allow)))
        thread.start()
        self.addCleanup(thread.join, 4)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if any(item.get("method") == "turn/start" for item in self.wire()):
                break
            time.sleep(.01)
        interrupted = self.backend.interrupt(call, self.events.append, self.allow)
        self.assertEqual(interrupted.state, "running")
        self.assertFalse(interrupted.confirms_turn)
        thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0].state, "cancelled")
        request = next(item for item in self.wire() if item.get("method") == "turn/interrupt")
        self.assertEqual(request["params"]["turnId"], "native-turn-1")
        observed = self.backend.resume(call, self.events.append, self.allow)
        self.assertEqual(observed.state, "cancelled")
        self.assertTrue(observed.confirms_turn)

    def test_revocation_at_actual_write_sends_no_turn(self):
        call = self.open()
        result = self.backend.submit(call, "Denied", self.events.append,
                                     lambda action, arguments: action != "submit")
        self.assertEqual(result.state, "failed")
        self.assertNotIn("turn/start", [item.get("method") for item in self.wire()])

    def test_malformed_output_and_runtime_failure_do_not_claim_completion(self):
        for mode, state in (("malformed", "unknown"), ("failed", "failed")):
            with self.subTest(mode=mode):
                call = self.open(mode)
                result = self.backend.submit(call, "Hello", self.events.append, self.allow)
                self.assertEqual(result.state, state)
                self.assertNotIn("diagnostic", repr(result))

    def test_unicode_output_is_split_into_manager_sized_events(self):
        call = self.open()
        text = "\U0001f30a" * 2000
        self.assertEqual(self.backend.submit(call, text, self.events.append, self.allow).state, "completed")
        self.assertEqual("".join(item["text"] for item in self.events), text)
        self.assertTrue(all(len(json.dumps(item).encode()) < 8192 for item in self.events))

    def test_public_session_keeps_original_results_and_read_has_no_runtime_effect(self):
        member_root = MemberRegistry.provision(self.root / "members")
        brain_root = BrainManager.provision(self.root / "brains")
        context = Context("operator", "codex-tests", str(uuid4()))
        members = MemberRegistry(member_root, authorize=self.allow_all)
        member_session = Session(context, [MembersAdapter(context, members)], authorize=self.allow_all)
        member_id = member_session.execute("members", {"version": 1, "action": "create", "operation_id": uuid4().hex,
            "arguments": {"name": "Codex", "initial_note": "Private seed", "storage_bytes": 1048576,
                          "retention_seconds": 3600}})["result"]["member"]["member_id"]
        connection = self.call().connection
        protocols = ProtocolRegistry()
        protocols.register("codex_app_server", "2", "external_runtime", self.backend)
        manager = BrainManager(brain_root, members=members, connections=[connection], protocols=protocols,
                               authorize=self.allow_all)
        self.addCleanup(manager.close)
        session = Session(context, [BrainsAdapter(context, manager)], authorize=self.allow_all)

        def execute(action, **arguments):
            command = {"version": 1, "action": action, "arguments": {"member_id": member_id, **arguments}}
            if action not in {"read", "events"}:
                command["operation_id"] = uuid4().hex
            result = session.execute("brains", command)
            self.assertEqual(result["status"], "known", result)
            return result

        def wait(reference, state):
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                result = session.lookup(reference)
                if result.get("result", {}).get("operation_state") == state:
                    return result
                time.sleep(.01)
            self.fail(str(result))

        execute("bind", connection_id="codex", revision=1, expected_generation=0)
        opened = execute("open", generation=1)
        wait(opened["operation"], "ready")
        submitted = execute("submit", generation=1, prompt="First")
        original = wait(submitted["operation"], "completed")
        later = execute("submit", generation=1, prompt="Second")
        wait(later["operation"], "completed")
        before = len(self.wire())
        self.assertEqual(session.lookup(submitted["operation"]), original)
        execute("read")
        self.assertEqual([event["text"] for event in execute("events", generation=1, cursor=0, limit=32)
                          ["result"]["events"]], ["First", "Second"])
        self.assertEqual(len(self.wire()), before)

    @staticmethod
    def allow_all(*arguments):
        return True


if __name__ == "__main__":
    unittest.main()
