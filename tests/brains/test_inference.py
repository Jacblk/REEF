"""A local SSE peer exercises the public harness and the real streaming socket."""

from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
import sqlite3
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from reef.brains import (BackendCall, BrainConnection, ChatToolsModel, CredentialBroker, DeepSeekResponsesModel,
                         ModelRequestPolicy, ModelStepError, ReefAgentBackend)
from reef.capabilities import Context, Session
from tests.brains.test_harness import CounterAdapter


def event(delta):
    return b"data: " + json.dumps({"id": "reply", "choices": [{"delta": delta}]}).encode() + b"\n\n"


DONE = b"data: [DONE]\n\n"
ANSWER = event({"content": "done"}) + DONE


def mixed_responses_stream():
    """Model one delta per reported token, with the output repeated in the terminal event."""
    frames = []

    def emit(kind, **fields):
        data = {"type": kind, "sequence_number": len(frames) + 1, **fields}
        payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        frames.append(f"event: {kind}\ndata: {payload}\n\n".encode())

    response_id = "resp_local_001"
    emit("response.created", response={"id": response_id, "status": "in_progress", "output": []})
    output = []
    for kind, item, count in (("reasoning_text", {"type": "reasoning", "id": "rs_001", "summary": []}, 6000),
                              ("output_text", {"type": "message", "id": "msg_001", "role": "assistant"}, 2192)):
        for _ in range(count):
            emit(f"response.{kind}.delta", item_id=item["id"], output_index=len(output), content_index=0, delta="思考")
        output.append({**item, "status": "completed", "content": [{"type": kind, "text": "思考" * count}]})
    emit("response.completed", response={"id": response_id, "status": "completed", "output": output,
                                         "usage": {"input_tokens": 2000, "output_tokens": 8192}})
    return b"".join(frames) + DONE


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

    def test_standalone_limits_are_validated_before_the_turn_and_match_the_adapter(self):
        standalone = ReefAgentBackend(self.root, model=self.model, sessions=lambda _: self.session)
        managed = ReefAgentBackend(self.root, model=self.model, sessions=lambda _: self.session,
                                   request_policy=ModelRequestPolicy(first_response_seconds=180))
        for options in ({"timeout_seconds": 121}, {"max_response_bytes": 1023}):
            with self.subTest(options=options):
                connection = replace(self.call.connection, options=options)
                managed.validate(connection)
                with self.assertRaises(ValueError):
                    standalone.validate(connection)
        connection = replace(self.call.connection, options={"timeout_seconds": 120, "max_response_bytes": 1024})
        standalone.validate(connection)
        self.commands.append(ANSWER)
        result = standalone.submit(replace(self.call, connection=connection), "Hi", self.events.append, self.guard)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(self.requests), 1)

    def test_transient_busy_observations_do_not_abort_or_repeat_a_paid_request(self):
        from reef.brains._impl.request_clock import RequestClock

        def busy():
            raise sqlite3.OperationalError("database is locked")

        checks = iter((busy, lambda: False, busy, busy))
        with RequestClock(5, None, lambda: next(checks)()) as clock:
            clock.check_interruption()
            self.assertFalse(clock.cancelled)
            with self.assertRaises(InterruptedError):
                clock.check_interruption()
            self.assertTrue(clock.interruption_unavailable)

        observations = []
        def guard(action, args):
            if self.requests and action == "model_request":
                observations.append(action)
                if len(observations) == 1:
                    busy()
            return True

        self.guard = guard
        reply = self.submit(ANSWER, first_response_seconds=2)
        self.assertEqual(reply.state, "completed")
        self.assertGreaterEqual(len(observations), 2)
        self.assertEqual(len(self.requests), 1)

    def test_unavailable_authority_after_send_is_distinct_from_revocation(self):
        def guard(action, arguments):
            if self.requests and action == "model_request":
                raise OSError("private failure detail")
            return True

        self.guard = guard
        result = self.submit(ANSWER)
        self.assertEqual((result.state, result.reason), ("unknown", "model_authority_unavailable"))
        step, = self.backend.inspect(self.call)["steps"]
        self.assertEqual(step["delivery"], "response_received")
        self.assertNotIn("private failure", repr(step))
        self.assertEqual(len(self.requests), 1)

    def test_cancellation_seen_by_both_observers_is_not_revocation(self):
        def guard(action, arguments):
            if self.requests:
                self.cancelled.set()
                return False
            return True

        with self.assertRaises(ModelStepError) as caught:
            self.model.step(model="local", input_items=[{"role": "user", "content": "hi"}],
                            tools=[], guard=guard, interrupted=self.cancelled.is_set)
        self.assertEqual(caught.exception.reason, "model_interrupted")
        self.assertEqual(caught.exception.delivery, "response_received")
        self.assertTrue(caught.exception.uncertain)
        self.assertEqual(len(self.requests), 1)

    def test_preflight_and_backoff_observer_failures_cannot_send_an_attempt(self):
        from reef.brains._impl import inference

        def unavailable(*args):
            raise OSError("private observer detail")

        for interrupted, guard, expected, calls in (
                (unavailable, self.guard, "model_interruption_check_unavailable", 0),
                (lambda: False, unavailable, "model_authority_unavailable", 1)):
            with self.subTest(reason=expected):
                adapter = MagicMock()
                adapter.step.side_effect = inference.Transient("model_connection_unavailable", sent=False)
                with self.assertRaises(ModelStepError) as caught:
                    inference.infer(adapter, ModelRequestPolicy(max_retries=2), remaining=None,
                                    record=lambda *args: self.fail("Unexpected retry"),
                                    model="local", guard=guard, interrupted=interrupted)
                self.assertEqual(caught.exception.reason, expected)
                self.assertFalse(caught.exception.uncertain)
                self.assertNotIn("private observer detail", repr(vars(caught.exception)))
                self.assertEqual(adapter.step.call_count, calls)

    def test_failed_disclosure_or_dispatch_observer_after_send_is_not_revocation(self):
        from tests.brains.test_memory_context import MemoryContext
        owner = self

        class Disclosure(MemoryContext):
            def prepare(self, call, session):
                prepared = super().prepare(call, session)
                prepared["manifest"]["recipient"] = {"model": call.connection.model, "endpoint": owner.endpoint}
                return prepared

            def check(self, *args):
                if observer_failed("disclosure"):
                    raise sqlite3.OperationalError("private memory detail")
                return True

        def observer_failed(name):
            return unavailable == name and len(owner.requests) > before

        def admission(*args):
            if observer_failed("admission"):
                raise sqlite3.OperationalError("private grant detail")
            return True

        for unavailable in ("admission", "disclosure"):
            with self.subTest(check=unavailable):
                before = len(self.requests)
                backend = ReefAgentBackend(self.root, model=self.model, sessions=lambda _: self.session,
                    request_policy=ModelRequestPolicy(max_retries=2), memory_context=Disclosure(),
                    dispatch_admission=admission)
                op = uuid4().hex
                call = replace(self.call, operation_id=op, turn_id=op)
                result = backend.submit(call, "Answer.", self.events.append, self.guard)
                step = backend.inspect(call)["steps"][-1]
                self.assertEqual((result.state, result.reason), ("unknown", "model_authority_unavailable"))
                self.assertEqual(step["delivery"], "response_received")
                self.assertNotIn("private", repr(step))
                self.assertEqual(len(self.requests), before + 1)

    def test_revocation_with_the_final_bytes_prevents_use_of_a_completed_answer(self):
        revoked = threading.Event()
        self.guard = lambda action, args: action != "model_request" or not revoked.is_set()
        from http.client import HTTPResponse
        original = HTTPResponse.read1

        def revoke(peer, size):
            data = original(peer, size)
            if data:
                revoked.set()
            return data

        answer = event({"content": "withheld answer"})
        answer += b'data: {"id":"reply","choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
        answer += b'data: {"usage":{"completion_tokens":51,"prompt_tokens":7},"choices":[]}\n\n'
        with patch.object(HTTPResponse, "read1", revoke):
            result = self.submit(answer + DONE)
        self.assertEqual((result.state, result.reason), ("unknown", "model_permission_revoked"))
        journal = self.backend.inspect(self.call)
        self.assertEqual(journal["usage"], {"input_tokens": 7, "output_tokens": 51})
        self.assertNotIn("withheld answer", repr(journal) + repr(self.events))
        self.assertEqual(journal["calls"], [])
        self.assertEqual(len(self.requests), 1)

    def test_late_disclosure_change_retains_only_verified_usage_without_tool_release(self):
        from tests.brains.test_memory_context import MemoryContext
        owner = self

        class Disclosure(MemoryContext):
            def prepare(self, call, session):
                prepared = super().prepare(call, session)
                prepared["manifest"]["recipient"] = {"model": call.connection.model, "endpoint": owner.endpoint}
                return prepared

            def check(self, *args):
                return not owner.requests

        answer = event({"content": "withheld answer", "tool_calls": [
            {"index": 0, "id": "call", "type": "function",
             "function": {"name": "counter_increment", "arguments": "{}"}}]})
        answer += b'data: {"id":"reply","choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n'
        usage = b'data: {"usage":{"completion_tokens":51,"prompt_tokens":7},"choices":[]}\n\n'
        for tail, expected in ((DONE, "held"), (b"", "unknown")):
            with self.subTest(state=expected):
                self.requests.clear()
                self.commands.append(answer + usage + tail)
                control = MagicMock(identity=uuid4().hex)
                control.check.return_value = control.handoff.return_value = control.observe.return_value = True
                backend = ReefAgentBackend(self.root, model=self.model, sessions=lambda _: self.session,
                    request_policy=ModelRequestPolicy(), memory_context=Disclosure(), dispatch_control=control)
                op = uuid4().hex
                call = replace(self.call, operation_id=op, turn_id=op)
                result = backend.submit(call, "Answer.", self.events.append, self.guard)
                saved = backend.inspect(call)
                self.assertEqual(result.state, expected, result)
                self.assertEqual(saved["calls"], [])
                self.assertNotIn("withheld answer", repr(saved))
                control.observe.assert_called_once_with(saved["steps"][-1]["dispatch_id"], "known" if tail else "unknown")
                self.assertEqual(saved["usage"], {"input_tokens": 7, "output_tokens": 51} if tail else
                                 {"input_tokens": 0, "output_tokens": 0})
                self.assertEqual(len(self.requests), 1)

    def test_one_byte_reads_do_not_reauthorize_each_byte(self):
        from http.client import HTTPResponse
        original = HTTPResponse.read1
        checks = []
        self.guard = lambda action, args: checks.append(action) is None
        with patch.object(HTTPResponse, "read1", lambda peer, size: original(peer, 1)):
            result = self.submit(ANSWER, first_response_seconds=3, idle_seconds=3)
        self.assertEqual(result.state, "completed", result)
        self.assertLess(checks.count("model_request"), 20)
        self.assertEqual(len(self.requests), 1)

    def test_fragmented_http_body_does_not_retain_every_read_until_completion(self):
        import gc
        from http.client import HTTPResponse
        import weakref

        class Fragment(bytes):
            pass

        class Marker:
            pass

        original = HTTPResponse.read1
        markers, retained = [], []

        def fragmented(peer, size):
            chunk = Fragment(original(peer, min(16, size)))
            if len(markers) == 256:
                gc.collect()
                retained.append(sum(marker() is not None for marker in markers))
            chunk.marker = Marker()
            markers.append(weakref.ref(chunk.marker))
            return chunk

        with patch.object(HTTPResponse, "read1", fragmented):
            result = self.submit(b": keep-alive\n\n" * 512 + ANSWER, first_response_seconds=5, idle_seconds=5)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(retained), 1)
        self.assertLess(retained[0], 16)
        self.assertEqual(len(self.requests), 1)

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

    def test_truncated_chunked_trailer_never_releases_a_complete_tool_call(self):
        self._check_incomplete_tool_response(b"0\r\n")

    def test_spurious_chunk_after_the_last_chunk_never_releases_a_tool_call(self):
        self._check_incomplete_tool_response(b"0\r\n3\r\nbad\r\n0\r\n\r\n")

    def _check_incomplete_tool_response(self, ending):
        adapter = CounterAdapter(self.member)
        self.session = Session(self.member, [adapter], authorize=lambda *args: True)

        def interrupted(peer):
            tool = json.loads(self.requests[-1])["tools"][0]["function"]["name"]
            frame = event({"tool_calls": [{"index": 0, "id": "count", "type": "function",
                "function": {"name": tool, "arguments": '{"amount":7}'}}]})
            frame += b'data: {"choices":[{"finish_reason":"tool_calls"}]}\n\n' + DONE
            peer.send_response(200)
            peer.send_header("Transfer-Encoding", "chunked")
            peer.end_headers()
            peer.wfile.write(b"%x\r\n" % len(frame) + frame + b"\r\n" + ending)
            peer.close_connection = True

        result = self.submit(interrupted, first_response_seconds=3, idle_seconds=3)
        self.assertEqual(adapter.dispatches, [])
        self.assertEqual((result.state, result.reason), ("unknown", "model_stream_interrupted"))
        reopened = ReefAgentBackend(self.root, model=self.model, sessions=lambda _: self.session,
                                    request_policy=self.policy)
        replay = reopened.submit(self.call, "Answer.", self.events.append, self.guard)
        self.assertEqual((replay.state, replay.reason), (result.state, result.reason))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.events, [])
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

    def test_dense_framing_and_small_result_have_independent_limits(self):
        body = (b":" + b"h" * 1022 + b"\n\n") * 1024 + ANSWER
        result = self.submit(body, max_response_bytes=2 * 1024**2, first_response_seconds=5, idle_seconds=5)
        self.assertEqual(result.state, "completed")
        self.assertEqual(len(self.requests), 1)

    def test_split_utf8_signature_preserves_the_first_delta_and_usage_across_restart(self):
        def stream(peer):
            peer.send_response(200)
            peer.send_header("Transfer-Encoding", "chunked")
            peer.end_headers()
            for chunk in (b"\xef", b"\xbb", b"\xbf" + event({"content": "first "}), event({"content": "last"}),
                          b'data: {"choices":[],"usage":{"completion_tokens":2,"prompt_tokens":9}}\n\n', DONE):
                peer.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
            peer.wfile.write(b"0\r\n\r\n")

        result = self.submit(stream, first_response_seconds=5, idle_seconds=5)
        reopened = ReefAgentBackend(self.root, model=self.model, sessions=lambda _: self.session,
                                    request_policy=self.policy)
        restored = reopened.resume(self.call, self.events.append, self.guard)
        self.assertEqual((result.state, restored.state), ("completed", "completed"))
        self.assertEqual(reopened.inspect(self.call)["final"], "first last")
        self.assertEqual(restored.usage, {"input_tokens": 9, "output_tokens": 2})
        self.assertEqual(len(self.requests), 1)

    def test_explicit_body_limit_can_exceed_the_automatic_ceiling_without_widening_other_layers(self):
        # Send a small event after 32 MiB of SSE framing. Do not build a
        # second copy of the body in the peer.
        comment = b":" + b"x" * 65533 + b"\n\n"

        def stream(peer):
            peer.send_response(200)
            peer.send_header("Content-Type", "text/event-stream")
            peer.send_header("Content-Length", str(32 * 1024**2 + len(ANSWER)))
            peer.end_headers()
            for _ in range(512):
                peer.wfile.write(comment)
            peer.wfile.write(ANSWER)

        result = self.submit(stream, max_response_bytes=48 * 1024**2, max_event_bytes=1024,
                             max_result_bytes=1024, first_response_seconds=10, idle_seconds=10)
        self.assertEqual((result.state, result.reason), ("completed", None))
        saved = self.backend.inspect(self.call)
        self.assertEqual(saved["final"], "done")
        self.assertEqual(saved["settings"]["request_policy"]["max_event_bytes"], 1024)
        self.assertEqual(saved["settings"]["max_result_bytes"], 1024)
        self.assertEqual(len(self.requests), 1)

    def submit_mixed_stream(self, **limits):
        broker = CredentialBroker()
        broker.register_api("local", lambda: "fixture-only-key")
        self.model = DeepSeekResponsesModel(broker, credential_ref="local")
        self.model.endpoint = self.endpoint
        self.call = replace(self.call, connection=replace(self.call.connection, model="fixture"))
        return self.submit(mixed_responses_stream(), first_response_seconds=10, idle_seconds=10, **limits)

    def test_automatic_budgets_preserve_mixed_responses_text_and_usage(self):
        result = self.submit_mixed_stream()
        self.assertEqual((result.state, result.reason), ("completed", None))
        self.assertEqual(json.loads(self.requests[0])["max_output_tokens"], 8192)
        saved = self.backend.inspect(self.call)
        self.assertEqual(saved["final"], "思考" * 2192)
        policy = saved["settings"]["request_policy"]
        self.assertEqual(policy["max_response_bytes"], 4 * 1024**2)
        self.assertEqual(policy["max_event_bytes"], 2 * 1024**2)
        self.assertEqual(policy["max_result_bytes"], 2 * 1024**2 + 4096)
        self.assertEqual(result.usage, {"input_tokens": 2000, "output_tokens": 8192})
        self.assertEqual(len(self.requests), 1)

    def test_one_mib_body_overflow_cannot_replay_a_mixed_responses_request(self):
        result = self.submit_mixed_stream(max_response_bytes=1024**2)
        self.assertEqual((result.state, result.reason), ("unknown", "model_response_too_large"))
        step, = self.backend.inspect(self.call)["steps"]
        self.assertEqual(step["delivery"], "response_received")
        self.assertTrue(step["stream_observation"]["usage_unknown"])
        reopened = ReefAgentBackend(self.root, model=self.model, sessions=lambda _: self.session,
                                    request_policy=ModelRequestPolicy())
        resume = reopened.resume(replace(self.call, operation_id=uuid4().hex), self.events.append, self.guard)
        duplicate = reopened.submit(self.call, "Answer.", self.events.append, self.guard)
        for observation in (resume, duplicate):
            self.assertEqual((observation.state, observation.reason), ("unknown", result.reason))
        self.assertEqual(reopened.inspect(self.call)["steps"], [step])
        self.assertEqual(self.events, [])
        self.assertEqual(len(self.requests), 1)

    def test_automatic_body_still_bounds_the_terminal_event(self):
        result = self.submit_mixed_stream(max_event_bytes=32 * 1024)
        self.assertEqual((result.state, result.reason), ("unknown", "model_event_too_large"))
        self.assertEqual(self.events, [])
        self.assertEqual(len(self.requests), 1)

    def test_automatic_body_still_bounds_the_result_and_retains_verified_usage(self):
        result = self.submit_mixed_stream(max_result_bytes=32 * 1024)
        self.assertEqual((result.state, result.reason), ("failed", "model_result_too_large"))
        self.assertEqual(self.backend.inspect(self.call)["usage"], {"input_tokens": 2000, "output_tokens": 8192})
        self.assertEqual(self.events, [])
        self.assertEqual(len(self.requests), 1)

    def test_normalization_can_add_metadata_to_a_full_response(self):
        body = event({"content": "x" * (1024 - len(event({"content": ""})) - len(DONE))}) + DONE
        self.assertEqual(len(body), 1024)
        self.assertEqual(self.submit(body, max_response_bytes=1024).state, "completed")

    def test_event_limit_applies_before_the_newline_or_an_idle_timeout(self):
        frame = event({"content": "x" * (1024 - len(event({"content": ""})[6:-2]))})
        self.assertEqual(len(frame[6:-2]), 1024)
        self.assertEqual(self.submit(frame + DONE, max_event_bytes=1024).state, "completed")
        self.call = replace(self.call, operation_id=uuid4().hex, turn_id=uuid4().hex)
        partial = frame[:-2] + b" "
        result = self.submit(lambda peer: self.stall(peer, partial), max_event_bytes=1024)
        self.assertEqual((result.state, result.reason), ("unknown", "model_event_too_large"))
        self.assertEqual(len(self.requests), 2)

    def test_event_budget_counts_extra_spaces_and_line_breaks_after_empty_data_fields(self):
        value = event({"content": "done"})[6:-2]
        for prefix in (b"", b"data\n", b"data:\r\n"):
            for size in (1024, 1025):
                with self.subTest(prefix=prefix, size=size):
                    self.call = replace(self.call, operation_id=uuid4().hex, turn_id=uuid4().hex)
                    padded = value.ljust(size - 1) if prefix else value.rjust(size)
                    body = prefix + b"data: " + padded + b"\n\n" + DONE
                    result = self.submit(body, max_event_bytes=1024)
                    expected = ("completed", None) if size == 1024 else ("unknown", "model_event_too_large")
                    self.assertEqual((result.state, result.reason), expected)
        self.assertEqual(len(self.requests), 6)

    def test_standalone_sse_rejects_a_large_event_even_when_the_answer_is_small(self):
        frame = {"id": "reply", "choices": [{"delta": {"content": "OK"}}], "metadata": "x" * (2 * 1024**2)}
        self.commands.append(b"data: " + json.dumps(frame).encode() + b"\n\n" + DONE)
        backend = ReefAgentBackend(self.root, model=self.model, sessions=lambda call: self.session)
        result = backend.submit(self.call, "Answer.", self.events.append, self.guard)
        self.assertEqual((result.state, result.reason), ("unknown", "model_event_too_large"))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.events, [])

    def test_oversized_event_is_distinct_from_a_verified_result_that_cannot_be_retained(self):
        frame = event({"content": "x" * 1300})
        result = self.submit(frame + DONE, max_event_bytes=1024)
        self.assertEqual((result.state, result.reason), ("unknown", "model_event_too_large"))
        self.call = replace(self.call, operation_id=uuid4().hex, turn_id=uuid4().hex)
        usage = b'data: {"usage":{"completion_tokens":51,"prompt_tokens":7},"choices":[]}\n\n'
        result = self.submit(frame + usage + DONE, max_result_bytes=1024)
        self.assertEqual((result.state, result.reason), ("failed", "model_result_too_large"))
        step = self.backend.inspect(self.call)["steps"][-1]
        self.assertEqual(step["delivery"], "response_received")
        self.assertEqual(step["usage"], {"input_tokens": 7, "output_tokens": 51})
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.results, [("model", "unknown"), ("model", "settled")])

    def test_full_result_transaction_rolls_back_to_a_verified_receipt_without_tools(self):
        adapter = CounterAdapter(self.member)
        self.session = Session(self.member, [adapter], authorize=lambda *args: True)
        connect = sqlite3.connect
        limited = []

        requests = self.requests

        class LimitedWriter(sqlite3.Connection):
            def execute(self, sql, *args):
                if requests and sql == "BEGIN IMMEDIATE":
                    pages = super().execute("PRAGMA page_count").fetchone()[0]
                    super().execute(f"PRAGMA max_page_count={pages + 2}")
                    limited.append(pages)
                return super().execute(sql, *args)

        def bounded(path, **kwargs):
            return connect(path, factory=LimitedWriter, **kwargs)

        def completed(peer):
            tool = json.loads(self.requests[-1])["tools"][0]["function"]["name"]
            body = event({"content": "private suffix" * 8000, "tool_calls": [
                {"index": 0, "id": "count", "type": "function",
                 "function": {"name": tool, "arguments": '{"amount":7}'}}]})
            finish = b'data: {"choices":[{"finish_reason":"tool_calls"}]}\n\n'
            return body + finish + b'data: {"usage":{"completion_tokens":51,"prompt_tokens":7},"choices":[]}\n\n' + DONE

        with patch.object(sqlite3, "connect", bounded):
            result = self.submit(completed, first_response_seconds=3, idle_seconds=3)
        self.assertTrue(limited)
        self.assertEqual((result.state, result.reason), ("failed", "model_result_storage_unavailable"))
        reopened = ReefAgentBackend(self.root, model=self.model, sessions=lambda _: self.session,
                                    request_policy=self.policy)
        record = reopened.inspect(self.call)
        self.assertEqual(record["usage"], {"input_tokens": 7, "output_tokens": 51})
        self.assertEqual(record["steps"][-1]["delivery"], "response_received")
        self.assertEqual(record["steps"][-1]["stream_observation"]["phase"], "persist")
        self.assertNotIn("private suffix", json.dumps(record))
        self.assertEqual(record["calls"], [])
        replay = reopened.submit(self.call, "Answer.", self.events.append, self.guard)
        self.assertEqual((replay.state, replay.reason), (result.state, result.reason))
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(adapter.dispatches, [])
        self.assertEqual(self.results, [("model", "settled")])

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
        self.assertEqual((result.state, result.reason), ("unknown", "model_first_response_timeout"))
        self.assertEqual(len(self.requests), 1)

    def test_standalone_timeout_reports_heartbeat_bytes_without_model_progress(self):
        heartbeat = b"\xef\xbb\xbf: keepalive\r\n\r\n"
        self.commands.append(lambda peer: self.stall(peer, heartbeat))
        with self.assertRaises(ModelStepError) as caught:
            self.model.step(model="test", input_items=[{"role": "user", "content": "Hello"}],
                            tools=[], guard=self.guard, timeout_seconds=.5)
        error = caught.exception
        self.assertEqual(error.reason, "model_first_response_timeout")
        self.assertTrue(error.uncertain)
        self.assertEqual(error.delivery, "response_received")
        self.assertEqual(error.stream_observation["received_bytes"], len(heartbeat))
        self.assertEqual(error.stream_observation["event_count"], 0)
        self.assertNotIn("last_progress_ms", error.stream_observation)
        self.assertEqual(len(self.requests), 1)

    def test_sse_signature_counts_toward_the_body_but_is_not_model_progress(self):
        signature = b"\xef\xbb\xbf"
        result = self.submit(lambda peer: self.stall(peer, signature + b": heartbeat\n\n"))
        self.assertEqual((result.state, result.reason), ("unknown", "model_first_response_timeout"))
        for size in (1024, 1025):
            with self.subTest(size=size):
                self.call = replace(self.call, operation_id=uuid4().hex, turn_id=uuid4().hex)
                comment = b":" + b"x" * (size - len(ANSWER) - len(signature) - 3) + b"\n\n"
                body = signature + comment + ANSWER
                self.assertEqual(len(body), size)
                reply = self.submit(body, max_response_bytes=1024, first_response_seconds=3)
                expected = ("completed", None) if size == 1024 else ("unknown", "model_response_too_large")
                self.assertEqual((reply.state, reply.reason), expected)
        self.assertEqual(len(self.requests), 3)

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
