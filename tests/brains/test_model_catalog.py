"""Operator-only discovery uses the configured protocol's own origin and credentials."""

import json
import unittest

from reef.brains import (AnthropicMessagesModel, ChatToolsModel, CredentialBroker,
                         DeepSeekResponsesModel, ModelStepError)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.rows = [{"id": "model-v1", "untrusted": "omit"}, {"id": "model-v1"}]
        self.broker = CredentialBroker()
        self.broker.register_api("key", lambda: "fixture-only-credential")

    def transport(self, address, body, headers, settings, guard, metadata, *, method):
        self.requests.append((address.geturl(), headers))
        self.assertIsNone(body)
        self.assertEqual(method, "GET")
        self.assertLessEqual(settings["max_response_bytes"], 1048576)
        return 200, json.dumps({"data": self.rows}).encode()

    def test_each_protocol_projects_only_unique_model_ids(self):
        for adapter, path, target, header in [
            (ChatToolsModel, "/v1/chat/completions", "https://fixture.invalid/v1/models", "Authorization"),
            (AnthropicMessagesModel, "/v1/messages", "https://fixture.invalid/v1/models", "x-api-key"),
            (DeepSeekResponsesModel, "", "https://api.deepseek.com/models", "Authorization"),
        ]:
            kwargs = {"endpoint": "https://fixture.invalid" + path} if path else {}
            with self.subTest(adapter=adapter):
                model = adapter(self.broker, credential_ref="key", transport=self.transport, **kwargs)
                self.assertEqual(model.catalog(), [{"slug": "model-v1", "display_name": "model-v1"}])
                url, headers = self.requests[-1]
                self.assertEqual(url, target)
                self.assertIn("fixture-only-credential", headers[header])
                self.rows.append({"id": "fixture-only-credential"})
                with self.assertRaises(ModelStepError):
                    model.catalog()
                self.rows.pop()

    def test_no_auth_on_loopback_and_no_alternate_route(self):
        for path in ("/v1/chat/completions?redirect=1", "/unexpected"):
            model = ChatToolsModel(self.broker, credential_ref="key", transport=self.transport,
                                   endpoint="https://fixture.invalid" + path)
            with self.assertRaises(ModelStepError):
                model.catalog()
        self.assertEqual(self.requests, [])
        model = ChatToolsModel(self.broker, transport=self.transport,
                               endpoint="http://127.0.0.1:11434/v1/chat/completions", auth_method="none")
        self.assertTrue(model.catalog())
        self.assertNotIn("Authorization", self.requests[-1][1])
