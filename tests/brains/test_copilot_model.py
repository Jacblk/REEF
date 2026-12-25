"""Synthetic one-step SDK exchanges. No clients, credentials or provider requests."""

import json
import sqlite3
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

    def test_busy_check_after_receipt_retries_only_the_observer(self):
        for persistent in (False, True):
            with self.subTest(persistent=persistent):
                self.invocations.clear()
                observations = []

                def check():
                    if self.invocations:
                        observations.append(True)
                        if persistent or len(observations) == 1:
                            raise sqlite3.OperationalError("database is locked")
                    return False

                def run():
                    return self.answer("{}").step(model="auto", input_items=self.input, tools=self.tools,
                                                   guard=lambda *_: True, interrupted=check)

                if persistent:
                    with self.assertRaises(ModelStepError) as failed:
                        run()
                    self.assertTrue(failed.exception.uncertain)
                    self.assertEqual(failed.exception.delivery, "response_received")
                    self.assertEqual(failed.exception.reason, "model_interruption_check_unavailable")
                else:
                    self.assertEqual(run()["usage"], {"input_tokens": 59, "output_tokens": 18})
                self.assertEqual(len(observations), 2)
                self.assertEqual(len(self.invocations), 1)

    def test_observer_failure_is_distinct_from_revocation_or_cancellation(self):
        def offline(*args):
            raise OSError("private cause")

        for guard, interrupted, reason in (
                (offline, lambda: False, "model_authority_unavailable"),
                (lambda *_: True, offline, "model_interruption_check_unavailable"),
                (lambda *_: next(checks) or offline(), lambda: False, "model_authority_unavailable")):
            checks = iter([True, False])
            with self.subTest(reason=reason), self.assertRaises(ModelStepError) as failed:
                self.answer("{}").step(model="auto", input_items=self.input, tools=self.tools,
                                       guard=guard, interrupted=interrupted)
            self.assertEqual((failed.exception.reason, failed.exception.delivery), (reason, "local"))
        self.assertEqual(self.invocations, [])

    def test_cli_json_wrappers_have_a_separate_result_budget_and_confirmed_usage(self):
        from reef.brains import CodingCliModel, ModelRequestPolicy
        from reef.brains._impl.inference import Attempt

        def exchange(model, data, deadline, limit, interrupted, check):
            check()
            self.invocations.append(limit)
            return json.dumps({"answer": "a" * 1000}), {"input_tokens": 3, "output_tokens": 250}

        adapter = CodingCliModel(exchange, endpoint="fixture", serialize=lambda data: (data, len(data)))
        def step(max_result_bytes):
            policy = ModelRequestPolicy(max_response_bytes=1024, max_result_bytes=max_result_bytes)
            return adapter.step(model="auto", input_items=self.input, tools=[], guard=lambda *_: True,
                                max_response_bytes=1024, attempt=Attempt(policy, None))

        self.assertEqual(step(None)["usage"]["output_tokens"], 250)
        with self.assertRaisesRegex(ModelStepError, "model_result_too_large") as failed:
            step(1024)
        self.assertFalse(failed.exception.uncertain)
        self.assertEqual(failed.exception.confirmed_usage, {"input_tokens": 3, "output_tokens": 250})
        self.assertEqual(self.invocations, [1024, 1024])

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

    def test_authority_loss_after_reply_keeps_only_verified_usage(self):
        for arguments in ("{}", "invalid"):
            with self.subTest(arguments=arguments):
                decisions = iter([True, True, False])
                with self.assertRaisesRegex(ModelStepError, "model_permission_revoked") as failed:
                    self.answer(arguments).step(model="auto", input_items=self.input, tools=self.tools,
                                                guard=lambda *_: next(decisions))
                self.assertEqual(failed.exception.delivery, "response_received")
                self.assertEqual(getattr(failed.exception, "verified_usage", None),
                                 {"input_tokens": 59, "output_tokens": 18} if arguments == "{}" else None)

    def test_loss_of_authority_between_identity_check_and_request_prevents_dispatch(self):
        decisions = iter([True, False])
        with self.assertRaisesRegex(ModelStepError, "model_permission_revoked") as failed:
            self.answer("{}").step(model="auto", input_items=self.input, tools=self.tools,
                                   guard=lambda *_: next(decisions))
        self.assertFalse(failed.exception.uncertain)
        self.assertEqual(self.invocations, [])
