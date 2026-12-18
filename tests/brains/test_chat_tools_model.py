import json
import unittest

from reef.brains._impl.auth import AuthRequired, CredentialBroker
from reef.brains._impl.chat_tools_model import ChatToolsModel, _ChatStreamTerminal, parse_chat_sse
from reef.brains._impl.responses_stream import StreamTerminalFailure, StreamUnconfirmed
from reef.brains.contracts import ModelStepError


def _chat_sse(*chunks: dict | str) -> bytes:
    parts = []
    for item in chunks:
        payload = item if isinstance(item, str) else json.dumps(item)
        parts.append(f"data: {payload}\n\n")
    return "".join(parts).encode("utf-8")


class TestChatToolsModel(unittest.TestCase):
    def setUp(self) -> None:
        self.broker = CredentialBroker()
        self.broker.register_api("chat-key", lambda: "sk-chat-secret")

    def test_parse_chat_sse_merges_text_and_streamed_tool_calls(self) -> None:
        raw = _chat_sse(
            {"id": "chatcmpl-1", "choices": [{"delta": {"role": "assistant", "content": "Run "}, "finish_reason": None}]},
            {"id": "chatcmpl-1", "choices": [{"delta": {"content": "now"}, "finish_reason": None}]},
            {
                "id": "chatcmpl-1",
                "choices": [{
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "ba", "arguments": '{"cmd":'},
                        }]
                    },
                    "finish_reason": None,
                }],
            },
            {
                "id": "chatcmpl-1",
                "choices": [{
                    "delta": {
                        "tool_calls": [{
                            "index": 0,
                            "function": {"name": "sh", "arguments": '"pwd"}'},
                        }]
                    },
                    "finish_reason": "tool_calls",
                }],
            },
            {"id": "chatcmpl-1", "choices": [], "usage": {"prompt_tokens": 20, "completion_tokens": 12}},
            "[DONE]",
        )
        result = parse_chat_sse(raw)
        self.assertEqual(result["response_id"], "chatcmpl-1")
        self.assertEqual(result["usage"], {"input_tokens": 20, "output_tokens": 12})
        self.assertEqual(result["output"][0]["type"], "message")
        self.assertEqual(result["output"][0]["content"][0]["text"], "Run now")
        self.assertEqual(result["output"][1], {
            "type": "function_call",
            "call_id": "call_1",
            "name": "bash",
            "arguments": '{"cmd":"pwd"}',
        })

    def test_parse_chat_sse_error_and_unconfirmed(self) -> None:
        with self.assertRaises(StreamUnconfirmed):
            parse_chat_sse(_chat_sse({"id": "c1", "choices": [{"delta": {"content": "x"}, "finish_reason": None}]}))
        with self.assertRaises(StreamTerminalFailure):
            parse_chat_sse(_chat_sse({"error": {"code": "rate_limit"}}))
        with self.assertRaises(StreamTerminalFailure):
            parse_chat_sse(_chat_sse({"id": "c1", "choices": [{"delta": {}, "finish_reason": "content_filter"}]}))

    def test_stream_terminal_recognizes_done(self) -> None:
        term = _ChatStreamTerminal()
        self.assertFalse(term(b'data: {"id":"1"}\n\n'))
        self.assertTrue(term(b"data: [DONE]\n\n"))

    def test_step_executes_and_validates_errors_and_secret_echo(self) -> None:
        seen = {}

        def fake_transport(endpoint, body, headers, settings, guard, guard_args, **kwargs):
            seen["body"] = json.loads(body.decode("utf-8"))
            seen["headers"] = headers
            return 200, _chat_sse(
                {"id": "chatcmpl-ok", "choices": [{"delta": {"content": "hello"}, "finish_reason": "stop"}]},
                "[DONE]",
            )

        model = ChatToolsModel(
            self.broker,
            endpoint="http://127.0.0.1:8000/v1/chat/completions",
            credential_ref="chat-key",
            transport=fake_transport,
        )
        res = model.step(
            model="local/model-1",
            input_items=[{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "ping"}]}],
            tools=[{"type": "function", "name": "echo", "parameters": {"type": "object"}}],
            guard=lambda action, args: True,
        )
        self.assertEqual(res["response_id"], "chatcmpl-ok")
        self.assertEqual(seen["headers"]["Authorization"], "Bearer sk-chat-secret")
        self.assertEqual(seen["body"]["tools"][0]["function"]["name"], "echo")
        self.assertNotIn("keep_alive", seen["body"])

    def test_ollama_loopback_asks_the_model_to_stay_loaded(self) -> None:
        seen = {}

        def fake_transport(endpoint, body, headers, settings, guard, guard_args, **kwargs):
            seen["body"] = json.loads(body.decode("utf-8"))
            return 200, _chat_sse(
                {"id": "chatcmpl-warm", "choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]},
                "[DONE]",
            )

        model = ChatToolsModel(
            None,
            endpoint="http://127.0.0.1:11434/v1/chat/completions",
            auth_method="none",
            transport=fake_transport,
        )
        model.step(
            model="llama3.2",
            input_items=[{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "ping"}]}],
            tools=[],
            guard=lambda action, args: True,
        )
        self.assertEqual(seen["body"]["keep_alive"], "30m")

    def test_step_reports_auth_and_secret_echo(self) -> None:
        m401 = ChatToolsModel(
            self.broker,
            endpoint="http://127.0.0.1:8000/v1/chat/completions",
            credential_ref="chat-key",
            transport=lambda *a, **kw: (401, b""),
        )
        with self.assertRaises(AuthRequired):
            m401.step(
                model="local/model-1",
                input_items=[{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "ping"}]}],
                tools=[],
                guard=lambda action, args: True,
            )

        leaked = _chat_sse(
            {"id": "chatcmpl-leak", "choices": [{"delta": {"content": "sk-chat-secret"}, "finish_reason": "stop"}]},
            "[DONE]",
        )
        m_leak = ChatToolsModel(
            self.broker,
            endpoint="http://127.0.0.1:8000/v1/chat/completions",
            credential_ref="chat-key",
            transport=lambda *a, **kw: (200, leaked),
        )
        with self.assertRaises(ModelStepError) as ctx:
            m_leak.step(
                model="local/model-1",
                input_items=[{"type": "message", "role": "user", "content": [{"type": "input_text", "text": "ping"}]}],
                tools=[],
                guard=lambda action, args: True,
            )
        self.assertEqual(ctx.exception.reason, "model_response_credential_rejected")


if __name__ == "__main__":
    unittest.main()
