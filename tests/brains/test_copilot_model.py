"""Synthetic one-step SDK exchanges. No clients, credentials or provider requests."""

import json
import unittest

from reef.brains import CopilotModel, ModelStepError


class CopilotModelTests(unittest.TestCase):
    def setUp(self):
        self.invocations = []
        self.input = [{"role": "developer", "content": "Trusted instructions"},
                      {"role": "user", "content": "Offline question"}]
        self.tools = [{"type": "function", "name": "describe", "description": "Read a description",
                       "parameters": {"type": "object", "properties": {"topic": {"type": "string"}}}}]

    def answer(self, arguments, *, name="describe"):
        def exchange(data, deadline, limit, interrupted, check):
            check()
            self.invocations.append(json.loads(data))
            call = {"id": "fixture", "type": "function", "function": {"name": name, "arguments": arguments}}
            return {"status": "completed", "model": "auto", "output": {
                "role": "assistant", "content": "", "tool_calls": [call]},
                "usage": {"input_tokens": 59, "output_tokens": 18}}
        return CopilotModel(exchange)

    def test_untrusted_or_ambiguous_calls_cannot_become_executable_or_trigger_another_request(self):
        for name, args in [("unknown", "{}"), ("describe", "[]"), ("describe", '{"x": 1, "x": 2}'),
                           ("describe", '{"x": NaN}'), ("describe", '{"x": 1e500}')]:
            with self.subTest(name=name, args=args):
                self.invocations.clear()
                with self.assertRaises(ModelStepError) as failed:
                    self.answer(args, name=name).step(model="auto", input_items=self.input,
                        tools=self.tools, guard=lambda *_: True)
                self.assertTrue(failed.exception.uncertain)
                self.assertEqual(len(self.invocations), 1)

    def test_only_declarations_and_authorized_history_are_sent_and_callable_results_return_to_reef(self):
        arguments = '{"topic": "fixture"}'
        result = self.answer(arguments).step(model="auto", input_items=self.input, tools=self.tools, guard=lambda *_: True)
        payload, = self.invocations
        self.assertEqual(payload["prompt"], "Trusted instructions")
        self.assertEqual(payload["items"], self.input[1:])
        self.assertEqual(payload["tools"], [{k: v for k, v in self.tools[0].items() if k != "type"}])
        self.assertEqual(result["output"], [{"type": "function_call", "call_id": "fixture",
                                            "name": "describe", "arguments": arguments}])
        self.assertEqual(result["usage"], {"input_tokens": 59, "output_tokens": 18})

    def test_only_leading_instructions_are_trusted_by_the_client(self):
        items = self.input + [{"role": "developer", "content": "historical note"}]
        self.answer("{}").step(model="auto", input_items=items, tools=self.tools, guard=lambda *_: True)
        payload, = self.invocations
        self.assertEqual(payload["prompt"], "Trusted instructions")
        self.assertEqual(payload["items"][-1], {"role": "user", "content": "historical note"})

    def test_loss_of_authority_between_identity_check_and_request_prevents_dispatch(self):
        decisions = iter([True, False])
        with self.assertRaisesRegex(ModelStepError, "model_permission_revoked") as failed:
            self.answer("{}").step(model="auto", input_items=self.input, tools=self.tools,
                                   guard=lambda *_: next(decisions))
        self.assertFalse(failed.exception.uncertain)
        self.assertEqual(self.invocations, [])
