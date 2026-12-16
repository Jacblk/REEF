"""Offline terminal evidence for direct model streams and their durable turns."""

from dataclasses import replace
import json
import unittest
from uuid import uuid4

from reef.brains import AnthropicMessagesModel, ChatToolsModel, CredentialBroker, ModelStepError
from reef.brains._impl.anthropic_messages import parse_anthropic_sse
from reef.brains._impl.chat_tools_model import parse_chat_sse
from reef.brains._impl.responses_stream import parse_responses_sse, StreamUnconfirmed
from tests.brains import test_compaction, test_harness
from tests.brains.test_anthropic_messages import _sse
from tests.brains.test_chat_tools_model import _chat_sse


def _chat(reason, arguments=None):
    delta = {"content": "Partial"}
    if arguments is not None:
        delta["tool_calls"] = [{"index": 0, "id": "one", "type": "function",
                                "function": {"name": "add", "arguments": arguments}}]
    return _chat_sse({"id": "chat", "choices": [{"delta": delta, "finish_reason": reason}]},
                     {"id": "chat", "choices": [], "usage": {"completion_tokens": 7}}, "[DONE]")


def _anthropic(reason, arguments=None):
    events = [
        {"type": "message_start", "message": {"id": "msg"}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": "Partial"}},
        {"type": "content_block_stop", "index": 0},
    ]
    if arguments is not None:
        events.extend([
            {"type": "content_block_start", "index": 1,
             "content_block": {"type": "tool_use", "id": "one", "name": "add", "input": {}}},
            {"type": "content_block_delta", "index": 1,
             "delta": {"type": "input_json_delta", "partial_json": arguments}},
            {"type": "content_block_stop", "index": 1},
        ])
    return _sse(*events, {"type": "message_delta", "delta": {"stop_reason": reason},
                          "usage": {"output_tokens": 7}}, {"type": "message_stop"})


class CompletionTests(unittest.TestCase):
    def test_only_complete_streams_can_release_tools(self):
        for parse, wire, stop, tools in ((parse_chat_sse, _chat, "stop", "tool_calls"),
                                         (parse_anthropic_sse, _anthropic, "end_turn", "tool_use")):
            self.assertEqual(parse(wire(stop))["output"][0]["type"], "message")
            good = wire(tools, '{"amount":2}')
            self.assertEqual(parse(good)["output"][1]["type"], "function_call")
            for broken in (b"", good[:-2], good + good, wire(stop, "{}"), wire(tools, "{"),
                           wire(tools, '{"k":1,"k":2}'), wire(None, "{}"), wire("unexpected")):
                with self.subTest(parser=parse.__name__, tail=broken[-85:]):
                    with self.assertRaises((ValueError, StreamUnconfirmed)):
                        parse(broken)

    def test_responses_incomplete_keeps_only_partial_text(self):
        response = {"id": "resp", "status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"},
                    "output": [dict(test_harness.final("Partial")["output"][0], status="incomplete"),
                               {"type": "function_call", "arguments": "{"}]}
        result = parse_responses_sse(_sse({"type": "response.incomplete", "response": response}))
        self.assertEqual(result["stop_reason"], "max_output_tokens")
        self.assertEqual(result["output"], test_harness.final("Partial")["output"])

    def test_no_success_for_an_empty_text_or_early_terminal_frame(self):
        for raw in (_chat("stop").replace(b"Partial", b""), _chat_sse("[DONE]"),
                    _chat("stop").split(b"data: [DONE]")[0], _chat_sse("[DONE]") + _chat("stop")):
            with self.subTest(raw=raw), self.assertRaises((ValueError, StreamUnconfirmed)):
                parse_chat_sse(raw)
        with self.assertRaises((ValueError, StreamUnconfirmed)):
            parse_anthropic_sse(_anthropic("end_turn").replace(b"Partial", b""))

    def test_truncated_secret_echo_is_still_rejected(self):
        broker = CredentialBroker()
        broker.register_api("key", lambda: "private-fixture")
        for adapter, data, options in ((ChatToolsModel, _chat("length"), {"endpoint": "https://test.invalid/chat"}),
                                       (AnthropicMessagesModel, _anthropic("max_tokens"), {})):
            def transport(*args, **kwargs):
                return 200, data.replace(b"Partial", b"private-fixture")
            model = adapter(broker, credential_ref="key", transport=transport, **options)
            with self.assertRaisesRegex(ModelStepError, "model_response_credential_rejected"):
                model.step(model="lab/model", tools=[], input_items=[{"role": "user", "content": "Hi"}],
                           guard=lambda *args: True)


class TruncatedTurnTests(unittest.TestCase):
    setUp = test_harness.HarnessTests.setUp
    backend = test_harness.HarnessTests.backend
    counter = test_harness.HarnessTests.counter

    def test_response_at_interruption_is_still_counted(self):
        def refuse(request):
            backend.interrupt(replace(self.call, operation_id=uuid4().hex), self.events.append, self.guard)
            raise ModelStepError("model_http_400", delivery="response_received")

        backend = self.backend(test_harness.ScriptedModel(refuse))
        result = backend.submit(self.call, "Count.", self.events.append, self.guard)
        self.assertEqual(result.state, "cancelled")
        doc = backend.inspect(self.call)
        self.assertEqual(doc["model_steps"], 1)
        self.assertEqual(doc["steps"][0]["delivery"], "response_received")
        self.assertNotEqual(doc["steps"][0]["phase"], "not_sent")

    def test_truncation_preserves_text_usage_and_reason_without_executing_any_call(self):
        counter = self.counter()
        for parse, wire, reason in ((parse_chat_sse, _chat, "length"),
                                    (parse_anthropic_sse, _anthropic, "max_tokens")):
            for arguments in (None, '{"amount":', '{"amount":2}'):
                with self.subTest(reason=reason, arguments=arguments):
                    def step(request):
                        name = request["tools"][0]["name"].encode()
                        return parse(wire(reason, arguments).replace(b'"add"', json.dumps(name.decode()).encode()))

                    call = replace(self.call, operation_id=uuid4().hex, turn_id=uuid4().hex)
                    model = test_harness.ScriptedModel(step)
                    backend = self.backend(model)
                    events = []
                    result = backend.submit(call, "Count.", events.append, self.guard)
                    self.assertEqual((result.state, result.reason), ("failed", "output_truncated"))
                    self.assertEqual(result.usage["output_tokens"], 7)
                    doc = backend.inspect(call)
                    self.assertEqual(doc["steps"][0]["stop_reason"], reason)
                    self.assertEqual(doc["calls"], [])
                    self.assertEqual([event["text"] for event in events], ["Partial"])
                    self.assertEqual(len(model.requests), 1)
                    self.assertEqual(counter.dispatches, [])


class SummaryTests(unittest.TestCase):
    setUp = test_compaction.CompactionTests.setUp
    backend = test_compaction.CompactionTests.backend
    submit = test_compaction.CompactionTests.submit

    def test_incomplete_summary_is_never_installed(self):
        call = replace(self.call, history=({"role": "user", "content": "Earlier."},
                                          test_harness.final("x" * 18000)["output"][0]))
        model = test_harness.ScriptedModel(parse_chat_sse(_chat("length")), test_harness.final("Done"))
        backend = self.backend(model)
        self.assertEqual(self.submit(backend, call, "Finish.").state, "failed")
        self.assertEqual(len(model.requests), 1)
        plan, = backend.inspect(call)["compactions"]
        self.assertEqual(plan["steps"][0]["stop_reason"], "length")
        self.assertEqual(plan["summary"], "")
        self.assertEqual(self.events, [])
