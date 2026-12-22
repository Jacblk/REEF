"""Interrupted model streams keep a classified, privacy-safe observation."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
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
    def serve(self, handler):
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def model_for(self, server):
        broker = CredentialBroker()
        broker.register_api("reef-core-deepseek-api-key", lambda: "private-deepseek-fixture-key")

        def transport(endpoint, *args, **kwargs):
            return _exchange(urlsplit("http://127.0.0.1:%s/responses" % server.server_port), *args, **kwargs)

        return DeepSeekResponsesModel(broker, transport=transport)

    def step(self, model):
        return model.step(model="deepseek-flash", input_items=[{"role": "user", "content": "Hello"}],
                          tools=[], guard=lambda *args: True, timeout_seconds=2)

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
