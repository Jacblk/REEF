"""API-key model steps honor the configured route and require completed stream evidence."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time
import unittest
from urllib.parse import urlsplit

from reef.brains import AuthRequired, CredentialBroker
from reef.brains.contracts import ModelStepError
from reef.brains._impl.responses_model import OpenAIResponsesModel
from reef.brains._impl.model import _exchange


def stream(response):
    return ("event: response.completed\ndata: " + json.dumps({"type": "response.completed", "response": response}) + "\n\n").encode()


class ResponsesModelTests(unittest.TestCase):
    def setUp(self):
        self.key = "api-secret"
        self.broker = CredentialBroker()
        self.broker.register_api("key", lambda: self.key)
        self.response = {"id": "resp_one", "status": "completed", "output": [
            {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Done"}]}],
            "usage": {"input_tokens": 12, "output_tokens": 8, "total_tokens": 20}}
        self.status = 200
        self.data = None
        self.requests = []
        self.model = OpenAIResponsesModel(self.broker, transport=self.transport)

    def transport(self, endpoint, body, headers, settings, guard, arguments, **kwargs):
        self.requests.append({"url": endpoint.geturl(), "body": json.loads(body) if body else None,
                              "headers": headers, "settings": settings, "body_bytes": len(body or b""), **kwargs})
        return self.status, stream(self.response) if self.data is None else self.data

    def step(self, **options):
        return self.model.step(**{"model": "account-model", "input_items": [{"role": "user", "content": "Do work"}],
            "tools": [{"type": "function", "name": "workspace_read", "description": "Read delegated files",
                       "parameters": {"type": "object", "properties": {}}}],
            "credential_ref": "key", "guard": lambda *args: True, **options})

    def test_completed_step_uses_public_route_api_namespace_and_full_context(self):
        output = self.step()
        request = self.requests[0]
        self.assertEqual(request["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(request["headers"]["Authorization"], "Bearer api-secret")
        body = request["body"]
        self.assertEqual(body["tools"][0]["type"], "namespace")
        self.assertEqual(body["tools"][0]["name"], "reef")
        self.assertFalse(body["store"])
        self.assertTrue(body["stream"])
        self.assertEqual(set(body), {"model", "input", "store", "stream", "tools", "include"})
        self.assertEqual(output["usage"], {"input_tokens": 12, "output_tokens": 8})
        self.assertEqual(output["output"], self.response["output"])
        self.assertNotIn("api-secret", repr(output))

    def test_reasoning_and_tool_identifiers_survive_completed_stream(self):
        self.response["output"] = [{"type": "reasoning", "id": "rs_one", "encrypted_content": "encrypted-reasoning", "summary": []},
            {"type": "function_call", "namespace": "reef", "name": "workspace_read", "call_id": "call_one",
             "id": "fc_one", "arguments": "{}", "status": "completed"}]
        result = self.step()
        self.assertEqual(result["output"], self.response["output"])

    def test_trusted_reasoning_effort_preserves_exact_supported_wire_value(self):
        for model, effort in (("gpt-6-astra", "xhigh"), ("gpt-6.1-sol", "max")):
            with self.subTest(model=model, effort=effort):
                self.model = OpenAIResponsesModel(self.broker, reasoning_effort=effort, transport=self.transport)
                self.step(model=model)
                payload = self.requests[-1]["body"]
                self.assertEqual(payload["model"], model)
                self.assertEqual(payload["reasoning"], {"effort": effort})
                self.assertEqual(set(payload), {"model", "input", "store", "stream", "tools", "include", "reasoning"})

    def test_explicit_default_reasoning_keeps_original_request_unchanged(self):
        self.step()
        baseline = self.requests[-1]["body"]
        self.model = OpenAIResponsesModel(self.broker, reasoning_effort=None, transport=self.transport)
        self.step()
        self.assertEqual(self.requests[-1]["body"], baseline)
        self.assertNotIn("reasoning", self.requests[-1]["body"])

    def test_invalid_reasoning_configuration_is_rejected_without_network_or_coercion(self):
        for effort in (True, 1, [], "", "ultra", "ULTRA", "unknown", {"effort": "ultra"}):
            with self.subTest(effort=effort), self.assertRaises(ValueError):
                OpenAIResponsesModel(self.broker, reasoning_effort=effort, transport=self.transport)
        self.assertEqual(self.requests, [])

    def test_partial_failed_malformed_and_duplicate_completions_never_release_tools(self):
        variants = [b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n',
                    b'data: {"type":"response.failed","response":{"error":{"message":"api-secret"}}}\n\n',
                    b'data: not-json\n\n', stream(self.response) + stream(self.response)]
        for data in variants:
            with self.subTest(data=data):
                self.data = data
                with self.assertRaises(ModelStepError) as caught:
                    self.step()
                self.assertNotIn("api-secret", str(caught.exception))

    def test_pinned_route_and_tool_catalog_are_validated_before_dispatch(self):
        self.model = OpenAIResponsesModel(self.broker, transport=self.transport, credential_ref="key")
        tool = {"type": "function", "name": "describe", "parameters": {"type": "object"}}
        for options in ({"credential_ref": "other"}, {"tools": [tool, tool]}, {"guard": None}, {"interrupted": None}):
            with self.subTest(options=options), self.assertRaisesRegex(ModelStepError, "model_request_invalid"):
                self.step(**options)
        with self.assertRaisesRegex(ModelStepError, "model_request_invalid"):
            self.model.catalog("other")
        self.assertEqual(self.requests, [])
        self.assertEqual(self.step(credential_ref=None)["usage"]["input_tokens"], 12)

    def test_revocation_and_missing_key_stop_before_network(self):
        with self.assertRaisesRegex(ModelStepError, "model_permission_revoked"):
            self.step(guard=lambda *args: False)
        self.key = None
        with self.assertRaises(AuthRequired):
            self.step()
        self.assertEqual(self.requests, [])

    def test_http_failures_and_interruption_are_safe_codes_without_retry(self):
        for status, reason in ((403, "model_access_denied"), (429, "model_rate_limited"), (520, "model_http_520")):
            self.status = status
            before = len(self.requests)
            with self.assertRaisesRegex(ModelStepError, reason):
                self.step()
            self.assertEqual(len(self.requests), before + 1)
        self.status = 401
        with self.assertRaises(AuthRequired):
            self.step()
        before = len(self.requests)
        with self.assertRaisesRegex(ModelStepError, "model_interrupted"):
            self.step(interrupted=lambda: True)
        self.assertEqual(len(self.requests), before)

    def test_catalog_requires_a_responses_path_before_acquiring_a_credential(self):
        acquired = []
        self.broker.register_api("gateway", lambda: acquired.append(True) or "gateway-secret")
        for endpoint in ("https://responses", "https://gateway.invalid/v1/infer"):
            with self.subTest(endpoint=endpoint):
                acquired.clear()
                self.requests.clear()
                model = OpenAIResponsesModel(self.broker, auth_method="api_credentials",
                                              transport=self.transport, endpoint=endpoint)
                with self.assertRaises(ModelStepError):
                    model.catalog("gateway")
                self.assertEqual(acquired, [])
                self.assertEqual(self.requests, [])

    def test_custom_responses_keeps_qualified_model_and_catalog_on_the_configured_origin(self):
        self.broker.register_api("gateway", lambda: "gateway-secret")
        self.model = OpenAIResponsesModel(self.broker, auth_method="api_credentials", transport=self.transport,
                                          endpoint="https://gateway.invalid/custom/v1/responses")
        self.data = json.dumps({"models": [{"slug": "lab/name", "display_name": "Lab", "visibility": "list",
                                            "context_window": 8192}]}).encode()
        self.assertEqual(self.model.context_limits("lab/name", credential_ref="gateway")["context_window_tokens"], 8192)
        self.assertEqual(self.requests[0]["url"], "https://gateway.invalid/custom/v1/models")
        self.data = None
        self.step(model="lab/name", credential_ref="gateway")
        self.assertEqual(self.requests[-1]["body"]["model"], "lab/name")
        self.assertEqual(self.requests[-1]["url"], self.model.endpoint)

    def test_catalog_is_separate_from_inference_and_filters_visibility(self):
        self.data = json.dumps({"models": [{"slug": "visible", "display_name": "Visible", "visibility": "list"},
                                           {"slug": "hidden", "display_name": "Hidden", "visibility": "hide"}]}).encode()
        self.assertEqual(self.model.catalog("key"), [{"slug": "visible", "display_name": "Visible"}])
        self.assertEqual(self.requests[-1]["url"], "https://api.openai.com/v1/models")
        self.assertEqual(self.requests[-1]["method"], "GET")

    def test_account_context_metadata_preserves_current_window_separately_from_maximum(self):
        metadata = {"slug": "gpt-6-astra", "display_name": "GPT-6-Astra", "visibility": "list",
                    "context_window": 272000, "max_context_window": 872000,
                    "auto_compact_token_limit": None, "effective_context_window_percent": 95,
                    "unrelated_account_field": "must not leave the adapter"}
        self.data = json.dumps({"models": [metadata]}).encode()
        catalog = self.model.catalog("key")
        self.assertEqual(catalog, [{key: value for key, value in metadata.items()
                                   if key not in {"visibility", "unrelated_account_field"}}])
        limits = self.model.context_limits("gpt-6-astra", credential_ref="key")
        self.assertEqual(limits, {"context_window_tokens": 272000, "max_context_window_tokens": 872000,
            "auto_compact_token_limit": None, "effective_context_window_percent": 95, "source": "provider_catalog"})
        self.assertEqual(len(self.requests), 2)
        for request in self.requests:
            self.assertEqual(request["url"], "https://api.openai.com/v1/models")
            self.assertEqual(request["method"], "GET")
            self.assertIsNone(request["body"])
            self.assertEqual(request["headers"]["Authorization"], "Bearer api-secret")
        self.assertNotIn("api-secret", repr(limits))

    def test_missing_or_invalid_window_metadata_never_uses_a_model_name_fallback(self):
        base = {"slug": "gpt-6-astra", "display_name": "GPT-6-Astra", "visibility": "list"}
        invalid = ({}, {"context_window": None, "max_context_window": 872000},
                   {"context_window": True}, {"context_window": "1050000"}, {"context_window": 0},
                   {"context_window": 272000, "max_context_window": 100000},
                   {"context_window": 272000, "auto_compact_token_limit": False},
                   {"context_window": 272000, "effective_context_window_percent": 101})
        for values in invalid:
            with self.subTest(values=values):
                self.data = json.dumps({"models": [{**base, **values}]}).encode()
                before = len(self.requests)
                with self.assertRaises(ModelStepError) as caught:
                    self.model.context_limits("gpt-6-astra", credential_ref="key")
                self.assertIn(caught.exception.reason, {"model_catalog_unavailable", "model_context_metadata_unavailable"})
                self.assertEqual(len(self.requests), before + 1)
        self.data = json.dumps({"models": [{**base, "context_window": 272000}]}).encode()
        with self.assertRaisesRegex(ModelStepError, "model_context_metadata_unavailable"):
            self.model.context_limits("another-model", credential_ref="key")

    def test_metadata_rejects_secret_echoes_including_escaped_json(self):
        self.data = json.dumps({"models": [{"slug": "gpt-6-astra", "display_name": "api-secret",
            "visibility": "list", "context_window": 272000}]}).encode().replace(b"api-secret", b"\\u0061pi-secret")
        with self.assertRaisesRegex(ModelStepError, "model_catalog_credential_rejected") as caught:
            self.model.context_limits("gpt-6-astra", credential_ref="key")
        self.assertNotIn("api-secret", str(caught.exception))

    def test_large_utf8_input_passes_transport_above_the_old_one_mib_limit(self):
        text = "Checked input 界🙂 " * 70000
        result = self.step(input_items=[{"role": "user", "content": text}], tools=[])
        self.assertEqual(result["response_id"], "resp_one")
        self.assertGreater(self.requests[-1]["body_bytes"], 1048576)
        self.assertEqual(self.requests[-1]["body"]["input"][0]["content"], text)

    def test_unsupported_tools_and_system_items_fail_before_request(self):
        with self.assertRaisesRegex(ModelStepError, "model_request_invalid"):
            self.step(tools=[{"type": "tool_search"}])
        with self.assertRaisesRegex(ModelStepError, "model_request_invalid"):
            self.step(input_items=[{"type": "message", "role": "system", "content": "instruction"}])
        self.assertEqual(self.requests, [])

    def test_retired_subscription_route_cannot_use_the_api_adapter(self):
        with self.assertRaises(ValueError):
            OpenAIResponsesModel(self.broker, auth_method="oauth", transport=self.transport)
        self.assertEqual(self.requests, [])

    def test_api_key_route_preserves_explicit_output_allowance(self):
        self.step(max_output_tokens=1024)
        self.assertEqual(self.requests[0]["body"]["max_output_tokens"], 1024)

    def test_completed_sse_returns_before_http_connection_closes(self):
        release = threading.Event()
        completed = stream(self.response).replace(b"\n", b"\r\n")

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "keep-alive")
                self.end_headers()
                # Deliberately split both UTF-8/event and CRLF frame boundaries.
                for part in (completed[:-3], completed[-3:-1], completed[-1:]):
                    self.wfile.write(part)
                    self.wfile.flush()
                release.wait(3)
                # The client has finished the one response this peer serves.
                self.close_connection = True

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .01}, daemon=True)
        worker.start()

        def transport(endpoint, *args, **kwargs):
            return _exchange(urlsplit("http://127.0.0.1:%s/responses" % server.server_port), *args, **kwargs)

        self.model = OpenAIResponsesModel(self.broker, transport=transport)
        try:
            started = time.monotonic()
            result = self.step(timeout_seconds=1)
            self.assertEqual(result["response_id"], "resp_one")
            self.assertLess(time.monotonic() - started, .9)
        finally:
            release.set()
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
