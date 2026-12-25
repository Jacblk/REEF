"""Public text-loop adapter tests against a controlled HTTP endpoint."""

from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
from pathlib import Path
import tempfile
import threading
import time
import unittest
from uuid import uuid4

from reef.brains import CredentialBroker
from reef.brains.contracts import BackendCall, BrainConnection, ProtocolRegistry
from reef.brains import ChatCompletionsBackend
from reef.brains import BrainManager
from reef.capabilities import Context, Session
from reef.brains import BrainsAdapter
from reef.members import MembersAdapter
from reef.members import MemberRegistry


class ChatCompletionsTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.response = {"choices": [{"message": {"role": "assistant", "content": "A useful answer"},
                                      "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 11, "completion_tokens": 4}}
        self.status = 200
        self.headers = {}
        self.behavior = None
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                owner.requests.append({"path": self.path, "authorization": self.headers.get("Authorization"),
                                       "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
                if owner.behavior is not None:
                    owner.behavior(self)
                    return
                data = owner.response if type(owner.response) is bytes else json.dumps(owner.response).encode()
                self.send_response(owner.status)
                for key, value in owner.headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.broker = CredentialBroker()
        self.broker.register_api("example-key", lambda: "synthetic-secret")
        self.backend = ChatCompletionsBackend(self.broker)

    def connection(self, **changes):
        connection = BrainConnection("model-one", 1, "first-provider", "api_credentials", "example-key",
                                     "chat_completions", "1", "reef_loop", "local", "example-model",
                                     "http://127.0.0.1:%s/chat/completions" % self.server.server_port,
                                     capabilities=("usage",))
        return replace(connection, **changes)

    def call(self, connection=None, **changes):
        return replace(BackendCall(connection or self.connection(), "member-one", 1, None, None, "operation-one"),
                       **changes)

    def test_two_providers_share_one_protocol_and_keep_conversation_history(self):
        registry = ProtocolRegistry()
        registry.register("chat_completions", "1", "reef_loop", self.backend)
        for provider in ("first-provider", "independent-provider"):
            connection = self.connection(provider=provider, model=provider + "-model")
            adapter = registry.resolve(connection)
            opened = adapter.open(self.call(connection), lambda event: None, lambda *args: True)
            self.assertEqual(opened.state, "ready")
            events = []
            history = ({"role": "user", "content": "Earlier question"},
                       {"role": "assistant", "content": "Earlier answer"})
            result = adapter.submit(self.call(connection, session_id=opened.session_id, history=history),
                                    "Follow-up", events.append, lambda *args: True)
            self.assertEqual(result.state, "completed")
            self.assertEqual(result.usage, {"input_tokens": 11, "output_tokens": 4})
            self.assertEqual(events, [{"kind": "output", "text": "A useful answer"}])
            self.assertEqual(self.requests[-1]["body"]["messages"], list(history) + [{"role": "user", "content": "Follow-up"}])
            self.assertEqual(self.requests[-1]["body"]["model"], provider + "-model")
            self.assertEqual(self.requests[-1]["authorization"], "Bearer synthetic-secret")
            self.assertNotIn("synthetic-secret", repr(result) + json.dumps(events))
        self.assertEqual(len(self.requests), 2)

    def test_oauth_and_unauthenticated_local_share_the_protocol_without_refresh(self):
        calls = []
        bundle = {"access_token": "oauth-secret", "refresh_token": "refresh-secret", "subject": "fixed-account",
                  "expires_ns": time.time_ns() + 3_600_000_000_000}
        self.broker.register_oauth("oauth-ref", load=lambda: bundle, save=lambda value: calls.append("save"),
                                   refresh=lambda value: calls.append("refresh"), expected_subject="fixed-account")
        connection = self.connection(auth_method="oauth", credential_ref="oauth-ref", provider="oauth-provider")
        self.assertEqual(self.backend.submit(self.call(connection), "Question", lambda event: None,
                                             lambda *args: True).state, "completed")
        self.assertEqual(self.requests[-1]["authorization"], "Bearer oauth-secret")
        connection = self.connection(auth_method="none", credential_ref=None, provider="local-model")
        self.assertEqual(self.backend.submit(self.call(connection), "Question", lambda event: None,
                                             lambda *args: True).state, "completed")
        self.assertIsNone(self.requests[-1]["authorization"])
        self.assertEqual(calls, [])

    def test_missing_credentials_are_retryable_only_before_request(self):
        connection = self.connection(credential_ref="not-registered")
        result = self.backend.submit(self.call(connection), "Question", lambda event: None, lambda *args: True)
        self.assertEqual(result.state, "auth_required")
        self.assertEqual(self.requests, [])
        self.status = 401
        result = self.backend.submit(self.call(), "Question", lambda event: None, lambda *args: True)
        self.assertEqual((result.state, result.reason), ("failed", "provider_auth_rejected"))
        self.assertEqual(len(self.requests), 1)

    def test_ambiguous_http_and_malformed_replies_are_unknown_without_retry(self):
        for status, response in ((500, b"provider failure synthetic-secret"), (408, b"timeout"),
                                 (200, b"not json"), (200, b'{"choices": [], "choices": []}')):
            with self.subTest(status=status, response=response):
                self.status, self.response = status, response
                before = len(self.requests)
                events = []
                result = self.backend.submit(self.call(), "Question", events.append, lambda *args: True)
                self.assertEqual(result.state, "unknown")
                self.assertEqual(len(self.requests), before + 1)
                self.assertEqual(events, [])
                self.assertNotIn("synthetic-secret", repr(result))

    def test_empty_response_is_not_a_completed_answer(self):
        self.response["choices"][0]["message"]["content"] = "   "
        result = self.backend.submit(self.call(), "Question", lambda event: None, lambda *args: True)
        self.assertEqual((result.state, result.reason), ("failed", "model_response_empty"))
        self.assertEqual(len(self.requests), 1)

    def test_lost_or_truncated_response_is_unknown_without_retry(self):
        def truncated(handler):
            handler.send_response(200)
            handler.send_header("Content-Length", "10000")
            handler.end_headers()
            handler.wfile.write(b'{"choices":[]')
            handler.wfile.flush()
            handler.connection.shutdown(socket.SHUT_RDWR)

        self.behavior = truncated
        result = self.backend.submit(self.call(), "Question", lambda event: None, lambda *args: True)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(self.requests), 1)

    def test_redirects_are_not_followed_with_credentials(self):
        self.status = 307
        self.headers["Location"] = self.connection().endpoint + "/redirect-target"
        result = self.backend.submit(self.call(), "Question", lambda event: None, lambda *args: True)
        self.assertEqual((result.state, result.reason), ("failed", "redirect_not_followed"))
        self.assertEqual(len(self.requests), 1)

    def test_authorization_is_rechecked_immediately_before_request(self):
        decisions = []

        def guard(action, arguments):
            decisions.append((action, arguments))
            return len(decisions) == 1

        result = self.backend.submit(self.call(), "Question", lambda event: None, guard)
        self.assertEqual((result.state, result.reason), ("failed", "not_authorized"))
        self.assertEqual(len(decisions), 2)
        self.assertEqual(decisions[0][0], "model_request")
        self.assertEqual(decisions[0][1]["max_output_tokens"], 512)
        self.assertEqual(self.requests, [])

    def test_text_loop_sizes_the_whole_body_from_the_output_allowance(self):
        self.response["metadata"] = "x" * (2 * 1024**2)
        connection = self.connection(options={"max_output_tokens": 8192})
        events = []
        result = self.backend.submit(self.call(connection), "Question", events.append, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertEqual(events, [{"kind": "output", "text": "A useful answer"}])
        self.assertEqual(len(self.requests), 1)

    def test_input_and_response_budgets_and_absolute_deadline(self):
        connection = self.connection(options={"max_input_bytes": 1})
        result = self.backend.submit(self.call(connection), "Question", lambda event: None, lambda *args: True)
        self.assertEqual(result.reason, "input_budget_exceeded")
        self.assertEqual(self.requests, [])
        connection = self.connection(options={"max_response_bytes": 10})
        result = self.backend.submit(self.call(connection), "Question", lambda event: None, lambda *args: True)
        self.assertEqual(result.state, "unknown")

        def slow_headers(handler):
            try:
                handler.connection.sendall(b"HTTP/1.1 200 OK\r\nX-Slow: ")
                for _ in range(30):
                    time.sleep(.02)
                    handler.connection.sendall(b"x")
            except OSError:
                pass

        self.behavior = slow_headers
        connection = self.connection(options={"timeout_seconds": .15})
        start = time.monotonic()
        result = self.backend.submit(self.call(connection), "Question", lambda event: None, lambda *args: True)
        self.assertEqual(result.state, "unknown")
        self.assertLess(time.monotonic() - start, 1.0)
        self.assertEqual(len(self.requests), 2)

    def test_unicode_events_respect_json_byte_limit_and_absent_usage_stays_unknown(self):
        output = "\u6d77\u6d0b\U0001f30a" * 5000
        self.response["choices"][0]["message"]["content"] = output
        del self.response["usage"]
        events = []
        result = self.backend.submit(self.call(), "Question", events.append, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertIsNone(result.usage)
        self.assertEqual("".join(event["text"] for event in events), output)
        self.assertTrue(all(len(json.dumps(event, ensure_ascii=False).encode()) <= 8192 for event in events))
        self.assertTrue(all(len(json.dumps(event).encode()) <= 8192 for event in events))

    def test_provider_echo_of_bearer_credential_is_redacted_before_output(self):
        self.response["choices"][0]["message"]["content"] = "Authorization: Bearer synthetic-secret " * 1000
        events = []
        result = self.backend.submit(self.call(), "Question", events.append, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertNotIn("synthetic-secret", json.dumps(events) + repr(result))
        self.assertIn("[redacted]", "".join(event["text"] for event in events))

    def test_no_tool_execution_or_unsupported_capability_is_claimed(self):
        self.response["choices"][0]["message"]["tool_calls"] = [{"name": "write_anything"}]
        events = []
        result = self.backend.submit(self.call(), "Question", events.append, lambda *args: True)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(events, [])
        for capability in ("resume", "interrupt", "permissions", "streaming"):
            with self.assertRaises(ValueError):
                self.backend.validate(self.connection(capabilities=(capability,)))
        self.assertEqual(self.backend.resume(self.call(), events.append, lambda *args: True).state, "unknown")
        self.assertEqual(self.backend.interrupt(self.call(), events.append, lambda *args: True).state, "unknown")

    def test_remote_plain_http_and_credential_in_endpoint_are_rejected(self):
        for changes in ({"location": "remote"}, {"endpoint": "http://example.invalid/chat/completions"},
                        {"endpoint": "https://key:secret@example.invalid/chat/completions"},
                        {"endpoint": "https://example.invalid/chat/completions?token=secret"}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.backend.validate(self.connection(**changes))

    def test_compatibility_output_limit_is_explicit_and_missing_counter_is_not_zero(self):
        connection = self.connection(options={"output_limit_field": "max_tokens", "max_output_tokens": 23})
        self.response["usage"] = {"prompt_tokens": 11}
        result = self.backend.submit(self.call(connection), "Question", lambda event: None, lambda *args: True)
        self.assertEqual(result.state, "completed")
        self.assertIsNone(result.usage)
        self.assertEqual(self.requests[0]["body"]["max_tokens"], 23)
        self.assertNotIn("max_completion_tokens", self.requests[0]["body"])

    def test_public_session_reuses_durable_http_turn_and_replays_history(self):
        temporary = tempfile.TemporaryDirectory(prefix="reef-brains-http-")
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        MemberRegistry.provision(folder / "members")
        BrainManager.provision(folder / "brains")
        context = Context("operator", "members-local", str(uuid4()))
        authorize = lambda *args: True
        members = MemberRegistry(folder / "members", authorize=authorize)
        member_session = Session(context, [MembersAdapter(context, members)], authorize=authorize)
        created = member_session.execute("members", {"version": 1, "action": "create",
            "operation_id": uuid4().hex, "arguments": {"name": "Fern", "initial_note": "Private bootstrap",
            "storage_bytes": 1048576, "retention_seconds": 3600}})
        member_id = created["result"]["member"]["member_id"]
        protocols = ProtocolRegistry()
        protocols.register("chat_completions", "1", "reef_loop", self.backend)
        manager = BrainManager(folder / "brains", members=members, connections=[self.connection()],
                               protocols=protocols, authorize=authorize)
        self.addCleanup(manager.close)
        session = Session(context, [BrainsAdapter(context, manager)], authorize=authorize)

        def command(action, **arguments):
            result = {"version": 1, "action": action, "arguments": {"member_id": member_id, **arguments}}
            if action not in ("read", "events"):
                result["operation_id"] = uuid4().hex
            return result

        def wait_for(state):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                result = session.execute("brains", command("read"))
                if result.get("result", {}).get("brain", {}).get("state") == state:
                    return result
                time.sleep(.005)
            self.fail("The real HTTP turn did not reach " + state + ": " + repr(result))

        bound = session.execute("brains", command("bind", connection_id="model-one", revision=1,
                                                  expected_generation=0))
        self.assertEqual(bound["status"], "known", bound)
        opened = session.execute("brains", command("open", generation=1))
        self.assertEqual(opened["status"], "known", opened)
        wait_for("ready")
        first = command("submit", generation=1, prompt="First question")
        submitted = session.execute("brains", first)
        self.assertEqual(submitted["status"], "known", submitted)
        wait_for("completed")
        self.assertEqual(session.lookup(submitted["operation"])["result"]["operation_state"], "completed")
        replayed = session.execute("brains", first)
        self.assertEqual(replayed["status"], "known", replayed)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(session.execute("brains", command("submit", generation=1, prompt="Second question"))["status"],
                         "known")
        wait_for("completed")
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.requests[1]["body"]["messages"], [
            {"role": "user", "content": "First question"}, {"role": "assistant", "content": "A useful answer"},
            {"role": "user", "content": "Second question"}])
        events = session.execute("brains", command("events", generation=1, cursor=0, limit=32))
        self.assertIn("A useful answer", json.dumps(events))
        self.assertNotIn("synthetic-secret", json.dumps(events))


if __name__ == "__main__":
    unittest.main()
