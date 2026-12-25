"""ACP adapter acceptance tests against an actual local protocol process."""

from dataclasses import replace
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.capabilities import Context, Session
from reef.brains import BrainsAdapter
from reef.members import MembersAdapter
from reef.brains import ACPBackend
from reef.brains import CredentialBroker
from reef.brains.contracts import BackendCall, BrainConnection, ProtocolRegistry
from reef.brains import BrainManager
from reef.members import MemberRegistry


class ACPTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="reef-acp-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.audit = self.root / "wire.jsonl"
        self.backend = ACPBackend()
        self.addCleanup(self.backend.close)
        self.events = []
        self.permission = threading.Event()

    def call(self, mode="echo", **changes):
        connection = BrainConnection("external", 1, "Fixture", "none", None, "acp", "1",
            "external_runtime", "local", options={"command": [sys.executable, "-u",
            str(Path(__file__).with_name("_acp_fixture.py")), "--mode", mode, "--audit", str(self.audit)],
            "cwd": str(self.root), "timeout_seconds": 3}, capabilities=tuple(self.backend.capabilities))
        return BackendCall(connection, "a" * 32, 1, None, None, "b" * 32, **changes)

    def emit(self, event):
        self.events.append(event)
        if event["kind"] == "permission":
            self.permission.set()

    def allow(self, action, arguments):
        return True

    def open(self, mode="echo"):
        call = self.call(mode)
        result = self.backend.open(call, self.emit, self.allow)
        self.assertEqual(result.state, "ready", result)
        return replace(call, session_id=result.session_id, turn_id="c" * 32)

    def wire(self):
        return [json.loads(line) for line in self.audit.read_text(encoding="utf-8").splitlines()]

    def test_initialize_open_and_streamed_prompt(self):
        call = self.open()
        result = self.backend.submit(call, "Hello", self.emit, self.allow)
        self.assertEqual(result.state, "completed", result)
        self.assertEqual(self.events, [{"kind": "output", "text": "Hello"}])
        messages = self.wire()
        self.assertEqual([m["method"] for m in messages], ["initialize", "session/new", "session/prompt"])
        self.assertEqual(messages[0]["params"]["protocolVersion"], 1)
        self.assertFalse(messages[0]["params"]["clientCapabilities"].get("terminal", False))
        self.assertEqual(messages[1]["params"], {"cwd": str(self.root), "mcpServers": []})

    def test_runtime_limits_and_refusal_are_not_reported_as_completed(self):
        for stop, reason in (("max_tokens", "output_truncated"), ("max_turn_requests", "turn_limit_reached"),
                             ("refusal", "runtime_refused")):
            with self.subTest(stop=stop):
                call = self.open("stop-" + stop)
                result = self.backend.submit(call, "Hello", self.emit, self.allow)
                self.assertEqual(result.state, "failed")
                self.assertEqual(result.reason, reason)

    def submit_in_thread(self, call):
        results = []
        thread = threading.Thread(target=lambda: results.append(
            self.backend.submit(call, "Hello", self.emit, self.allow)))
        thread.start()
        self.addCleanup(thread.join, 4)
        return thread, results

    def test_permission_round_trip_checks_tool_authority(self):
        call = self.open("permission")
        thread, results = self.submit_in_thread(call)
        self.assertTrue(self.permission.wait(2))
        permission = self.events[0]
        checks = []
        def authorize(action, arguments):
            checks.append((action, arguments))
            return True
        option = next(option for option in permission["options"] if option["kind"] == "allow_once")
        result = self.backend.respond(call, permission["request_id"], {"option_id": option["option_id"]},
                                      self.emit, authorize)
        self.assertEqual(result.state, "running")
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0].state, "completed")
        self.assertIn("tool", [action for action, _ in checks])
        reply = next(message for message in self.wire() if message.get("id") == "permission-wire")
        self.assertEqual(reply["result"], {"outcome": {"outcome": "selected", "optionId": "allow"}})
        duplicate = self.backend.respond(call, permission["request_id"], {"option_id": option["option_id"]},
                                         self.emit, authorize)
        self.assertEqual(duplicate.reason, "permission_unavailable")

    def test_revoked_permission_is_cancelled_on_the_wire(self):
        call = self.open("permission")
        thread, results = self.submit_in_thread(call)
        self.assertTrue(self.permission.wait(2))
        permission = self.events[0]
        option = next(option for option in permission["options"] if option["kind"] == "allow_once")
        result = self.backend.respond(call, permission["request_id"], {"option_id": option["option_id"]},
                                      self.emit, lambda action, arguments: action != "tool")
        self.assertEqual(result.reason, "not_authorized")
        thread.join(2)
        self.assertEqual(results[0].state, "cancelled")
        reply = next(message for message in self.wire() if message.get("id") == "permission-wire")
        self.assertEqual(reply["result"], {"outcome": {"outcome": "cancelled"}})

    def test_concurrent_interrupt_waits_for_original_terminal_result(self):
        call = self.open("wait")
        thread, results = self.submit_in_thread(call)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if any(message.get("method") == "session/prompt" for message in self.wire()):
                break
            time.sleep(.01)
        interrupted = self.backend.interrupt(call, self.emit, self.allow)
        self.assertEqual(interrupted.state, "running")
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0].state, "cancelled")
        self.assertEqual(self.backend.resume(call, self.emit, self.allow).state, "cancelled")

    def test_permission_arriving_after_cancel_is_cancelled_without_a_new_approval_event(self):
        call = self.open("late-permission")
        thread, results = self.submit_in_thread(call)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if any(message.get("method") == "session/prompt" for message in self.wire()):
                break
            time.sleep(.01)
        self.assertEqual(self.backend.interrupt(call, self.emit, self.allow).state, "running")
        thread.join(2)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0].state, "cancelled")
        self.assertFalse(any(event["kind"] == "permission" for event in self.events))
        reply = next(message for message in self.wire() if message.get("id") == "permission-wire")
        self.assertEqual(reply["result"], {"outcome": {"outcome": "cancelled"}})

    def test_fresh_resume_loads_session_without_replaying_unknown_prompt(self):
        call = self.open()
        self.backend.close()
        self.backend = ACPBackend()
        self.addCleanup(self.backend.close)
        result = self.backend.resume(call, self.emit, self.allow)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(result.reason, "original_turn_unresolved")
        self.assertEqual(self.events, [])
        methods = [message["method"] for message in self.wire()]
        self.assertEqual(methods.count("session/new"), 1)
        self.assertEqual(methods.count("session/load"), 1)
        self.assertNotIn("session/prompt", methods)

    def test_completed_session_resume_negotiates_load_capability(self):
        call = self.call("no-load")
        call = replace(call, connection=replace(call.connection, capabilities=("streaming",)))
        opened = self.backend.open(call, self.emit, self.allow)
        self.assertEqual(opened.state, "ready")
        call = replace(call, session_id=opened.session_id)
        self.backend.close()
        self.backend = ACPBackend()
        self.addCleanup(self.backend.close)
        result = self.backend.resume(replace(call, turn_id=None), self.emit, self.allow)
        self.assertEqual(result.reason, "resume_unsupported")
        self.assertNotIn("session/load", [message["method"] for message in self.wire()])

    def test_declared_resume_is_negotiated_before_session_creation(self):
        result = self.backend.open(self.call("no-load"), self.emit, self.allow)
        self.assertEqual(result.reason, "unsupported_capability")
        self.assertEqual([message["method"] for message in self.wire()], ["initialize"])

    def test_runtime_exit_is_unknown_and_never_restarts_or_resends(self):
        call = self.open("exit")
        first = self.backend.submit(call, "Hello", self.emit, self.allow)
        self.assertEqual(first.state, "unknown")
        again = self.backend.submit(call, "Hello", self.emit, self.allow)
        self.assertEqual(again, first)
        self.assertEqual(self.backend.resume(call, self.emit, self.allow).state, "unknown")
        self.assertEqual([message["method"] for message in self.wire()].count("session/prompt"), 1)

    def test_cached_terminal_evidence_survives_runtime_process_shutdown(self):
        call = self.open()
        completed = self.backend.submit(call, "Hello", self.emit, self.allow)
        self.assertEqual(completed.state, "completed")
        self.backend.close()
        before = self.wire()
        recovered = self.backend.resume(call, self.emit, self.allow)
        self.assertEqual(recovered.state, "completed")
        self.assertTrue(recovered.confirms_turn)
        self.assertEqual(self.wire(), before)

    def test_frame_limit_fails_closed(self):
        call = self.open("oversized")
        result = self.backend.submit(call, "Hello", self.emit, self.allow)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(self.events, [])

    def test_host_filesystem_and_terminal_methods_are_denied(self):
        call = self.open("host-tools")
        self.assertEqual(self.backend.submit(call, "Hello", self.emit, self.allow).state, "completed")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            denied = [message for message in self.wire() if str(message.get("id", "")).startswith("host-")]
            if len(denied) == 3:
                break
            time.sleep(.01)
        self.assertEqual(len(denied), 3)
        self.assertTrue(all(message["error"]["code"] == -32601 for message in denied))

    def test_auth_required_contains_no_provider_diagnostic(self):
        result = self.backend.open(self.call("auth"), self.emit, self.allow)
        self.assertEqual(result.state, "auth_required")
        self.assertNotIn("private diagnostic", repr(result))

    def test_untrusted_process_configuration_is_rejected(self):
        connection = replace(self.call().connection, options={"command": ["python"], "cwd": str(self.root)})
        with self.assertRaises(ValueError):
            self.backend.validate(connection)

    def test_protocol_version_mismatch_never_opens_a_session(self):
        result = self.backend.open(self.call("version"), self.emit, self.allow)
        self.assertEqual(result.state, "failed")
        self.assertEqual([message["method"] for message in self.wire()], ["initialize"])

    def authenticated_call(self, mode, load):
        broker = CredentialBroker()
        broker.register_api("fixture-token", load)
        self.backend.close()
        self.backend = ACPBackend(broker)
        self.addCleanup(self.backend.close)
        call = self.call(mode)
        return replace(call, connection=replace(call.connection, auth_method="api_credentials",
            credential_ref="fixture-token", options={**call.connection.options, "credential_env": "REEF_FIXTURE_TOKEN"}))

    def test_managed_token_is_redacted_even_across_stream_chunks(self):
        token = "fixture-private-token-value"
        call = self.authenticated_call("secret-split", lambda: token)
        opened = self.backend.open(call, self.emit, self.allow)
        call = replace(call, session_id=opened.session_id, turn_id="d" * 32)
        self.assertEqual(self.backend.submit(call, "Hello", self.emit, self.allow).state, "completed")
        output = "".join(event["text"] for event in self.events)
        self.assertNotIn(token, output)
        self.assertIn("[redacted]", output)
        self.assertNotIn(token, self.audit.read_text(encoding="utf-8"))

    def test_only_selected_credential_enters_child_environment(self):
        call = self.authenticated_call("environment", lambda: "selected-token")
        with patch.object(os, "environ", {**os.environ, "REEF_UNRELATED_SECRET": "unrelated-private-value"}):
            opened = self.backend.open(call, self.emit, self.allow)
        self.assertEqual(opened.state, "ready")
        call = replace(call, session_id=opened.session_id, turn_id="d" * 32)
        self.assertEqual(self.backend.submit(call, "Hello", self.emit, self.allow).state, "completed")
        observation = json.loads("".join(event["text"] for event in self.events))
        self.assertEqual(observation, {"selected": True, "unrelated": False})

    def test_explicit_open_retry_after_authentication_uses_new_lease(self):
        token = ["expired"]
        call = self.authenticated_call("auth-env", lambda: token[0])
        first = self.backend.open(call, self.emit, self.allow)
        self.assertEqual(first.state, "auth_required")
        token[0] = "ready"
        second = self.backend.open(call, self.emit, self.allow)
        self.assertEqual(second.state, "ready", second)

    def test_explicit_submit_retry_after_authentication_loads_original_session(self):
        token = ["expired"]
        call = self.authenticated_call("prompt-auth-env", lambda: token[0])
        opened = self.backend.open(call, self.emit, self.allow)
        call = replace(call, session_id=opened.session_id, turn_id="d" * 32)
        self.assertEqual(self.backend.submit(call, "Hello", self.emit, self.allow).state, "auth_required")
        token[0] = "ready"
        result = self.backend.submit(call, "Hello", self.emit, self.allow)
        self.assertEqual(result.state, "completed", result)
        methods = [message["method"] for message in self.wire()]
        self.assertEqual(methods.count("session/new"), 1)
        self.assertEqual(methods.count("session/load"), 1)
        self.assertEqual(methods.count("session/prompt"), 2)

    def test_permission_description_retains_prior_tool_context(self):
        call = self.open("permission-context")
        thread, results = self.submit_in_thread(call)
        self.assertTrue(self.permission.wait(2))
        event = self.events[0]
        self.assertIn("fixture-context.txt", event["description"])
        self.backend.respond(call, event["request_id"], {"cancelled": True}, self.emit, self.allow)
        thread.join(2)
        self.assertEqual(results[0].state, "cancelled")

    def test_completed_turn_identity_cannot_be_reused_for_changed_prompt(self):
        call = self.open()
        self.assertEqual(self.backend.submit(call, "Hello", self.emit, self.allow).state, "completed")
        result = self.backend.submit(call, "Changed", self.emit, self.allow)
        self.assertEqual(result.reason, "turn_binding_mismatch")
        self.assertEqual([message["method"] for message in self.wire()].count("session/prompt"), 1)

    def test_original_submit_authority_is_rechecked_at_approval(self):
        call = self.open("permission")
        allowed = [True]
        results = []
        thread = threading.Thread(target=lambda: results.append(self.backend.submit(call, "Hello", self.emit,
            lambda action, arguments: allowed[0])))
        thread.start()
        self.addCleanup(thread.join, 4)
        self.assertTrue(self.permission.wait(2))
        allowed[0] = False
        event = self.events[0]
        option = next(option for option in event["options"] if option["kind"] == "allow_once")
        result = self.backend.respond(call, event["request_id"], {"option_id": option["option_id"]},
                                      self.emit, self.allow)
        self.assertEqual(result.reason, "not_authorized")
        thread.join(2)
        self.assertEqual(results[0].state, "cancelled")

    def test_prompt_human_wait_preserves_remaining_rpc_time_without_resending(self):
        call = self.call("permission")
        call = replace(call, connection=replace(call.connection, options={**call.connection.options,
                                                                         "timeout_seconds": .5}))
        opened = self.backend.open(call, self.emit, self.allow)
        self.assertEqual(opened.state, "ready")
        call = replace(call, session_id=opened.session_id, turn_id="e" * 32)
        thread, results = self.submit_in_thread(call)
        self.assertTrue(self.permission.wait(2))
        thread.join(.65)
        try:
            self.assertEqual(self.backend.resume(call, self.emit, self.allow).state, "waiting_permission")
            event = self.events[0]
            option = next(item for item in event["options"] if item["kind"] == "allow_once")
            self.backend.respond(call, event["request_id"], {"option_id": option["option_id"]}, self.emit, self.allow)
            thread.join(2)
            self.assertEqual(results[0].state, "completed")
            self.assertEqual([message["method"] for message in self.wire() if "method" in message].count("session/prompt"), 1)
        finally:
            if thread.is_alive():
                self.backend.interrupt(call, self.emit, self.allow)

    def test_one_deadline_covers_guard_write_and_reply_and_keeps_the_original_turn(self):
        call = self.call("slow-reply")
        call = replace(call, connection=replace(call.connection, options={**call.connection.options,
                                                                         "timeout_seconds": .5}))
        opened = self.backend.open(call, self.emit, self.allow)
        self.assertEqual(opened.state, "ready", opened)
        call = replace(call, session_id=opened.session_id, turn_id="d" * 32)

        def delayed(action, arguments):
            if action == "submit":
                time.sleep(.35)
            return True

        result = self.backend.submit(call, "Hello", self.emit, delayed)
        self.assertEqual((result.state, result.reason), ("unknown", "protocol_deadline_exceeded"))
        self.assertEqual(self.backend.submit(call, "Hello", self.emit, self.allow), result)
        self.assertEqual([message["method"] for message in self.wire()].count("session/prompt"), 1)

    def test_timeout_leaves_original_turn_unknown_without_automatic_retry(self):
        call = self.call("wait")
        call = replace(call, connection=replace(call.connection, options={**call.connection.options,
                                                                         "timeout_seconds": .25}))
        opened = self.backend.open(call, self.emit, self.allow)
        self.assertEqual(opened.state, "ready")
        call = replace(call, session_id=opened.session_id, turn_id="d" * 32)
        result = self.backend.submit(call, "Hello", self.emit, self.allow)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(self.backend.submit(call, "Hello", self.emit, self.allow), result)
        self.assertEqual([message["method"] for message in self.wire()].count("session/prompt"), 1)

    def test_session_manager_acp_permission_and_cancel_preserve_original_operations(self):
        member_root = MemberRegistry.provision(self.root / "members")
        brain_root = BrainManager.provision(self.root / "brains")
        context = Context("operator", "members-local", str(uuid4()))
        authorize = lambda *arguments: True
        members = MemberRegistry(member_root, authorize=authorize)
        member_session = Session(context, [MembersAdapter(context, members)], authorize=authorize)
        created = member_session.execute("members", {"version": 1, "action": "create",
            "operation_id": uuid4().hex, "arguments": {"name": "Fern", "initial_note": "Private seed",
            "storage_bytes": 1048576, "retention_seconds": 3600}})
        self.assertEqual(created["status"], "known", created)
        member_id = created["result"]["member"]["member_id"]
        connection = self.call("permission").connection
        protocols = ProtocolRegistry()
        protocols.register("acp", "1", "external_runtime", self.backend)
        manager = BrainManager(brain_root, members=members, connections=[connection], protocols=protocols,
                               authorize=authorize)
        self.addCleanup(manager.close)
        session = Session(context, [BrainsAdapter(context, manager)], authorize=authorize)

        def execute(action, **arguments):
            command = {"version": 1, "action": action, "arguments": {"member_id": member_id, **arguments}}
            if action not in {"read", "events"}:
                command["operation_id"] = uuid4().hex
            reply = session.execute("brains", command)
            self.assertEqual(reply["status"], "known", reply)
            return reply

        def wait_state(expected):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                reply = execute("read")
                if reply["result"]["brain"]["state"] == expected:
                    return reply
                time.sleep(.01)
            self.fail("Expected " + expected + "; observed " + str(reply))

        execute("bind", connection_id=connection.connection_id, revision=1, expected_generation=0)
        execute("open", generation=1)
        wait_state("ready")
        submitted = execute("submit", generation=1, prompt="First prompt")
        wait_state("waiting_permission")
        events = execute("events", generation=1, cursor=0, limit=32)["result"]["events"]
        permission = next(event for event in events if event["kind"] == "permission")
        option = next(option for option in permission["options"] if option["kind"] == "allow_once")
        execute("respond", generation=1, request_id=permission["request_id"], response={"option_id": option["option_id"]})
        wait_state("completed")
        self.assertEqual(session.lookup(submitted["operation"])["result"]["operation_state"], "completed")
        second = execute("submit", generation=1, prompt="Second prompt")
        wait_state("waiting_permission")
        execute("interrupt", generation=1)
        wait_state("cancelled")
        self.assertEqual(session.lookup(second["operation"])["result"]["operation_state"], "cancelled")
        self.assertEqual(session.lookup(submitted["operation"])["result"]["operation_state"], "completed")


if __name__ == "__main__":
    unittest.main()
