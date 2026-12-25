"""Direct inference adapters classify only explicit structured billing refusals."""

import json
import unittest

from reef.brains import (AnthropicMessagesModel, AuthRequired, ChatToolsModel, CredentialBroker,
                         DeepSeekResponsesModel, ModelStepError, OpenAIResponsesModel)


class DirectModelErrorTests(unittest.TestCase):
    def setUp(self):
        broker = CredentialBroker()
        broker.register_api("key", lambda: "private-fixture-key")
        options = {"credential_ref": "key", "transport": self.transport}
        self.models = (
            ChatToolsModel(broker, endpoint="https://example.invalid/chat/completions", **options),
            AnthropicMessagesModel(broker, **options),
            DeepSeekResponsesModel(broker, **options),
            OpenAIResponsesModel(broker, auth_method="api_credentials", **options),
        )
        self.calls = 0

    def transport(self, *args, read_error_body=False, **kwargs):
        self.calls += 1
        if "response_info" in kwargs:
            kwargs["response_info"].update(request_id=getattr(self, "request_id", "rid_42"))
        return self.status, self.data if read_error_body else b""

    def check_response(self, status, data, reason, *, uncertain=False):
        self.status, self.data = status, data
        for model in self.models:
            with self.subTest(model=type(model).__name__, status=status, reason=reason):
                before = self.calls
                error = AuthRequired if reason == "model_credential_rejected" else ModelStepError
                with self.assertRaises(error) as caught:
                    model.step(model="fixture", tools=[], credential_ref="key", guard=lambda *args: True,
                               input_items=[{"role": "user", "content": "Hello"}])
                self.assertEqual(self.calls, before + 1)
                self.assertEqual(str(caught.exception), reason)
                self.assertNotIn("private-fixture-key", repr(vars(caught.exception)))
                if error is ModelStepError:
                    self.assertEqual(caught.exception.uncertain, uncertain or status >= 500)

    def test_only_bounded_authenticated_request_ids_survive_http_and_stream_refusals(self):
        for status, phase in ((429, "http_admission"), (200, "response")):
            self.status = status
            body = b'{"type":"error","error":{"code":"insufficient_quota","message":"private-fixture-key"}}'
            self.data = b"data: " + body + b"\n\n" if status == 200 else body
            for model in self.models:
                for identifier in ("req-1_A", "id-private-fixture-key", "x" * 129, "has space", "line\nbreak", None):
                    self.request_id = identifier
                    with self.subTest(model=type(model).__name__, status=status, identifier=identifier):
                        with self.assertRaises(ModelStepError) as caught:
                            model.step(model="fixture", tools=[], credential_ref="key", guard=lambda *args: True,
                                       input_items=[{"role": "user", "content": "Hello"}])
                        error = caught.exception
                        expected = {"code": "model_quota_exhausted", "http_status": status, "phase": phase}
                        if identifier == "req-1_A":
                            expected["request_id"] = identifier
                            self.assertEqual(error.request_id, identifier)
                        self.assertEqual(error.provider_observation, expected)
                        self.assertNotIn("private-fixture-key", repr(vars(error)))

    def test_explicit_terminal_refusals_match_http_refusals(self):
        for error, reason in (
                ({"code": "insufficient_quota", "type": "insufficient_quota"}, "model_quota_exhausted"),
                ({"type": "subscription_expired"}, "subscription_expired"),
                ({"status": "MODEL_QUOTA_EXHAUSTED"}, "model_quota_exhausted"),
                ({"code": "invalid_api_key"}, "model_credential_rejected"),
                ({"type": "authentication_error"}, "model_credential_rejected"),
                ({"code": "rate_limit_exceeded"}, "model_rate_limited")):
            error["message"] = "private-fixture-key"
            body = json.dumps({"type": "error", "error": error}).encode()
            self.check_response(200, b"data: " + body + b"\n\n", reason)
            self.check_response(400, body, reason)

    def test_conflicting_frames_retain_safe_first_refusal_evidence_without_confirming_it(self):
        self.status = 200
        frame = b'data: {"type":"error","error":{"code":"insufficient_quota","message":"private detail"}}\n\n'
        self.data = frame + b'data: {"type":"error","error":{"code":"invalid_api_key"}}\n\n'
        for model in self.models:
            with self.subTest(model=type(model).__name__), self.assertRaises(ModelStepError) as caught:
                model.step(model="fixture", tools=[], credential_ref="key", guard=lambda *args: True,
                           input_items=[{"role": "user", "content": "Hello"}])
            failure = caught.exception
            self.assertTrue(failure.uncertain)
            self.assertEqual(failure.reason, "model_stream_unconfirmed")
            self.assertEqual(failure.stream_observation["prior_refusal"], "model_quota_exhausted")
            self.assertFalse(hasattr(failure, "provider_observation"))
            self.assertNotIn("private detail", repr(vars(failure)))

    def test_broken_frames_and_partial_events_do_not_confirm_refusals(self):
        frame = b'data: {"type":"error","error":{"code":"insufficient_quota"}}'
        self.check_response(200, frame, "model_stream_unconfirmed", uncertain=True)
        self.check_response(200, frame + b"\n\n" + frame + b"\n\n", "model_stream_unconfirmed", uncertain=True)
        self.check_response(200, b'data: {"type":"response.output_text.delta","delta":'
                                 b'{"error":{"code":"insufficient_quota"}}}\n\n',
                            "model_stream_unconfirmed", uncertain=True)
        for error in ({"message": "insufficient_quota"}, {"status": "RESOURCE_EXHAUSTED"},
                      {"code": "subscription_sharing_usage_limit_exceeded"},
                      {"type": "subscription_expired", "code": "invalid_api_key"}):
            body = json.dumps({"type": "error", "error": error}).encode()
            self.check_response(200, b"data: " + body + b"\n\n", "model_response_failed")

    def test_failed_responses_use_only_the_terminal_error(self):
        self.models = self.models[2:]
        body = b'data: {"type":"response.failed","response":{"error":{"type":"insufficient_quota"}}}\n\n'
        self.check_response(200, body, "model_quota_exhausted")
        self.check_response(200, body.replace(b"response.failed", b"response.incomplete"), "model_response_failed")
        incomplete = {"type": "response.incomplete", "response": {
            "id": "resp", "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"},
            "output": [], "error": {"type": "insufficient_quota"}}}
        self.check_response(200, b"data: " + json.dumps(incomplete).encode() + b"\n\n", "model_response_failed")

    def test_explicit_billing_errors_do_not_expose_diagnostics(self):
        for status, field, code, reason in (
                (429, "code", "insufficient_quota", "model_quota_exhausted"),
                (402, "type", "insufficient_balance", "model_quota_exhausted"),
                (400, "code", "insufficient_credits", "model_quota_exhausted"),
                (403, "type", "quota_exhausted", "model_quota_exhausted"),
                (403, "status", "SUBSCRIPTION_EXPIRED", "subscription_expired")):
            body = json.dumps({"error": {field: code, "message": "private-fixture-key"}}).encode()
            self.check_response(status, body, reason)

    def test_authentication_and_server_failures_take_precedence(self):
        body = b'{"error":{"code":"insufficient_quota"}}'
        self.check_response(401, body, "model_credential_rejected")
        self.check_response(503, body, "model_http_503")

    def test_local_chat_never_requests_or_interprets_billing_errors(self):
        reads = []

        def local_transport(*args, read_error_body=False, **kwargs):
            self.calls += 1
            reads.append(read_error_body)
            return self.status, self.data

        self.models = (ChatToolsModel(CredentialBroker(), auth_method="none", transport=local_transport,
                                      endpoint="http://127.0.0.1/chat/completions"),)
        self.check_response(429, b'{"error":{"code":"insufficient_quota"}}', "model_rate_limited")
        self.check_response(403, b'{"error":{"code":"subscription_expired"}}', "model_access_denied")
        self.check_response(200, b'data: {"type":"error","error":{"code":"insufficient_quota"}}\n\n',
                            "model_response_failed")
        self.assertEqual(reads, [False, False, False])

    def test_ambiguous_diagnostics_keep_http_reason(self):
        for body in (
                b'{"error":{"message":"insufficient_quota"}}',
                b'{"error":{"code":"rate_limit_exceeded","status":"RESOURCE_EXHAUSTED"}}',
                b'{"error":{"code":"subscription_sharing_usage_limit_exceeded"}}',
                b'{"error":{"code":"subscription_expired","type":"insufficient_quota"}}',
                b'{"error":{"code":"subscription_expired","code":"insufficient_quota"}}',
                b'{"error":{"status":["subscription_expired"]}}',
                b'{"code":"insufficient_quota"}',
                b'not json'):
            with self.subTest(body=body):
                self.check_response(429, body, "model_rate_limited")
        self.check_response(402, b'{"error":"subscription_expired"}', "model_http_402")
        self.check_response(403, b'{"error":{"message":"insufficient balance"}}', "model_access_denied")
