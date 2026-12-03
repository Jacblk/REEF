"""Provider serializers bind disclosure policy to their concrete request data."""

import json
import time
import unittest

from reef.brains import CredentialBroker, DeepSeekResponsesModel, ModelStepError, OpenAIResponsesModel


class PayloadGuardTests(unittest.TestCase):
    def setUp(self):
        self.broker = CredentialBroker()
        self.broker.register_api("key", lambda: "synthetic-key")
        record = {"access_token": "synthetic-oauth", "refresh_token": "synthetic-refresh", "subject": "account",
                  "expires_ns": time.time_ns() + 3_600_000_000_000}
        self.broker.register_oauth("oauth", load=lambda: record, save=lambda value: None,
                                  refresh=lambda value: self.fail("No refresh"), expected_subject="account")
        self.sent, self.bound = [], []
        self.inputs = [{"role": "user", "content": "A bounded synthetic judgment."}]
        self.tools = [{"type": "function", "name": "read", "description": "Read evidence",
                       "parameters": {"type": "object", "properties": {}}, "strict": False}]

    def transport(self, endpoint, body, headers, settings, guard, arguments, **options):
        if not guard("model_request", arguments):
            raise ModelStepError("model_permission_revoked")
        self.sent.append(json.loads(body))
        response = {"id": "response-fixture", "status": "completed", "output": [],
                    "usage": {"input_tokens": 1, "output_tokens": 1}}
        return 200, ("data: " + json.dumps({"type": "response.completed", "response": response}) + "\n\n").encode()

    def guard(self, policy):
        def allowed(*arguments):
            return True

        def for_payload(**payload):
            self.bound.append(payload)
            return lambda *arguments: policy(payload)

        allowed.for_payload = for_payload
        return allowed

    def test_deepseek_policy_can_reject_normalized_tools_before_any_send(self):
        model = DeepSeekResponsesModel(self.broker, credential_ref="key", transport=self.transport)
        with self.assertRaisesRegex(ModelStepError, "model_permission_revoked") as caught:
            model.step(model="deepseek-flash", input_items=self.inputs, tools=self.tools,
                       guard=self.guard(lambda payload: "strict" in payload["tools"][0]))
        self.assertFalse(caught.exception.uncertain)
        self.assertEqual(self.sent, [])
        self.assertNotIn("strict", self.bound[0]["tools"][0])
        self.assertFalse(self.tools[0]["strict"])

    def test_openai_guard_observes_namespace_wrapper_and_exact_serialized_input(self):
        model = OpenAIResponsesModel(self.broker, transport=self.transport)
        model.step(model="fixture-model", input_items=self.inputs, tools=self.tools,
                   credential_ref="oauth", guard=self.guard(lambda payload: True))
        self.assertEqual(self.bound[0]["input_items"], self.sent[0]["input"])
        self.assertEqual(self.bound[0]["tools"], self.sent[0]["tools"])
        self.assertEqual(self.bound[0]["endpoint"], "https://api.openai.com/v1/responses")
        self.assertEqual(self.bound[0]["tools"][0]["type"], "namespace")
        self.assertNotIn("for_payload", self.sent[0])

    def test_failed_or_invalid_guard_binding_is_known_unsent(self):
        def broken(**payload):
            raise RuntimeError("Unavailable disclosure policy")

        model = OpenAIResponsesModel(self.broker, transport=self.transport)
        for bind in (broken, lambda **payload: None, "not-callable"):
            with self.subTest(binding=bind):
                guard = self.guard(lambda payload: True)
                guard.for_payload = bind
                with self.assertRaisesRegex(ModelStepError, "model_permission_revoked") as caught:
                    model.step(model="fixture-model", input_items=self.inputs, tools=self.tools,
                               credential_ref="oauth", guard=guard)
                self.assertFalse(caught.exception.uncertain)
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
