"""Core API-key registration and routing tests for AnthropicMessagesModel."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from reef.brains import AnthropicMessagesModel
from reef.capabilities import Context
from reef.core._impl.api_keys import CoreApiKeyAccess
from reef.core._impl.api_providers import API_KEY_PROVIDERS, api_key_adapter, find_provider
from reef.members import MemberRegistry


def _anth_sse(text: str) -> bytes:
    events = [
        {"type": "message_start", "message": {"id": "msg_core_1", "usage": {"input_tokens": 5}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}},
        {"type": "message_stop"},
    ]
    return "".join(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n" for ev in events).encode("utf-8")


class TestAnthropicCoreProvider(unittest.TestCase):
    def test_anthropic_registered_in_api_key_providers(self) -> None:
        row = find_provider("Anthropic", API_KEY_PROVIDERS)
        self.assertIsNotNone(row)
        assert row is not None
        self.assertEqual(row.endpoint, AnthropicMessagesModel.endpoint)
        self.assertIs(api_key_adapter("Anthropic"), AnthropicMessagesModel)

    def test_core_api_key_access_executes_anthropic_adapter(self) -> None:
        with tempfile.TemporaryDirectory(prefix="reef-anth-core-") as tmp:
            root = Path(tmp).resolve()
            members_dir = root / "members"
            creds_dir = root / "creds"
            MemberRegistry.provision(members_dir)
            registry = MemberRegistry(members_dir, authorize=lambda *args: True)
            context = Context("core", "members:" + registry.config["registry_id"], str(uuid4()))
            created = registry.execute(
                context,
                "create",
                {"name": "AnthropicMember", "initial_note": "Use Anthropic.", "storage_bytes": 1048576, "retention_seconds": 3600},
                "a" * 32,
            )
            member_id = created.result["member"]["member_id"]

            seen = {}

            def fake_transport(endpoint, body, headers, settings, guard, guard_args, **kwargs):
                seen["endpoint"] = endpoint.geturl()
                seen["api_key"] = headers.get("x-api-key")
                return 200, _anth_sse("anthropic via core ok")

            access = CoreApiKeyAccess(
                creds_dir,
                members=registry,
                context=context,
                models=("claude-opus-5-5",),
                model_factory=lambda broker, **opts: AnthropicMessagesModel(
                    broker, transport=fake_transport, **opts
                ),
            )
            access.endpoint = AnthropicMessagesModel.endpoint
            # Install default_credential_ref on the factory proxy so CoreApiKeyAccess registers it.
            access._model_factory.default_credential_ref = AnthropicMessagesModel.default_credential_ref  # type: ignore[attr-defined]
            access.set_key("sk-ant-core-test-key")

            proxy = access.for_member(member_id, lambda *args: True)
            result = proxy.step(
                model="claude-opus-5-5",
                input_items=[{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hello"}]}],
                tools=[],
                guard=lambda *args: True,
            )
            self.assertEqual(result["response_id"], "msg_core_1")
            self.assertEqual(seen["endpoint"], "https://api.anthropic.com/v1/messages")
            self.assertEqual(seen["api_key"], "sk-ant-core-test-key")


if __name__ == "__main__":
    unittest.main()
