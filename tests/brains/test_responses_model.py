"""OAuth model steps honor the plan route and require completed stream evidence."""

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
        self.record = {"access_token": "oauth-secret", "refresh_token": "refresh-secret", "subject": "account-one",
                       "expires_ns": time.time_ns() + 3_600_000_000_000}
        self.broker = CredentialBroker()
        self.broker.register_oauth("oauth", load=lambda: self.record, save=lambda value: None,
                                   refresh=lambda value: self.fail("No implicit refresh"), expected_subject="account-one")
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
            "credential_ref": "oauth", "guard": lambda *args: True, **options})

    def test_completed_step_uses_public_route_oauth_namespace_and_full_context(self):
        output = self.step()
        request = self.requests[0]
        self.assertEqual(request["url"], "https://api.openai.com/v1/responses")
        self.assertEqual(request["headers"]["Authorization"], "Bearer oauth-secret")
        body = request["body"]
        self.assertEqual(body["tools"][0]["type"], "namespace")
        self.assertEqual(body["tools"][0]["name"], "reef")
        self.assertFalse(body["store"])
        self.assertTrue(body["stream"])
        self.assertEqual(set(body), {"model", "input", "store", "stream", "tools", "include"})
        self.assertEqual(output["usage"], {"input_tokens": 12, "output_tokens": 8})
        self.assertEqual(output["output"], self.response["output"])
        self.assertNotIn("oauth-secret", repr(output))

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
                    b'data: {"type":"response.failed","response":{"error":{"message":"oauth-secret"}}}\n\n',
                    b'data: not-json\n\n', stream(self.response) + stream(self.response)]
        for data in variants:
            with self.subTest(data=data):
                self.data = data
                with self.assertRaises(ModelStepError) as caught:
                    self.step()
                self.assertNotIn("oauth-secret", str(caught.exception))

    def test_revocation_and_expiry_are_explicit_without_network_or_refresh(self):
        with self.assertRaisesRegex(ModelStepError, "model_permission_revoked"):
            self.step(guard=lambda *args: False)
        self.record["expires_ns"] = 1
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
        self.assertEqual(self.model.catalog("oauth"), [{"slug": "visible", "display_name": "Visible"}])
        self.assertEqual(self.requests[-1]["url"], "https://api.openai.com/v1/models")
        self.assertEqual(self.requests[-1]["method"], "GET")

    def test_account_context_metadata_preserves_current_window_separately_from_maximum(self):
        metadata = {"slug": "gpt-6-astra", "display_name": "GPT-6-Astra", "visibility": "list",
                    "context_window": 272000, "max_context_window": 872000,
                    "auto_compact_token_limit": None, "effective_context_window_percent": 95,
                    "unrelated_account_field": "must not leave the adapter"}
        self.data = json.dumps({"models": [metadata]}).encode()
        catalog = self.model.catalog("oauth")
        self.assertEqual(catalog, [{key: value for key, value in metadata.items()
                                   if key not in {"visibility", "unrelated_account_field"}}])
        limits = self.model.context_limits("gpt-6-astra", credential_ref="oauth")
        self.assertEqual(limits, {"context_window_tokens": 272000, "max_context_window_tokens": 872000,
            "auto_compact_token_limit": None, "effective_context_window_percent": 95, "source": "provider_catalog"})
        self.assertEqual(len(self.requests), 2)
        for request in self.requests:
            self.assertEqual(request["url"], "https://api.openai.com/v1/models")
            self.assertEqual(request["method"], "GET")
            self.assertIsNone(request["body"])
            self.assertEqual(request["headers"]["Authorization"], "Bearer oauth-secret")
        self.assertNotIn("oauth-secret", repr(limits))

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
                    self.model.context_limits("gpt-6-astra", credential_ref="oauth")
                self.assertIn(caught.exception.reason, {"model_catalog_unavailable", "model_context_metadata_unavailable"})
                self.assertEqual(len(self.requests), before + 1)
        self.data = json.dumps({"models": [{**base, "context_window": 272000}]}).encode()
        with self.assertRaisesRegex(ModelStepError, "model_context_metadata_unavailable"):
            self.model.context_limits("another-model", credential_ref="oauth")

    def test_metadata_rejects_secret_echoes_including_escaped_json(self):
        self.data = json.dumps({"models": [{"slug": "gpt-6-astra", "display_name": "oauth-secret",
            "visibility": "list", "context_window": 272000}]}).encode().replace(b"oauth-secret", b"\\u006fauth-secret")
        with self.assertRaisesRegex(ModelStepError, "model_catalog_credential_rejected") as caught:
            self.model.context_limits("gpt-6-astra", credential_ref="oauth")
        self.assertNotIn("oauth-secret", str(caught.exception))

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

    def test_known_admission_error_is_preserved_without_provider_message(self):
        self.status = 403
        self.data = json.dumps({"error": {"code": "subscription_sharing_user_not_eligible",
                                          "message": "oauth-secret must never appear"}}).encode()
        with self.assertRaisesRegex(ModelStepError, "subscription_sharing_user_not_eligible") as caught:
            self.step()
        self.assertEqual(caught.exception.http_status, 403)
        self.assertNotIn("oauth-secret", str(caught.exception))

    def test_stream_usage_restriction_preserves_safe_observation_without_partial_output(self):
        self.data = (b'data: {"type":"response.output_text.delta","delta":"partial"}\n\n'
                     b'data: {"type":"response.failed","response":{"error":'
                     b'{"code":"subscription_sharing_usage_limit_exceeded","message":"oauth-secret"}}}\n\n')
        with self.assertRaises(ModelStepError) as caught:
            self.step()
        self.assertEqual(caught.exception.reason, "subscription_sharing_usage_limit_exceeded")
        self.assertEqual(caught.exception.provider_observation, {
            "source": "provider_response", "phase": "stream_terminal", "http_status": 200,
            "code": "subscription_sharing_usage_limit_exceeded", "availability": "limited",
            "request_id": None})
        self.assertNotIn("oauth-secret", repr(vars(caught.exception)))

    def test_usage_unavailable_is_unknown_and_generic_rate_limit_is_not_no_allowance(self):
        cases = ((503, "subscription_sharing_usage_unavailable", "unknown"),
                 (429, "subscription_sharing_usage_limit_exceeded", "limited"),
                 (429, "insufficient_quota", "limited"),
                 (429, "not_a_documented_code", "rate_limited"))
        for status, code, availability in cases:
            with self.subTest(code=code):
                self.status = status
                self.data = json.dumps({"error": {"code": code, "message": "oauth-secret"}}).encode()
                with self.assertRaises(ModelStepError) as caught:
                    self.step()
                observation = caught.exception.provider_observation
                self.assertEqual(observation["availability"], availability)
                self.assertEqual(observation["http_status"], status)
                self.assertNotIn("oauth-secret", repr(observation))
                self.assertNotIn("remaining", observation)
                self.assertNotIn("reset_at", observation)

    def test_explicit_refusals_on_oauth_have_safe_normalized_observations(self):
        for code, reason, availability in (
                ("subscription_expired", "subscription_expired", "restricted"),
                ("model_quota_exhausted", "model_quota_exhausted", "limited"),
                ("insufficient_quota", "model_quota_exhausted", "limited"),
                ("invalid_token", "model_credential_rejected", "authorization_required")):
            body = json.dumps({"type": "error", "error": {"code": code, "message": "oauth-secret"}}).encode()
            for status, data in ((403, body), (200, b"data: " + body + b"\n\n")):
                with self.subTest(code=code, status=status):
                    self.status, self.data = status, data
                    error = AuthRequired if reason == "model_credential_rejected" else ModelStepError
                    with self.assertRaises(error) as caught:
                        self.step()
                    self.assertEqual(str(caught.exception), reason)
                    self.assertEqual(caught.exception.provider_observation["availability"], availability)
                    self.assertNotIn("oauth-secret", repr(vars(caught.exception)))

    def test_required_output_limit_is_rejected_before_unsupported_route_dispatch(self):
        with self.assertRaisesRegex(ModelStepError, "subscription_output_limit_unsupported"):
            self.step(max_output_tokens=100)
        self.assertEqual(self.requests, [])

    def test_stream_unknown_and_auth_restrictions_keep_distinct_states(self):
        for code, availability in (("subscription_sharing_usage_unavailable", "unknown"),
                ("subscription_sharing_invalid_user", "authorization_required"),
                ("subscription_sharing_user_not_eligible", "restricted"),
                ("some_arbitrary_provider_code", "unknown")):
            with self.subTest(code=code):
                self.data = ("data: " + json.dumps({"type": "error", "code": code,
                    "message": "oauth-secret"}) + "\n\n").encode()
                with self.assertRaises(ModelStepError) as caught:
                    self.step()
                observation = caught.exception.provider_observation
                self.assertEqual(observation["availability"], availability)
                self.assertEqual(observation["phase"], "stream_terminal")
                self.assertNotIn("oauth-secret", repr(vars(caught.exception)))
                if code == "some_arbitrary_provider_code":
                    self.assertEqual(caught.exception.reason, "model_response_failed")

    def test_response_request_id_is_bounded_and_never_echoes_the_credential(self):
        self.status = 429
        self.data = b'{"error":{"code":"subscription_sharing_usage_limit_exceeded"}}'
        for request_id, expected in (("req_known", "req_known"), ("oauth-secret", None),
                                     ("bad\nheader", None), ("x" * 201, None)):
            with self.subTest(request_id=request_id):
                def transport(*args, **kwargs):
                    kwargs["response_info"]["request_id"] = request_id
                    return self.transport(*args, **kwargs)
                self.model = OpenAIResponsesModel(self.broker, transport=transport)
                with self.assertRaises(ModelStepError) as caught:
                    self.step()
                self.assertEqual(caught.exception.provider_observation["request_id"], expected)
                self.assertEqual(caught.exception.request_id, expected)
                self.assertNotIn("oauth-secret", repr(vars(caught.exception)))

    def test_http_authorization_observation_is_not_an_allowance_denial(self):
        self.status, self.data = 401, b'{"detail":"oauth-secret"}'
        with self.assertRaises(AuthRequired) as caught:
            self.step()
        self.assertEqual(caught.exception.provider_observation["availability"], "authorization_required")
        self.assertEqual(caught.exception.provider_observation["code"], "model_credential_rejected")
        self.assertNotIn("oauth-secret", repr(vars(caught.exception)))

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
