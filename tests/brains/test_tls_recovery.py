"""Model recovery against a verified, loopback-only TLS peer."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
import errno
import http.client
import json
import socket
import ssl
import threading
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import (AnthropicMessagesModel, BackendCall, BrainConnection, ChatToolsModel,
                         ContextCompactionPolicy, CredentialBroker, DeepSeekResponsesModel,
                         ModelRequestPolicy, OpenAIResponsesModel, ReefAgentBackend)
from reef.capabilities import Context, Session
from tests.brains._tls_peer import TLSPeer
from tests.brains.test_harness import CounterAdapter, choose, final
from tests.brains.test_stream_diagnostics import completed_stream


class TLSRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "harness"
        ReefAgentBackend.provision(self.root)
        self.broker = broker = CredentialBroker()
        broker.register_api("local", lambda: "fixture-only-key")
        self.model = DeepSeekResponsesModel(broker, credential_ref="local")
        context = Context("operator", "fixture", str(uuid4()))
        self.member = Context("fern", context.scope, context.guest_boot)
        self.sessions = {name: Session(Context(name, context.scope, context.guest_boot), [], authorize=lambda *args: True)
                         for name in ("fern", "pine")}
        connection = BrainConnection("local", 1, "fixture", "none", None,
            "reef_agent", "1", "reef_loop", "local", model="deepseek-flash",
            capabilities=("resume", "interrupt", "usage"))
        self.call = BackendCall(connection, "fern", 1, "session", "a" * 32, "a" * 32, context=context)

    def connect(self, peer, *, total_seconds=90, backoff_seconds=.05, admission=None, compaction=None,
                control=None, **policy):
        self.model.endpoint = peer.endpoint
        self.backend = ReefAgentBackend(self.root, model=self.model, sessions=lambda call: self.sessions[call.member_id],
            dispatch_admission=admission, compaction_policy=compaction, dispatch_control=control,
            request_policy=ModelRequestPolicy(total_seconds=total_seconds, backoff_seconds=backoff_seconds, **policy))

    def submit(self, peer, **policy):
        self.connect(peer, **policy)
        return self.backend.submit(self.call, "Answer.", lambda _: None, lambda *args: True)

    def test_handshake_eof_recovers_under_original_dispatch(self):
        peer = TLSPeer(self, lambda _: completed_stream())
        result = self.submit(peer)
        self.assertEqual((result.state, result.reason, len(peer.connections), len(peer.posts)),
                         ("completed", None, 2, 1))
        self.assertEqual(peer.errors, [])
        self.assertEqual(self.backend.inspect(self.call)["usage"], {"input_tokens": 3, "output_tokens": 1})

    def test_zero_retries_retains_the_last_proven_unsent_handshake(self):
        peer = TLSPeer(self, lambda _: completed_stream())
        result = self.submit(peer, max_retries=0)
        self.assertEqual((result.state, result.reason), ("held", "model_connection_unavailable"))
        self.assertEqual((len(peer.connections), peer.posts), (1, []))
        doc = self.backend.inspect(self.call)
        self.assertEqual(doc["model_steps"], 0)
        step, = doc["steps"]
        self.assertNotIn("retries", step)
        evidence = step["stream_observation"]
        self.assertEqual((evidence["phase"], evidence["error_type"], evidence["delivery"]),
                         ("tls", "SSLEOFError", "not_sent"))
        self.assertFalse(evidence["usage_unknown"])
        self.assertEqual(evidence["operation_id"], self.call.operation_id)
        self.assertNotIn("fixture-only-key", repr(evidence))

    def test_two_concurrent_five_second_eofs_charge_only_the_two_completed_requests(self):
        peer = TLSPeer(self, lambda _: completed_stream(), drops=2, delay=5)
        self.connect(peer)
        other = replace(self.call, member_id="pine", turn_id="b" * 32, operation_id="b" * 32)

        def run(call):
            return self.backend.submit(call, "Answer " + call.member_id, lambda _: None, lambda *args: True)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(run, [self.call, other]))
        self.assertEqual([r.state for r in results], ["completed", "completed"], results)
        self.assertEqual(len(peer.connections), 4)
        self.assertEqual(len(peer.posts), 2)
        self.assertLess(peer.connections[1] - peer.connections[0], 5)
        for call in (self.call, other):
            self.assertEqual(sum("Answer " + call.member_id in str(p["input"]) for p in peer.posts), 1)
            doc = self.backend.inspect(call)
            step, = doc["steps"]
            self.assertEqual(step["retries"], 1)
            self.assertFalse(step["possible_duplicate_charge"])
            last = step["retry_observation"]
            self.assertEqual((last["phase"], last["delivery"], last["error_type"]), ("tls", "not_sent", "SSLEOFError"))
            self.assertGreaterEqual(last["elapsed_ms"], 4900)
            self.assertEqual(last["timeout_ms"], 90000)
            self.assertEqual(last["operation_id"], call.operation_id)
            self.assertEqual(doc["usage"], {"input_tokens": 3, "output_tokens": 1})

    def test_resource_freeze_on_recheck_does_not_schedule_a_network_resume(self):
        peer = TLSPeer(self, lambda _: completed_stream())
        result = self.submit(peer, admission=lambda *args: not peer.connections)
        self.assertEqual((len(peer.connections), peer.posts), (1, []))
        self.assertEqual((result.state, result.reason), ("held", "dispatch_admission_denied"))

    def test_temporary_dns_and_tcp_failures_precede_one_real_tls_post(self):
        peer = TLSPeer(self, lambda _: completed_stream(), drops=0)
        lookup, connect = socket.getaddrinfo, socket.socket.connect
        order = []

        def resolve(*args, **kwargs):
            if not order:
                order.append("dns")
                raise socket.gaierror(socket.EAI_AGAIN, "temporary")
            return lookup(*args, **kwargs)

        def dial(sock, address):
            if order == ["dns"]:
                order.append("tcp")
                raise ConnectionRefusedError()
            return connect(sock, address)

        with patch("socket.getaddrinfo", resolve), patch.object(socket.socket, "connect", dial):
            result = self.submit(peer)
        self.assertEqual((order, result.state, len(peer.connections), len(peer.posts)),
                         (["dns", "tcp"], "completed", 1, 1))
        step, = self.backend.inspect(self.call)["steps"]
        self.assertEqual((step["retries"], step["retry_observation"]["phase"]), (2, "tcp"))

    def test_tls_setup_does_not_turn_local_or_security_failures_into_network_retries(self):
        peer = TLSPeer(self, lambda _: completed_stream(), drops=0)
        for error in (ssl.SSLEOFError("context load"), ssl.SSLError(errno.ENETRESET, "configuration")):
            with self.subTest(error=type(error).__name__):
                op = uuid4().hex
                self.call = replace(self.call, operation_id=op, turn_id=op)
                with patch("ssl.create_default_context", side_effect=error) as setup:
                    result = self.submit(peer)
                self.assertEqual((result.state, result.reason, setup.call_count),
                                 ("failed", "model_tls_failed", 1))
                step, = self.backend.inspect(self.call)["steps"]
                self.assertNotIn("retries", step)
                self.assertEqual(step["delivery"], "not_sent")
        self.assertEqual(peer.posts, [])

    def test_handshake_abort_and_broken_pipe_reconnect_without_reusing_the_socket(self):
        peer = TLSPeer(self, lambda _: completed_stream(), drops=0)
        original = ssl.SSLSocket.do_handshake
        failures = [ConnectionAbortedError(), ConnectionResetError(), BrokenPipeError()]
        clients = []

        def handshake(channel, *args, **kwargs):
            if not channel.server_side:
                clients.append(channel)
                if failures:
                    raise failures.pop(0)
            return original(channel, *args, **kwargs)

        with patch.object(ssl.SSLSocket, "do_handshake", handshake):
            result = self.submit(peer, max_retries=3)
        self.assertEqual(result.state, "completed", result)
        self.assertEqual(len(set(clients)), 4)
        self.assertEqual(len(peer.posts), 1)
        step, = self.backend.inspect(self.call)["steps"]
        self.assertEqual(step["retries"], 3)
        self.assertEqual(step["retry_observation"]["error_type"], "BrokenPipeError")

    def test_wrong_certificate_identity_never_retries(self):
        peer = TLSPeer(self, lambda _: completed_stream(), drops=0, hostname_matches=False)
        result = self.submit(peer)
        self.assertEqual((result.state, result.reason), ("failed", "model_tls_failed"))
        self.assertEqual((len(peer.connections), peer.posts), (1, []))
        step, = self.backend.inspect(self.call)["steps"]
        self.assertEqual(step["phase"], "not_sent")
        self.assertEqual(step["stream_observation"]["error_type"], "SSLCertVerificationError")
        self.assertNotIn("retries", step)

    def test_real_repeated_eofs_then_a_single_confirmed_handoff(self):
        peer = TLSPeer(self, lambda _: completed_stream(), drops=2)
        result = self.submit(peer)
        self.assertEqual(result.state, "completed", result)
        first, second, last = peer.connections
        self.assertGreaterEqual(second - first, .05)
        self.assertGreaterEqual(last - second, .1)
        self.assertEqual(len(peer.posts), 1)
        step, = self.backend.inspect(self.call)["steps"]
        self.assertEqual(step["retries"], 2)
        self.assertEqual(step["dispatch_state"], "settled")
        self.assertEqual(step["retry_reason"], "model_connection_unavailable")

    def test_deadline_cannot_be_replenished_to_fit_backoff(self):
        peer = TLSPeer(self, lambda _: completed_stream(), delay=.1)
        result = self.submit(peer, total_seconds=.5, backoff_seconds=.45)
        self.assertEqual((result.state, result.reason), ("held", "model_connection_unavailable"))
        self.assertEqual((len(peer.connections), peer.posts), (1, []))

    def test_revoke_after_connection_loss_prevents_any_further_attempts(self):
        peer = TLSPeer(self, lambda _: completed_stream())
        self.connect(peer)
        result = self.backend.submit(self.call, "Answer.", lambda _: None, lambda *args: not peer.connections)
        self.assertEqual((result.state, result.reason), ("failed", "model_permission_revoked"))
        self.assertEqual((len(peer.connections), peer.posts), (1, []))

    def test_other_direct_protocols_use_the_same_tls_recovery(self):
        events = [
            {"type": "message_start", "message": {"id": "msg_ok", "usage": {"input_tokens": 10}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "done"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}},
            {"type": "message_stop"},
        ]
        anthropic = b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events)
        chat = b'data: {"id":"ok","choices":[{"delta":{"content":"Done"}}]}\n\ndata: [DONE]\n\n'
        for adapter, data in ((OpenAIResponsesModel, completed_stream()), (AnthropicMessagesModel, anthropic),
                              (ChatToolsModel, chat)):
            with self.subTest(protocol=adapter.__name__):
                peer = TLSPeer(self, lambda _: data)
                self.model = adapter(self.broker, endpoint=peer.endpoint, credential_ref="local")
                op = uuid4().hex
                self.call = replace(self.call, operation_id=op, turn_id=op)
                result = self.submit(peer)
                self.assertEqual(result.state, "completed", result)
                self.assertEqual((len(peer.connections), len(peer.posts)), (2, 1))

    def test_compaction_reconnects_before_one_summary_and_one_followup(self):
        self.call = replace(self.call, history=(
            {"role": "user", "content": "Earlier."}, final("x" * 18000)["output"][0]))
        policy = ContextCompactionPolicy(context_window_tokens=10000,
            auto_compact_token_limit=4000, retained_history_tokens=1000)
        peer = TLSPeer(self, lambda _: completed_stream())
        result = self.submit(peer, compaction=policy)
        self.assertEqual(result.state, "completed", result)
        self.assertEqual((len(peer.connections), len(peer.posts)), (3, 2))
        self.assertIn("x" * 18000, str(peer.posts[0]["input"]))
        self.assertNotIn("x" * 18000, str(peer.posts[1]["input"]))
        doc = self.backend.inspect(self.call)
        summary, followup = doc["steps"]
        nested, = doc["compactions"][0]["steps"]
        self.assertEqual(summary["dispatch_id"], nested["dispatch_id"])
        for step in (summary, nested):
            self.assertEqual((step["kind"], step["retries"]), ("compaction", 1))
            self.assertEqual(step["retry_observation"]["phase"], "tls")
        self.assertNotIn("retries", followup)
        self.assertEqual(doc["usage"], {"input_tokens": 6, "output_tokens": 2})

    def test_retry_of_followup_never_reexecutes_the_completed_tool(self):
        counter = CounterAdapter(self.member)
        self.sessions["fern"] = Session(self.member, [counter], authorize=lambda *args: True)

        def reply(body):
            if len(peer.posts) == 1:
                tool = choose("counter.add", {"amount": 7})(body)["output"][0]
                response = {"id": "r_tool", "status": "completed", "output": [tool],
                            "usage": {"input_tokens": 5, "output_tokens": 2}}
                return b"data: " + json.dumps({"type": "response.completed", "response": response}).encode() + b"\n\n"
            return completed_stream()

        peer = TLSPeer(self, reply, drops=lambda n: n in (2, 3))
        self.assertEqual(self.submit(peer).state, "completed")
        self.connect(peer)
        replay = self.backend.submit(self.call, "Answer.", lambda _: None, lambda *args: True)
        self.assertEqual(replay.state, "completed")
        self.assertEqual((counter.total, len(counter.dispatches)), (7, 1))
        self.assertEqual((len(peer.connections), len(peer.posts)), (4, 2))
        doc = self.backend.inspect(self.call)
        self.assertEqual(doc["steps"][1]["retries"], 2)
        self.assertEqual(doc["usage"], {"input_tokens": 8, "output_tokens": 3})

    def test_operator_interrupt_while_waiting_prevents_the_retry(self):
        peer = TLSPeer(self, lambda _: completed_stream())
        self.connect(peer, backoff_seconds=2)
        checked = threading.Event()

        def guard(action, arguments):
            if action == "model_request" and peer.connections:
                checked.set()
            return True

        with ThreadPoolExecutor(max_workers=1) as pool:
            work = pool.submit(self.backend.submit, self.call, "Answer.", lambda _: None, guard)
            self.assertTrue(checked.wait(5))
            self.backend.interrupt(self.call, lambda _: None, lambda *args: True)
            result = work.result(timeout=5)
        self.assertEqual(result.state, "cancelled", result)
        self.assertEqual((len(peer.connections), peer.posts), (1, []))

    def test_loss_after_post_or_partial_sse_stays_unknown_after_reopen(self):
        partial = b'data: {"type":"response.created","response":{"id":"r","status":"in_progress"}}\n\n'
        for response, delivery in ((None, "possibly_sent"), (partial, "response_received")):
            with self.subTest(delivery=delivery):
                peer = TLSPeer(self, lambda _: response)
                op = uuid4().hex
                self.call = replace(self.call, operation_id=op, turn_id=op)
                result = self.submit(peer)
                self.assertEqual(result.state, "unknown", result)
                self.connect(peer)
                resumed = self.backend.resume(replace(self.call, operation_id=uuid4().hex),
                                              lambda _: None, lambda *args: True)
                self.assertEqual(resumed.state, "unknown", resumed)
                step, = self.backend.inspect(self.call)["steps"]
                self.assertEqual(step["retry_observation"]["delivery"], "not_sent")
                self.assertEqual(step["stream_observation"]["delivery"], delivery)
                self.assertTrue(step["stream_observation"]["usage_unknown"])
                self.assertEqual(step["dispatch_state"], "unknown")
                self.assertEqual((len(peer.connections), len(peer.posts)), (2, 1))

    def test_same_tls_eof_during_http_send_is_not_a_preflight_failure(self):
        peer = TLSPeer(self, lambda _: completed_stream(), drops=0)
        send = ssl.SSLSocket.sendall

        def lose_after_headers(sock, data, *args, **kwargs):
            sent = send(sock, data, *args, **kwargs)
            if not sock.server_side and bytes(data).startswith(b"POST "):
                if not peer.headers_seen.wait(5):
                    raise TimeoutError("No HTTP header seen")
                raise ssl.SSLEOFError("Simulated send loss")
            return sent

        with patch.object(ssl.SSLSocket, "sendall", lose_after_headers):
            result = self.submit(peer)
        self.assertEqual(result.state, "unknown", result)
        self.assertTrue(peer.headers_seen.is_set())
        self.assertEqual((len(peer.connections), peer.posts), (1, []))
        step, = self.backend.inspect(self.call)["steps"]
        evidence = step["stream_observation"]
        self.assertEqual((evidence["phase"], evidence["error_type"], evidence["delivery"]),
                         ("send", "SSLEOFError", "possibly_sent"))
        self.assertTrue(evidence["usage_unknown"])
        self.assertNotIn("retries", step)

    def test_confirmed_handoff_overrides_a_contradictory_adapter_preflight_error(self):
        from reef.brains import AuthRequired, RefreshUnknown
        from reef.brains.contracts import ClientPreflightInterrupted, ModelRequestBlocked

        class Control:
            identity = uuid4().hex

            def check(self, member, kind, op):
                return True

            def handoff(self, member, kind, op):
                return True

            def observe(self, op, state):
                outcomes.append((op, state))
                return True

        peer = TLSPeer(self, lambda _: completed_stream(), drops=0)
        outcomes = []
        send = self.model.transport

        def lost_confirmation(*args, **kwargs):
            send(*args, **kwargs)
            if failure is None:
                return send(*args, **kwargs)
            raise failure("model_connection_unavailable")

        lost_confirmation.supports_controlled_handoff = True
        self.model.transport = lost_confirmation
        for failure in (ClientPreflightInterrupted, ModelRequestBlocked, AuthRequired, RefreshUnknown, None):
            for control in (Control(), None):
                with self.subTest(failure=failure, controlled=control is not None):
                    op = uuid4().hex
                    self.call = replace(self.call, operation_id=op, turn_id=op)
                    outcomes.clear()
                    before = len(peer.posts)
                    result = self.submit(peer, control=control)
                    self.assertEqual((result.state, len(peer.posts) - before), ("unknown", 1))
                    step, = self.backend.inspect(self.call)["steps"]
                    self.assertEqual(outcomes, [(step["dispatch_id"], "unknown")] if control else [])
                    self.assertIn(step["delivery"], {"possibly_sent", "response_received"})
                    self.assertNotIn("retries", step)

    def test_custom_http_cannot_claim_client_preflight_even_without_a_response(self):
        from reef.brains._impl.inference import Transient
        from reef.brains.contracts import ClientPreflightInterrupted, ModelRequestBlocked

        peer = TLSPeer(self, lambda _: completed_stream() if reply else None, drops=0)

        def conflicting_transport(endpoint, body, headers, *args, response_info, **kwargs):
            channel = http.client.HTTPSConnection(endpoint.hostname, endpoint.port, context=peer.client, timeout=5)
            with closing(channel) as connection:
                connection.request("POST", endpoint.path, body, headers)
                try:
                    response_info["status"] = connection.getresponse().status
                except http.client.RemoteDisconnected:
                    pass
            if failure is Transient:
                raise Transient("model_connection_unavailable", sent=False)
            raise failure("model_connection_unavailable")

        self.model.transport = conflicting_transport
        for reply in (True, False):
            for failure in (ClientPreflightInterrupted, ModelRequestBlocked, Transient):
                with self.subTest(reply=reply, failure=failure):
                    op = uuid4().hex
                    self.call = replace(self.call, operation_id=op, turn_id=op)
                    before = len(peer.posts)
                    result = self.submit(peer)
                    self.assertEqual((result.state, len(peer.posts) - before), ("unknown", 1))
                    step, = self.backend.inspect(self.call)["steps"]
                    self.assertEqual(step["delivery"], "response_received" if reply else "possibly_sent")
                    self.assertNotIn("retries", step)

    def test_final_gate_refusal_after_tls_remains_a_local_hold(self):
        class Closed:
            identity = uuid4().hex

            def check(self, member, kind, op):
                return True

            def handoff(self, member, kind, op):
                refusals.append(op)
                return False

            def observe(self, op, state):
                outcomes.append((op, state))

        peer = TLSPeer(self, lambda _: completed_stream())
        refusals, outcomes = [], []
        result = self.submit(peer, control=Closed())
        self.assertEqual((result.state, result.reason), ("held", "dispatch_admission_denied"))
        step, = self.backend.inspect(self.call)["steps"]
        self.assertEqual((refusals, outcomes), ([step["dispatch_id"]], []))
        self.assertEqual((step["delivery"], step["retries"]), ("not_sent", 1))
        self.assertEqual((len(peer.connections), peer.posts), (2, []))
        self.assertFalse(peer.headers_seen.is_set())

    def test_one_shot_text_protocol_has_no_implicit_retry_authority(self):
        from reef.brains import ChatCompletionsBackend

        peer = TLSPeer(self, lambda _: None)
        connection = BrainConnection("text", 1, "fixture", "none", None,
                                     "chat_completions", "1", "reef_loop", "local",
                                     "fixture", peer.endpoint, capabilities=("usage",))
        call = replace(self.call, connection=connection)
        result = ChatCompletionsBackend().submit(call, "Answer.", lambda _: None, lambda *args: True)
        self.assertEqual((result.state, result.reason), ("failed", "model_connection_unavailable"))
        self.assertEqual((len(peer.connections), peer.posts), (1, []))

    def test_saved_retry_intent_is_not_proof_the_next_attempt_was_unsent(self):
        class Crash(BaseException):
            pass

        peer = TLSPeer(self, lambda _: completed_stream())
        send = self.model.transport

        def crash_before_receipt(*args, **kwargs):
            send(*args, **kwargs)
            raise Crash()

        self.model.transport = crash_before_receipt
        with self.assertRaises(Crash):
            self.submit(peer)
        self.model.transport = send
        self.connect(peer)
        pending, = self.backend.inspect(self.call)["steps"]
        self.assertEqual((pending["retries"], pending["retry_observation"]["delivery"]), (1, "not_sent"))
        resumed = self.backend.resume(replace(self.call, operation_id=uuid4().hex),
                                      lambda _: None, lambda *args: True)
        self.assertEqual(resumed.state, "unknown", resumed)
        self.assertEqual((len(peer.connections), len(peer.posts)), (2, 1))
