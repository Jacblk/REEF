"""A local SSE peer exercises the public harness and the real streaming socket."""

from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from reef.brains import (BackendCall, BrainConnection, ChatToolsModel, ModelRequestPolicy, ModelStepError,
                         ReefAgentBackend)
from reef.capabilities import Context, Session
from tests.brains.test_harness import CounterAdapter


def event(delta):
    return b"data: " + json.dumps({"id": "reply", "choices": [{"delta": delta}]}).encode() + b"\n\n"


DONE = b"data: [DONE]\n\n"
ANSWER = event({"content": "done"}) + DONE


class InferenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "harness"
        ReefAgentBackend.provision(self.root)
        self.commands, self.requests, self.events = [], [], []
        self.cancelled = threading.Event()
        self.guard = lambda *args: True
        self.denied = False
        self.results = []
        case = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                case.requests.append(body)
                action = case.commands.pop(0) if case.commands else ANSWER
                if callable(action):
                    action = action(self)
                    if action is None:
                        return
                try:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(action)
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, args=(.01,), daemon=True).start()
        self.addCleanup(server.shutdown)
        self.endpoint = f"http://127.0.0.1:{server.server_port}/chat"
        self.model = ChatToolsModel(None, endpoint=self.endpoint, auth_method="none")
        context = Context("operator", "fixture", str(uuid4()))
        self.member = Context("fern", context.scope, context.guest_boot)
        self.session = Session(self.member, [], authorize=lambda *args: True)
        connection = BrainConnection("local", 1, "fixture", "none", None,
            "reef_agent", "1", "reef_loop", "local", model="test/model",
            endpoint=self.endpoint, capabilities=("resume", "interrupt", "usage"))
        self.call = BackendCall(connection, "fern", 1, "session", "a" * 32, "a" * 32, context=context)

    def stall(self, peer, partial=None):
        if partial is not None:
            peer.send_response(200)
            peer.end_headers()
            peer.wfile.write(partial)
        peer.connection.settimeout(3)
        try:
            if peer.connection.recv(1) == b"":
                self.cancelled.set()
        except ConnectionResetError:
            self.cancelled.set()

    def submit(self, *commands, **changes):
        self.commands.extend(commands)
        self.policy = ModelRequestPolicy(**{"first_response_seconds": .25, "idle_seconds": .25,
                                            "backoff_seconds": .05, **changes})
        self.backend = ReefAgentBackend(self.root, model=self.model, sessions=lambda call: self.session,
            request_policy=self.policy, dispatch_admission=lambda *args: not self.denied,
            dispatch_result=lambda call, kind, operation, state: self.results.append((kind, state)))
        return self.backend.submit(self.call, "Answer.", self.events.append, self.guard)

    def test_timeout_after_send_closes_the_socket_without_replay(self):
        result = self.submit(self.stall, ANSWER)
        self.assertEqual(result.state, "unknown", result)
        self.assertTrue(self.cancelled.wait(1))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.results, [("model", "unknown")])
        step, = self.backend.inspect(self.call)["steps"]
        self.assertEqual(step["delivery"], "possibly_sent")
        self.assertNotIn("retries", step)

    def test_header_only_stall_and_restart_only_observe_the_original(self):
        result = self.submit(lambda peer: self.stall(peer, b""))
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.results, [("model", "unknown")])
        self.assertEqual(self.backend.inspect(self.call)["steps"][0]["delivery"], "response_received")
        reopened = ReefAgentBackend(self.root, model=self.model, sessions=lambda call: self.session,
                                    request_policy=self.policy)
        result = reopened.resume(replace(self.call, operation_id="b" * 32), self.events.append, self.guard)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(self.requests), 1)

    def test_permanent_dns_error_proves_no_send_and_does_not_retry(self):
        with patch("socket.getaddrinfo", side_effect=socket.gaierror(socket.EAI_NONAME, "offline")) as dns:
            result = self.submit()
        self.assertEqual((result.state, result.reason), ("failed", "model_dns_resolution_failed"))
        self.assertEqual(dns.call_count, 1)
        self.assertEqual(self.requests, [])
        document = self.backend.inspect(self.call)
        self.assertEqual(document["steps"][0]["phase"], "not_sent")
        self.assertEqual(document["model_steps"], 0)

    def test_dns_exception_after_handoff_is_not_proof_of_non_delivery(self):
        with patch("http.client.HTTPConnection.getresponse", side_effect=socket.gaierror("late")) as read:
            result = self.submit()
        self.assertEqual(result.state, "unknown")
        self.assertEqual(read.call_count, 1)
        self.assertEqual(self.backend.inspect(self.call)["steps"][0]["delivery"], "possibly_sent")

    def test_first_content_prevents_retry_after_idle_timeout(self):
        result = self.submit(lambda peer: self.stall(peer, event({"content": "partial"})))
        self.assertEqual(result.state, "unknown")
        self.assertTrue(self.cancelled.wait(1))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.events, [])

    def test_partial_tool_never_replays_or_executes(self):
        adapter = CounterAdapter(self.member)
        self.session = Session(self.member, [adapter], authorize=lambda *args: True)
        fragment = event({"tool_calls": [{"index": 0, "function": {"arguments": "{"}}]})
        result = self.submit(lambda peer: self.stall(peer, fragment))
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(adapter.dispatches, [])

    def test_stream_progress_outlives_the_first_response_timeout(self):
        def progress(peer):
            peer.send_response(200)
            peer.end_headers()
            for _ in range(5):
                peer.wfile.write(event({"content": "a"}))
                time.sleep(.08)
            peer.wfile.write(DONE)

        result = self.submit(progress)
        self.assertEqual(result.state, "completed", result)
        self.assertEqual(len(self.requests), 1)

    def test_total_includes_backoff_and_does_not_replenish_on_retry(self):
        result = self.submit(self.stall, total_seconds=.4, backoff_seconds=.5)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(self.requests), 1)

    def test_expired_authority_cannot_authorize_another_attempt(self):
        def revoke(peer):
            self.denied = True
            self.stall(peer)

        result = self.submit(revoke)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(self.requests), 1)

    def test_backoff_doubles_only_before_send(self):
        arrivals = []
        resolve = socket.getaddrinfo

        def temporary(*args, **kwargs):
            arrivals.append(time.monotonic())
            if len(arrivals) < 3:
                raise socket.gaierror(socket.EAI_AGAIN, "offline")
            return resolve(*args, **kwargs)

        with patch("socket.getaddrinfo", temporary):
            result = self.submit(backoff_seconds=.1)
        self.assertEqual(result.state, "completed", result)
        self.assertGreaterEqual(arrivals[1] - arrivals[0], .1)
        self.assertGreaterEqual(arrivals[2] - arrivals[1], .2)
        self.assertEqual(len(self.requests), 1)
        self.assertFalse(self.backend.inspect(self.call)["steps"][0]["possible_duplicate_charge"])

    def test_no_automatic_retry_for_quota_credentials_or_an_ambiguous_failure(self):
        for code in (401, 402, 403, 429, 500):
            def reject(peer):
                peer.send_response(code)
                peer.end_headers()
            with self.subTest(status=code):
                self.call = replace(self.call, operation_id=uuid4().hex, turn_id=uuid4().hex)
                before = len(self.requests)
                self.assertNotEqual(self.submit(reject).state, "completed")
                self.assertEqual(len(self.requests), before + 1)

    def test_operator_can_disable_retries(self):
        result = self.submit(self.stall, max_retries=0)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(self.requests), 1)

    def test_interrupt_during_backoff_exits_without_contacting_the_peer_again(self):
        from concurrent.futures import ThreadPoolExecutor

        waiting = threading.Event()
        sleep = time.sleep

        def pause(delay):
            waiting.set()
            sleep(delay)

        with (patch("time.sleep", pause), ThreadPoolExecutor(1) as workers,
              patch("socket.getaddrinfo", side_effect=socket.gaierror(socket.EAI_AGAIN, "offline")) as dns):
            future = workers.submit(self.submit, backoff_seconds=5)
            self.assertTrue(waiting.wait(3))
            self.backend.interrupt(replace(self.call, operation_id=uuid4().hex), self.events.append, self.guard)
            self.assertEqual(future.result(timeout=2).state, "cancelled")
        self.assertEqual(dns.call_count, 1)
        self.assertEqual(len(self.requests), 0)

    def test_even_an_empty_response_with_retry_after_never_replays_a_post(self):
        for code in (408, 503, 504):
            def refused(peer):
                peer.send_response(code)
                peer.send_header("Retry-After", "0")
                peer.end_headers()

            with self.subTest(status=code):
                self.call = replace(self.call, operation_id=uuid4().hex, turn_id=uuid4().hex)
                before = len(self.requests)
                result = self.submit(refused)
                self.assertEqual(result.reason, f"model_http_{code}")
                self.assertEqual(result.state, "failed" if code == 408 else "unknown")
                self.assertEqual(len(self.requests), before + 1)

    def test_response_byte_refusal_is_never_a_timeout(self):
        result = self.submit(event({"content": "x" * 1024}) + DONE, max_response_bytes=1024)
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(self.requests), 1)

    def test_no_resend_after_any_incomplete_body_even_an_incomplete_sse_frame(self):
        result = self.submit(lambda peer: self.stall(peer, b"data: {"))
        self.assertEqual(result.state, "unknown")
        self.assertEqual(len(self.requests), 1)

    def test_dual_stack_fallback_within_one_attempt_preserves_one_http_request(self):
        port = int(self.endpoint.rsplit(":", 1)[1].split("/")[0])
        first = (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", port, 0, 0))
        second = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))
        self.model = ChatToolsModel(None, endpoint=f"http://localhost:{port}/chat", auth_method="none")
        real = socket.socket

        def sockets(family, *args, **kwargs):
            if family == socket.AF_INET6:
                raise OSError("IPv6 unavailable")
            return real(family, *args, **kwargs)

        with patch("socket.getaddrinfo", return_value=[first, second]), patch("socket.socket", sockets):
            result = self.submit(max_retries=0)
        self.assertEqual(result.state, "completed", result)
        self.assertEqual(len(self.requests), 1)

    def test_address_order_and_loss_after_handoff_never_repeat_a_post(self):
        v4 = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 81))
        v6 = (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 81, 0, 0))
        outside = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 81))
        for first, second in ((v4, v6), (v6, v4)):
            with self.subTest(family=first[0]):
                bad, good = MagicMock(), MagicMock()
                bad.connect.side_effect = ConnectionRefusedError()
                with (patch("socket.getaddrinfo", return_value=[outside, first, second, first]),
                      patch("socket.socket", side_effect=[bad, good]) as opened,
                      patch("http.client.HTTPConnection") as connection):
                    connection.return_value.getresponse.side_effect = ConnectionResetError()
                    with self.assertRaises(ModelStepError) as caught:
                        self.model.step(model="local", input_items=[{"role": "user", "content": "hi"}],
                                        tools=[], guard=lambda *args: True)
                    self.assertTrue(caught.exception.uncertain)
                    self.assertEqual(opened.call_count, 2)
                    bad.connect.assert_called_once_with(first[4])
                    self.assertTrue(bad.close.called)
                    good.connect.assert_called_once_with(second[4])
                    connection.return_value.request.assert_called_once()

    def test_cancel_between_addresses_prevents_second_connection(self):
        addresses = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 81)),
                     (socket.AF_INET6, socket.SOCK_STREAM, 6, "", ("::1", 81, 0, 0))]
        def cancel(_):
            self.cancelled.set()
            raise ConnectionRefusedError()

        with patch("socket.getaddrinfo", return_value=addresses), patch("socket.socket") as opened:
            opened.return_value.connect.side_effect = cancel
            with self.assertRaisesRegex(ModelStepError, "model_interrupted"):
                self.model.step(model="local", input_items=[{"role": "user", "content": "hi"}],
                                tools=[], guard=lambda *args: True, interrupted=self.cancelled.is_set)
            opened.assert_called_once()

    def test_temporary_resolver_failure_retries_before_any_transmission(self):
        original = socket.getaddrinfo
        calls = []

        def temporary(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise socket.gaierror(socket.EAI_AGAIN, "temporary")
            return original(*args, **kwargs)

        with patch("socket.getaddrinfo", temporary):
            result = self.submit()
        self.assertEqual(result.state, "completed", result)
        self.assertEqual(len(self.requests), 1)
        step, = self.backend.inspect(self.call)["steps"]
        self.assertEqual(step["retries"], 1)
        self.assertFalse(step["possible_duplicate_charge"])

    def test_sse_comments_are_not_model_progress(self):
        def heartbeats(peer):
            peer.send_response(200)
            peer.end_headers()
            try:
                for _ in range(14):
                    peer.wfile.write(b": heartbeat\n\n")
                    time.sleep(.04)
            except OSError:
                pass

        result = self.submit(heartbeats, ANSWER)
        self.assertEqual(result.state, "unknown", result)
        self.assertEqual(len(self.requests), 1)

    def test_response_deadline_applies_even_during_a_live_stream(self):
        def progressing(peer):
            peer.send_response(200)
            peer.end_headers()
            try:
                for _ in range(15):
                    peer.wfile.write(event({"content": "x"}))
                    time.sleep(.04)
                peer.wfile.write(DONE)
            except OSError:
                pass

        result = self.submit(progressing, total_seconds=.3)
        self.assertEqual(result.state, "unknown", result)
        self.assertEqual(len(self.requests), 1)

    def test_empty_timeout_cannot_be_overridden_by_later_provider_evidence(self):
        def rate_limit(peer):
            peer.send_response(429)
            peer.end_headers()

        result = self.submit(self.stall, rate_limit)
        self.assertEqual(result.state, "unknown", result)
        self.assertEqual(result.reason, "model_first_response_timeout")
        self.assertEqual(len(self.requests), 1)

    def test_interrupt_closes_a_stalled_request_without_triggering_a_retry(self):
        from concurrent.futures import ThreadPoolExecutor

        received = threading.Event()

        def stall(peer):
            received.set()
            self.stall(peer)

        with ThreadPoolExecutor(1) as workers:
            future = workers.submit(self.submit, stall, first_response_seconds=8)
            self.assertTrue(received.wait(3))
            self.backend.interrupt(replace(self.call, operation_id=uuid4().hex), self.events.append, self.guard)
            self.assertTrue(self.cancelled.wait(2))
            # We know the client stopped. Remote cancellation remains unconfirmed.
            self.assertEqual(future.result(timeout=2).state, "unknown")
        self.assertEqual(len(self.requests), 1)
