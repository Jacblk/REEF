"""Interrupted model streams keep a classified, privacy-safe observation."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import ssl
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

from reef.brains import CredentialBroker, DeepSeekResponsesModel, ModelStepError
from reef.brains._impl.model import _exchange
from reef.brains.contracts import stream_diagnostic


def completed_stream():
    response = {"id": "resp_diag", "status": "completed", "output": [
        {"type": "message", "role": "assistant", "content": [
            {"type": "output_text", "text": "Done"}]}],
        "usage": {"input_tokens": 3, "output_tokens": 1}}
    return ("event: response.completed\ndata: " + json.dumps({"type": "response.completed",
            "response": response}) + "\n\n").encode()


class StreamDiagnosticTests(unittest.TestCase):
    def test_completed_response_with_segmented_optional_suffix(self):
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        model = self.model_for(self.serve(Handler))
        for line in (b"\n", b"\r\n", b"\r"):
            frame = completed_stream().replace(b"\n", line)
            tail = b"data: [DONE]" + line * 2
            for split in range(len(tail) + 1):
                with self.subTest(line=line, split=split):
                    pieces = [frame + tail[:split]]
                    if split < len(tail):
                        pieces.append(tail[split:])
                    with patch("http.client.HTTPResponse.read1", side_effect=pieces):
                        self.assertEqual(self.step(model)["response_id"], "resp_diag")
        with patch("http.client.HTTPResponse.read1", side_effect=[frame + frame]):
            with self.assertRaises(ModelStepError):
                self.step(model)

    def serve(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_chunked_message_must_end_before_releasing_a_terminal_result(self):
        frame = completed_stream()
        for pieces, accepted in (((frame, b"data: [DONE]\n\n"), True),
                                 ((frame + frame,), False), ((frame, frame), False),
                                 ((frame, b"da"), False),
                                 ((frame, b"data: [DO"), False)):
            class Handler(BaseHTTPRequestHandler):
                protocol_version = "HTTP/1.1"

                def do_POST(self):
                    self.rfile.read(int(self.headers["Content-Length"]))
                    self.send_response(200)
                    self.send_header("Transfer-Encoding", "chunked")
                    self.end_headers()
                    for part in pieces:
                        self.wfile.write(b"%X\r\n" % len(part) + part + b"\r\n")
                    self.wfile.write(b"0\r\n\r\n")
                    self.close_connection = True

                def log_message(self, *args):
                    pass

            with self.subTest(sizes=list(map(len, pieces))):
                model = self.model_for(self.serve(Handler))
                if accepted:
                    self.assertEqual(self.step(model)["response_id"], "resp_diag")
                else:
                    with self.assertRaises(ModelStepError):
                        self.step(model)

    def test_contradictory_completed_response_never_releases_tools(self):
        from reef.brains._impl.responses_stream import parse_responses_sse

        for fields in ({"error": {"code": "invalid_api_key"}},
                       {"incomplete_details": {"reason": "max_output_tokens"}}):
            response = {"id": "r", "status": "completed", "output": [
                {"type": "function_call", "name": "write", "call_id": "1", "arguments": "{}"}], **fields}
            data = "data: " + json.dumps({"type": "response.completed", "response": response}) + "\n\n"
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                parse_responses_sse(data.encode())

    def test_invalid_length_cannot_turn_a_framed_response_into_an_open_stream(self):
        frame = completed_stream()

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(self.server.status)
                for length in self.server.lengths:
                    self.send_header(self.server.field, length)
                if self.server.coding:
                    self.send_header("Transfer-Encoding", self.server.coding)
                self.end_headers()
                self.wfile.write(self.server.body)
                self.close_connection = True

            def log_message(self, *args):
                pass

        server = self.serve(Handler)
        model = self.model_for(server)
        size = str(len(frame))
        server.status = 200
        server.field = "Content-Length"
        server.coding = None
        server.body = frame
        server.lengths = [size + ", " + size]
        self.assertEqual(self.step(model)["response_id"], "resp_diag")
        for lengths, coding in ((["-1"], None), (["+" + size], None), (["invalid"], None),
                                ([size, "1"], None), ([size + ", 1"], None),
                                ([str(len(frame) + 1)] * 2, None), ([f"{size}0, {size}0"], None),
                                ([], "unknown"), ([size], "chunked")):
            with self.subTest(lengths=lengths, coding=coding):
                server.lengths, server.coding = lengths, coding
                server.body = b"%x\r\n" % len(frame) + frame + b"\r\n0\r\n\r\n" if coding == "chunked" else frame
                with self.assertRaises(ModelStepError) as caught:
                    self.step(model)
                self.assertEqual(caught.exception.delivery, "response_received")
                self.assertTrue(caught.exception.uncertain)

        # Email-style parsing can silently discard a malformed field and
        # every following header. That does not establish an unframed body.
        server.field = "Content-Length "
        server.lengths, server.coding, server.body = [str(len(frame) + 1)], None, frame
        with self.assertRaises(ModelStepError) as caught:
            self.step(model)
        self.assertTrue(caught.exception.uncertain)

        server.field, server.status = "Content-Length", 429
        server.body = b'{"error":{"code":"insufficient_quota"}}'
        server.lengths = [str(len(server.body)), "1"]
        with self.assertRaises(ModelStepError) as caught:
            self.step(model)
        self.assertTrue(caught.exception.uncertain)
        self.assertNotEqual(caught.exception.reason, "model_quota_exhausted")

    def test_chunked_end_requires_complete_delimiters_and_accepts_trailers(self):
        frame = completed_stream()

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                self.wfile.write(b"%X;part=1\r\n" % len(frame) + frame + self.server.ending)
                self.close_connection = True

            def log_message(self, *args):
                pass

        server = self.serve(Handler)
        model = self.model_for(server)
        server.ending = b'\r\n0;end=yes; note="a;\\"b"\r\nX-Note: complete\r\n\r\n'
        self.assertEqual(self.step(model)["response_id"], "resp_diag")
        for ending in (b"\r\n0", b"\r\n0\r", b"\r\n0\r\n", b"\r\n0\r\n\r",
                       b"\r\n0\r\nX-Note: partial\r\n", b"\n\n0\r\n\r\n",
                       b"\r\n0\n\r\n", b"\r\n+0\r\n\r\n", b"\r\n0;\r\n\r\n",
                       b'\r\n0;note="cut\r\n\r\n', b"\r\n0\r\n3\r\nbad\r\n0\r\n\r\n",
                       b"\r\n0\r\nBad Name: data\r\n\r\n", b"\r\n0\r\nField: a\x00b\r\n\r\n",
                       b"\r\n0\r\nContent-Length: 1\r\n\r\n"):
            with self.subTest(ending=ending):
                server.ending = ending
                with self.assertRaises(ModelStepError) as caught:
                    self.step(model)
                self.assertEqual(caught.exception.delivery, "response_received")
                self.assertTrue(caught.exception.uncertain)

    def model_for(self, server, scheme="http"):
        broker = CredentialBroker()
        broker.register_api("reef-core-deepseek-api-key", lambda: "private-deepseek-fixture-key")

        def transport(endpoint, *args, **kwargs):
            return _exchange(urlsplit(f"{scheme}://127.0.0.1:{server.server_port}/responses"), *args, **kwargs)

        return DeepSeekResponsesModel(broker, transport=transport)

    def step(self, model):
        return model.step(model="deepseek-flash", input_items=[{"role": "user", "content": "Hello"}],
                          tools=[], guard=lambda *args: True, timeout_seconds=2)

    def test_tls_refusal_before_send_is_known_unsent_with_a_safe_phase(self):
        model = self.model_for(self.serve(BaseHTTPRequestHandler), scheme="https")
        error = ssl.SSLCertVerificationError("private certificate details")
        with patch("ssl.SSLContext.wrap_socket", side_effect=error), \
                patch("http.client.HTTPConnection.request") as send, self.assertRaises(ModelStepError) as caught:
            self.step(model)
        send.assert_not_called()
        failure = caught.exception
        self.assertEqual((failure.reason, failure.uncertain, failure.delivery), ("model_tls_failed", False, "not_sent"))
        self.assertEqual(failure.stream_observation["phase"], "tls")
        self.assertNotIn("private", repr(failure.stream_observation))

    def test_seen_limit_on_short_http_body_is_a_hint_without_output_or_charges(self):
        data = b'data: {"type":"response.incomplete","response":{"status":"incomplete","id":"private-id",' \
               b'"incomplete_details":{"reason":"max_output_tokens"},"usage":{"input_tokens":3,"output_tokens":8},' \
               b'"output":[{"type":"function_call","arguments":"private-action"}]}}\n\n'
        posts = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                posts.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(data) + 1))
                self.end_headers()
                self.wfile.write(data)
                self.close_connection = True

            def log_message(self, *args):
                pass

        model = self.model_for(self.serve(Handler))
        with self.assertRaises(ModelStepError) as caught:
            self.step(model)
        failure = caught.exception
        self.assertTrue(failure.uncertain)
        self.assertFalse(hasattr(failure, "confirmed_usage"))
        evidence = failure.stream_observation
        self.assertEqual(evidence["phase"], "response_body")
        self.assertEqual(evidence["terminal"], "partial")
        self.assertEqual(evidence["terminal_seen"], "response.incomplete")
        self.assertEqual(evidence["reason_seen"], "max_output_tokens")
        self.assertEqual(evidence["counter_state"], "unverified")
        self.assertTrue(evidence["usage_unknown"])
        self.assertNotIn("private-", repr(vars(failure)))
        self.assertEqual(posts, ["/responses"])

    def test_headers_then_disconnect_are_interrupted_not_a_generic_unknown(self):
        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("x-request-id", "req_pair_b")
                self.end_headers()
                self.wfile.write(b"event: response.created\ndata: {\"type\":\"response.created\"}\n\n")
                self.wfile.flush()
                self.close_connection = True

            def log_message(self, *args):
                pass

        model = self.model_for(self.serve(Handler))
        with self.assertRaises(ModelStepError) as caught:
            self.step(model)
        error = caught.exception
        self.assertIn(error.reason, {"model_stream_unconfirmed", "model_stream_interrupted",
                                     "model_response_incomplete"})
        self.assertTrue(error.uncertain)
        self.assertEqual(error.delivery, "response_received")
        observation = error.stream_observation
        self.assertEqual(observation["code"], error.reason)
        self.assertIn(observation["phase"], {"response_body", "parse"})
        self.assertEqual(observation["http_status"], 200)
        self.assertEqual(observation["request_id"], "req_pair_b")
        self.assertGreater(observation["received_bytes"], 0)
        self.assertGreaterEqual(observation["elapsed_ms"], 0)
        self.assertTrue(observation["usage_unknown"])
        self.assertFalse(observation["tool_side_effects"])
        self.assertIn("first_byte_ms", observation)
        self.assertIn("event_count", observation)
        self.assertNotIn("private-deepseek-fixture-key", json.dumps(observation))
        self.assertNotIn("Hello", json.dumps(observation))

    def test_echoed_credential_is_excluded_from_wire_and_parser_failure_evidence(self):
        secret = "private-deepseek-fixture-key"
        for failure in ("parse", "wire"):
            class Handler(BaseHTTPRequestHandler):
                def do_POST(self):
                    self.rfile.read(int(self.headers["Content-Length"]))
                    self.send_response(200)
                    self.send_header("x-request-id", "req-" + secret)
                    if failure == "wire":
                        self.send_header("Content-Encoding", "gzip")
                    self.end_headers()
                    self.wfile.write(b'data: {"type":"response.created"}\n\n')

                def log_message(self, *args):
                    pass

            with self.subTest(failure=failure), self.assertRaises(ModelStepError) as caught:
                self.step(self.model_for(self.serve(Handler)))
            error = caught.exception
            self.assertEqual(error.delivery, "response_received")
            self.assertNotIn("request_id", error.stream_observation)
            self.assertNotIn(secret, str(vars(error)))

    def test_oversize_and_unsupported_encoding_keep_distinct_reasons(self):
        class Oversize(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                body = completed_stream() + (b"x" * 4096)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.close_connection = True

            def log_message(self, *args):
                pass

        class Encoded(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                body = completed_stream()
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.close_connection = True

            def log_message(self, *args):
                pass

        oversize = self.model_for(self.serve(Oversize))
        with self.assertRaisesRegex(ModelStepError, "model_response_too_large") as caught:
            oversize.step(model="deepseek-flash", input_items=[{"role": "user", "content": "Hello"}],
                          tools=[], guard=lambda *args: True, timeout_seconds=2, max_response_bytes=1024)
        self.assertIn(caught.exception.stream_observation["phase"], {"response_headers", "response_body"})
        encoded = self.model_for(self.serve(Encoded))
        with self.assertRaisesRegex(ModelStepError, "model_response_encoding_unsupported"):
            self.step(encoded)

    def test_stream_diagnostic_drops_secrets_and_unbounded_fields(self):
        self.assertIsNone(stream_diagnostic({"code": "model_stream_unconfirmed"}))
        kept = stream_diagnostic({
            "code": "model_stream_interrupted", "phase": "response_body", "delivery": "response_received",
            "http_status": 200, "request_id": "req_ok", "elapsed_ms": 12, "received_bytes": 40,
            "error_type": "ConnectionResetError", "errno": 104, "body": "private", "prompt": "secret",
            "first_byte_ms": 4, "last_progress_ms": 9, "event_count": 2, "timeout_ms": 90000,
            "usage_unknown": True, "tool_side_effects": False, "operation_id": "a" * 32,
            "model": "deepseek-flash", "cancel_source": "interrupt"})
        self.assertEqual(kept["request_id"], "req_ok")
        self.assertEqual(kept["operation_id"], "a" * 32)
        self.assertTrue(kept["usage_unknown"])
        self.assertNotIn("body", kept)
        self.assertNotIn("prompt", kept)
        dropped = stream_diagnostic({
            "code": "model_stream_interrupted", "phase": "response_body", "delivery": "response_received",
            "request_id": "bad id"})
        self.assertNotIn("request_id", dropped)
        self.assertIsNone(stream_diagnostic({
            "code": "not_a_code", "phase": "response_body", "delivery": "response_received"}))


if __name__ == "__main__":
    unittest.main()
