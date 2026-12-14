import json
import unittest

from reef.brains._impl.anthropic_messages import (
    AnthropicMessagesModel,
    _AnthropicStreamTerminal,
    parse_anthropic_sse,
    select_cache_points,
)
from reef.brains._impl.auth import AuthRequired, CredentialBroker
from reef.brains._impl.responses_stream import StreamTerminalFailure, StreamUnconfirmed
from reef.brains.contracts import ModelStepError


def _sse(*events: dict) -> bytes:
    chunks = []
    for ev in events:
        chunks.append(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n")
    return "".join(chunks).encode("utf-8")


class TestAnthropicMessagesModel(unittest.TestCase):
    def setUp(self) -> None:
        self.broker = CredentialBroker()
        self.broker.register_api("anth-key", lambda: "sk-ant-test-secret")

    def test_parse_anthropic_sse_text_and_tool_use(self) -> None:
        raw = _sse(
            {
                "type": "message_start",
                "message": {
                    "id": "msg_01ABC",
                    "usage": {"input_tokens": 100, "cache_read_input_tokens": 50, "cache_creation_input_tokens": 25},
                },
            },
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Checking "}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "now."}},
            {"type": "content_block_stop", "index": 0},
            {
                "type": "content_block_start",
                "index": 1,
                "content_block": {"type": "tool_use", "id": "toolu_1", "name": "bash", "input": {}},
            },
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"cmd":'}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '"ls"}'}},
            {"type": "content_block_stop", "index": 1},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 42}},
            {"type": "message_stop"},
        )
        result = parse_anthropic_sse(raw)
        self.assertEqual(result["response_id"], "msg_01ABC")
        self.assertEqual(result["usage"], {"input_tokens": 175, "output_tokens": 42})
        self.assertEqual(result["output"][0]["type"], "message")
        self.assertEqual(result["output"][0]["content"][0]["text"], "Checking now.")
        self.assertEqual(result["output"][1]["type"], "function_call")
        self.assertEqual(result["output"][1]["call_id"], "toolu_1")
        self.assertEqual(result["output"][1]["name"], "bash")
        self.assertEqual(json.loads(result["output"][1]["arguments"]), {"cmd": "ls"})

    def test_parse_anthropic_sse_failures(self) -> None:
        incomplete = _sse({"type": "message_start", "message": {"id": "msg_1"}})
        with self.assertRaises(StreamUnconfirmed):
            parse_anthropic_sse(incomplete)

        err_stream = _sse({"type": "error", "error": {"type": "overloaded_error"}})
        with self.assertRaises(StreamTerminalFailure):
            parse_anthropic_sse(err_stream)

        refusal = _sse(
            {"type": "message_start", "message": {"id": "msg_2"}},
            {"type": "message_delta", "delta": {"stop_reason": "refusal"}},
            {"type": "message_stop"},
        )
        with self.assertRaises(StreamTerminalFailure):
            parse_anthropic_sse(refusal)

    def test_stream_terminal_detects_message_stop_across_split_chunks(self) -> None:
        term = _AnthropicStreamTerminal()
        self.assertFalse(term(b'data: {"type":"message_start"}\r\n\r'))
        self.assertFalse(term(b'\ndata: {"type":"message_stop"}\r'))
        self.assertTrue(term(b"\n\r\n"))

    def test_step_builds_payload_enforces_guard_and_rejects_secret_echo(self) -> None:
        captured: dict = {}

        def fake_transport(endpoint, body, headers, settings, guard, guard_args, **kwargs):
            captured["endpoint"] = endpoint.geturl()
            captured["body"] = json.loads(body.decode("utf-8"))
            captured["headers"] = headers
            return 200, _sse(
                {"type": "message_start", "message": {"id": "msg_ok", "usage": {"input_tokens": 10}}},
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "done"}},
                {"type": "content_block_stop", "index": 0},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 3}},
                {"type": "message_stop"},
            )

        model = AnthropicMessagesModel(self.broker, credential_ref="anth-key", transport=fake_transport)
        res = model.step(
            model="claude-opus-5-5",
            input_items=[
                {"type": "message", "role": "developer", "content": [{"type": "input_text", "text": "sys"}]},
                {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]},
            ],
            tools=[{"type": "function", "name": "ping", "description": "Ping", "parameters": {"type": "object"}}],
            guard=lambda action, args: True,
        )
        self.assertEqual(res["response_id"], "msg_ok")
        self.assertEqual(captured["headers"]["x-api-key"], "sk-ant-test-secret")
        self.assertEqual(captured["body"]["system"], "sys")
        self.assertEqual(captured["body"]["tools"][0]["input_schema"], {"type": "object"})

        gateway = AnthropicMessagesModel(self.broker, credential_ref="anth-key", transport=fake_transport,
                                         endpoint="https://gateway.invalid/v1/messages")
        gateway.step(model="lab/name", input_items=[{"role": "user", "content": "Hello"}],
                     tools=[], guard=lambda *args: True)
        self.assertEqual(captured["body"]["model"], "lab/name")

        # HTTP 401 raises AuthRequired.
        m401 = AnthropicMessagesModel(self.broker, credential_ref="anth-key", transport=lambda *a, **kw: (401, b""))
        with self.assertRaises(AuthRequired):
            m401.step(
                model="claude-opus-5-5",
                input_items=[{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}],
                tools=[],
                guard=lambda action, args: True,
            )

        # Secret echo in stream is rejected.
        leaked = _sse(
            {"type": "message_start", "message": {"id": "msg_leak"}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "sk-ant-test-secret"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_stop"},
        )
        m_leak = AnthropicMessagesModel(self.broker, credential_ref="anth-key", transport=lambda *a, **kw: (200, leaked))
        with self.assertRaises(ModelStepError) as ctx:
            m_leak.step(
                model="claude-opus-5-5",
                input_items=[{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "hi"}]}],
                tools=[],
                guard=lambda action, args: True,
            )
        self.assertEqual(ctx.exception.reason, "model_response_credential_rejected")

    def test_select_cache_points_skips_thinking_and_respects_budget(self) -> None:
        msgs = [
            {"role": "user", "content": [{"type": "text", "text": "u0"}]},
            {"role": "assistant", "content": [{"type": "thinking", "thinking": "t"}]},
            {"role": "user", "content": [{"type": "text", "text": "u2"}]},
            {"role": "assistant", "content": [{"type": "text", "text": "a3"}]},
            {"role": "user", "content": [{"type": "text", "text": "u4"}]},
        ]
        self.assertEqual(select_cache_points([2, 4], msgs), [0, 3])


if __name__ == "__main__":
    unittest.main()
