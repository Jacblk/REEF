"""Exercise authorization against actual serializers with offline transports."""

import json
import unittest
from unittest.mock import patch
from uuid import uuid4

from reef.brains import AnthropicMessagesModel, ChatToolsModel, DeepSeekResponsesModel, OpenAIResponsesModel
from tests.core import test_runtime as fixtures
from tests.core.test_anthropic_provider import _anth_sse
from tests.core.test_freehand_auth_connections import _chat_sse, _responses_sse
from tests.core import test_ordinary_chat_memory as memories


class MemoryProtocolTests(unittest.TestCase):
    def test_quotes_and_tool_results_cannot_stand_in_for_required_text(self):
        from reef.core._impl.memory_context import SyntheticMemoryContext

        def accepted(role, blocks):
            return SyntheticMemoryContext._includes_required(
                [{"role": role, "content": blocks}], [{"requirement": "required"}],
                [{"role": "user", "content": "disclosure"}])

        block = {"type": "text", "text": "disclosure"}
        self.assertTrue(accepted("user", [{"type": "text", "text": "earlier"}, block]))
        self.assertFalse(accepted("assistant", [block]))
        self.assertFalse(accepted("system", "disclosure"))
        self.assertFalse(accepted("user", [{"type": "tool_result", "content": [block]}]))
        self.assertFalse(accepted("user", [{"type": "text", "text": "incomplete disclosure"}]))

    def test_required_memory_and_disclosures_reach_the_authorized_recipient(self):
        for provider, adapter, reply in (
            ("Anthropic", AnthropicMessagesModel, _anth_sse),
            ("DeepSeek-Chat", ChatToolsModel, _chat_sse),
            ("DeepSeek", DeepSeekResponsesModel, _responses_sse),
            ("OpenAI", OpenAIResponsesModel, _responses_sse),
        ):
            for mode in ("required", "optional", "withdrawn", "absent", "disclosure"):
                with self.subTest(provider=provider, mode=mode):
                    self.exercise(provider, adapter, reply, mode)

    def test_protocol_effort_changes_the_serialized_request_only_when_selected(self):
        for provider, adapter, reply, field in (
            ("Anthropic", AnthropicMessagesModel, _anth_sse, "output_config"),
            ("DeepSeek-Chat", ChatToolsModel, _chat_sse, "reasoning_effort"),
        ):
            for effort in (None, "low", "max"):
                with self.subTest(provider=provider, effort=effort):
                    payload = self.exercise(provider, adapter, reply, "absent", effort=effort)
                    if effort is None:
                        self.assertNotIn(field, payload)
                    else:
                        self.assertEqual(payload[field], effort if field == "reasoning_effort" else {"effort": effort})

    def exercise(self, provider, adapter, reply, mode, *, effort=None):
        fixture = fixtures.CoreRuntimeTests()
        sent = []
        initialize = adapter.__init__

        def offline(instance, *args, **kwargs):
            initialize(instance, *args, **kwargs, transport=transport)

        def transport(endpoint, body, headers, settings, guard, arguments, **kwargs):
            self.assertTrue(guard("model_request", arguments))
            sent.append(json.loads(body))
            return 200, reply("Successful response")

        try:
            with patch.object(adapter, "__init__", offline), patch(
                    "socket.getaddrinfo", side_effect=AssertionError("Unexpected network")):
                fixture.setUp()
                core = fixture.core
                core.register_api_key("test", provider, model="example", reasoning_effort=effort)
                core.set_api_key("test", "synthetic-test-only")
                core.set_default_connection("test")
                member = fixture.member(start=False, bind_account=False)
                if mode == "disclosure":
                    core.state_loss_disclosures = lambda _: {"result": {"disclosures": [{
                        "event_id": "c" * 32, "what_lost": "lost the private volume",
                        "detected_at_ns": 12, "continued_from": "fixture"}]}}
                elif mode != "absent":
                    session = core.workspace(member, discover=False)
                    saved = memories.OrdinaryChatMemoryTests.memory(session, "commit", {"expected_head": 0,
                        "record": {"record_id": uuid4().hex, "kind": "experience",
                                   "body": "Remember this composition."},
                        "adopt": True, "initial": "required" if mode == "withdrawn" else mode}, uuid4().hex)
                    self.assertEqual(saved["status"], "known", saved)
                    if mode == "withdrawn":
                        withdrawn = memories.OrdinaryChatMemoryTests.memory(session, "commit", {"expected_head": 1,
                            "withdraw": [saved["result"]["record"]], "selection": []}, uuid4().hex)
                        self.assertEqual(withdrawn["status"], "known", withdrawn)
                turn = core.brain(member, "run", operation_id=uuid4().hex,
                                  objective="Please reflect.", wait_seconds=10)
                self.assertEqual(turn["result"]["operation_state"], "completed", turn)
                self.assertEqual(len(sent), 1)
                messages = sent[0].get("messages", sent[0].get("input"))
                self.assertEqual("Remember this composition." in str(messages), mode in ("required", "optional"))
                self.assertEqual("lost the private volume" in str(messages), mode == "disclosure")
                for message in messages:
                    if "member_memory" in str(message) or "private_state_loss_disclosure" in str(message):
                        self.assertEqual(message["role"], "user")
                return sent[0]
        finally:
            fixture.doCleanups()
